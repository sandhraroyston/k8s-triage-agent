"""Read-only tools the agent can call.

Rules every tool follows:
- Read only. Nothing here can change the cluster.
- Only namespaces in ALLOWED_NAMESPACES (Kubernetes tools).
- Errors come back as text, never as exceptions, so the model can read them and
  try something else (for example a different pod name).
- Output goes through safe(): secrets redacted, size capped.
- The docstring is what the model reads to decide when to use the tool, so it
  says what the tool is for and when NOT to use it.
"""
import json
import re
from datetime import datetime, timezone

import httpx
import psycopg
from kubernetes.client import ApiException
from langchain_core.tools import tool

from .config import ALLOWED_NAMESPACES, DATABASE_URL, LOG_TAIL_LINES, PROM_URL
from .k8s import apps, core
from .safety import looks_secret, safe


# ---------- helpers ----------

def _check_namespace(namespace: str) -> str | None:
    if namespace not in ALLOWED_NAMESPACES:
        return f"error: namespace '{namespace}' is not allowed; allowed: {sorted(ALLOWED_NAMESPACES)}"
    return None


def _api_error(e: ApiException) -> str:
    return f"error {e.status}: {e.reason}"


def _state(st):
    if st is None:
        return None
    if st.running:
        return {"running_since": str(st.running.started_at)}
    if st.waiting:
        return {"waiting": st.waiting.reason, "message": st.waiting.message}
    if st.terminated:
        t = st.terminated
        return {"terminated": t.reason, "exit_code": t.exit_code, "finished_at": str(t.finished_at)}
    return None


def _probe(pr):
    if pr is None:
        return None
    d = {
        "initial_delay_s": pr.initial_delay_seconds,
        "period_s": pr.period_seconds,
        "timeout_s": pr.timeout_seconds,
        "failure_threshold": pr.failure_threshold,
    }
    if pr.http_get:
        d["http_get"] = f"path {pr.http_get.path} port {pr.http_get.port}"
    if pr.tcp_socket:
        d["tcp_socket"] = f"port {pr.tcp_socket.port}"
    exec_action = getattr(pr, "_exec", None)
    if exec_action:
        d["exec"] = exec_action.command
    return d


def _ports(c) -> list[dict]:
    """Ports the container declares in its spec. An app can listen on a port it does not
    declare, so an empty list means "none declared", not "listens on nothing"."""
    return [{"name": p.name, "container_port": p.container_port, "protocol": p.protocol}
            for p in (c.ports or [])]


def _env(e):
    vf = e.value_from
    if vf:
        if vf.config_map_key_ref:
            r = vf.config_map_key_ref
            return {"name": e.name, "from_configmap": f"{r.name}/{r.key}", "optional": r.optional}
        if vf.secret_key_ref:
            r = vf.secret_key_ref
            return {"name": e.name, "from_secret": f"{r.name}/{r.key}"}
        if vf.field_ref:
            return {"name": e.name, "from_field": vf.field_ref.field_path}
        return {"name": e.name, "from": "other source"}
    return {"name": e.name, "value": "<redacted>" if looks_secret(e.name) else e.value}


def _env_from(ef):
    if ef.config_map_ref:
        return {"configmap": ef.config_map_ref.name}
    if ef.secret_ref:
        return {"secret": ef.secret_ref.name}
    return {}


# ---------- tools ----------

@tool
def promql_query(query: str) -> str:
    """Run an instant PromQL query against Prometheus and return the matching series with
    their current values. Use it for numbers: memory usage compared with limits, restart
    counts, desired vs available replicas. Example:
    container_memory_working_set_bytes{namespace="scenarios", container!=""}"""
    try:
        r = httpx.get(f"{PROM_URL}/api/v1/query", params={"query": query}, timeout=10)
        body = r.json()
    except (httpx.HTTPError, ValueError) as e:
        return f"error: could not query Prometheus: {e}"
    if body.get("status") != "success":
        return f"error: {body.get('errorType')}: {body.get('error')}"
    data = body["data"]
    if data["resultType"] in ("scalar", "string"):
        return str(data["result"][1])
    results = data["result"]
    if not results:
        return "no data: the query matched no series"
    noise = {"job", "instance", "endpoint", "service", "prometheus", "metrics_path", "id", "name", "image", "uid"}
    lines = []
    for series in results[:30]:
        labels = {k: v for k, v in series.get("metric", {}).items() if k not in noise}
        value = series.get("value", [None, "?"])[1]
        lines.append(f"{json.dumps(labels, sort_keys=True)} => {value}")
    if len(results) > 30:
        lines.append(f"... {len(results) - 30} more series")
    return safe("\n".join(lines))


@tool
def list_pods(namespace: str, deployment: str) -> str:
    """List the current pods of a Deployment with status, readiness, restarts and age.
    Use it first when an alert names a deployment, or when a pod name from an alert no
    longer exists: pod names change after every restart or rollout."""
    if err := _check_namespace(namespace):
        return err
    try:
        dep = apps.read_namespaced_deployment(deployment, namespace)
        selector = ",".join(f"{k}={v}" for k, v in (dep.spec.selector.match_labels or {}).items())
        pods = core.list_namespaced_pod(namespace, label_selector=selector).items
    except ApiException as e:
        return _api_error(e)
    st = dep.status
    lines = [
        f"deployment {deployment}: desired={dep.spec.replicas} ready={st.ready_replicas or 0} "
        f"available={st.available_replicas or 0} updated={st.updated_replicas or 0}"
    ]
    now = datetime.now(timezone.utc)
    for p in pods:
        statuses = p.status.container_statuses or []
        ready = sum(1 for c in statuses if c.ready)
        restarts = sum(c.restart_count for c in statuses)
        waiting = next((c.state.waiting.reason for c in statuses if c.state and c.state.waiting), None)
        age_min = int((now - p.metadata.creation_timestamp).total_seconds() // 60)
        lines.append(
            f"{p.metadata.name} ready={ready}/{len(p.spec.containers)} status={waiting or p.status.phase} "
            f"restarts={restarts} age={age_min}m template_hash={(p.metadata.labels or {}).get('pod-template-hash')}"
        )
    if not pods:
        lines.append("no pods found for this deployment")
    return safe("\n".join(lines))


@tool
def describe_pod(namespace: str, pod: str) -> str:
    """Summarise one pod: phase and conditions, and for each container its image, command,
    current state, last termination (reason and exit code), restart count, readiness,
    declared container ports (an empty list means none are declared, not that nothing
    listens), resource requests and limits, readiness and liveness probes, and where its
    environment variables come from (literal values, ConfigMap keys, Secret keys)."""
    if err := _check_namespace(namespace):
        return err
    try:
        p = core.read_namespaced_pod(pod, namespace)
    except ApiException as e:
        return _api_error(e)
    statuses = {s.name: s for s in (p.status.container_statuses or [])}
    out = {
        "pod": p.metadata.name,
        "phase": p.status.phase,
        "node": p.spec.node_name,
        "owners": [f"{o.kind}/{o.name}" for o in (p.metadata.owner_references or [])],
        "conditions": {c.type: c.status for c in (p.status.conditions or [])},
        "containers": [],
    }
    for c in p.spec.containers:
        s = statuses.get(c.name)
        res = c.resources
        out["containers"].append({
            "name": c.name,
            "image": c.image,
            "command": c.command,
            "args": c.args,
            "state": _state(s.state) if s else None,
            "last_state": _state(s.last_state) if s else None,
            "restart_count": s.restart_count if s else 0,
            "ready": bool(s and s.ready),
            "ports": _ports(c),
            "requests": res.requests if res else None,
            "limits": res.limits if res else None,
            "readiness_probe": _probe(c.readiness_probe),
            "liveness_probe": _probe(c.liveness_probe),
            "env": [_env(e) for e in (c.env or [])],
            "env_from": [_env_from(e) for e in (c.env_from or [])],
        })
    return safe(json.dumps(out, indent=1, default=str))


@tool
def get_pod_events(namespace: str, pod: str) -> str:
    """Return the Kubernetes events for a pod, newest first: scheduling failures, failed
    probes (with HTTP status), image pull errors, missing ConfigMaps or Secrets, kills and
    restarts. Use it when a container never started (no logs exist) or when you need the
    exact error Kubernetes reported."""
    if err := _check_namespace(namespace):
        return err
    try:
        events = core.list_namespaced_event(namespace, field_selector=f"involvedObject.name={pod}").items
    except ApiException as e:
        return _api_error(e)
    if not events:
        return "no events found for this pod (events expire after about one hour)"

    def when(ev):
        return ev.last_timestamp or ev.event_time or ev.first_timestamp or datetime.min.replace(tzinfo=timezone.utc)

    lines = [
        f"{when(ev):%H:%M:%S} {ev.type} {ev.reason} x{ev.count or 1}: {ev.message}"
        for ev in sorted(events, key=when, reverse=True)[:20]
    ]
    return safe("\n".join(lines))


@tool
def get_pod_logs(namespace: str, pod: str, previous: bool = False, container: str | None = None) -> str:
    """Return the last log lines of a pod's container. Set previous=True to read the run
    before the last restart: for crash-looping or OOMKilled containers, that is where the
    crash message is. Containers that never started (CreateContainerConfigError,
    ImagePullBackOff, Pending) have no logs; use get_pod_events instead."""
    if err := _check_namespace(namespace):
        return err
    try:
        logs = core.read_namespaced_pod_log(
            pod, namespace, container=container, previous=previous, tail_lines=LOG_TAIL_LINES
        )
    except ApiException as e:
        hint = " (no previous run exists, or the container never started)" if e.status == 400 else ""
        return _api_error(e) + hint
    if not logs or not logs.strip():
        return "no log output"
    # The API can answer 200 with this text when the old container is already gone.
    if logs.lstrip().startswith("unable to retrieve container logs"):
        if previous:
            return ("previous run's logs are not available (that container was already removed); "
                    "call get_pod_logs with previous=False: if the container has just crashed again, "
                    "its current logs show the same crash")
        return "logs are not available for this container right now"
    return safe(logs, keep="tail")


@tool
def search_runbooks(query: str) -> str:
    """Search the team's runbooks for how to investigate a kind of failure. Use the alert
    name and the symptoms you see, e.g. "PodCrashLooping exit code" or "readiness probe 404".
    Runbooks say where to look and what usually causes a problem; they do not know the
    answer for this specific incident."""
    words = re.findall(r"\w+", query)
    if not words:
        return "error: empty query"
    or_query = " or ".join(words)   # match any word; ranking puts the best runbook first
    sql = """
        SELECT name, body
        FROM runbooks, websearch_to_tsquery('english', %s) AS q
        WHERE tsv @@ q
        ORDER BY ts_rank(tsv, q) DESC
        LIMIT 2
    """
    try:
        with psycopg.connect(DATABASE_URL, connect_timeout=5) as conn:
            rows = conn.execute(sql, (or_query,)).fetchall()
    except psycopg.Error as e:
        return f"error: runbook search failed: {e}"
    if not rows:
        return "no matching runbook; try other words such as the alert name or the pod status"
    return safe("\n\n---\n\n".join(f"# runbook: {name}\n{body}" for name, body in rows))


READ_TOOLS = [list_pods, describe_pod, get_pod_events, get_pod_logs, promql_query, search_runbooks]