"""Read the real alerts from Alertmanager (read-only), for the Phase 7 runner and for checking a scenario.

Alertmanager's API v2 is reached through the API server's service proxy (`kubectl get --raw`), so no
port-forward is needed. During the eval a silence on namespace="scenarios" stops the webhook; silenced
alerts are still listed here (status.state "suppressed"), with the same labels, startsAt and fingerprint
that the webhook would have sent.

Check one scenario after `kubectl apply -f scenarios/<name>.yaml`:
  uv run python -m eval.alerts <name> [--wait 300]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "scenarios"
NAMESPACE = "scenarios"
AM_ALERTS = ("/api/v1/namespaces/monitoring/services/"
             "kps-kube-prometheus-stack-alertmanager:9093/proxy/api/v2/alerts")
ALERT_FIELDS = ("alertname", "namespace", "deployment", "pod", "container")  # what alert_summary passes on


def load_expected() -> dict:
    return yaml.safe_load((SCENARIOS / "expected.yaml").read_text())


def scenario_deployment(name: str) -> str:
    """Name of the Deployment in scenarios/<name>.yaml."""
    for doc in yaml.safe_load_all((SCENARIOS / f"{name}.yaml").read_text()):
        if doc and doc.get("kind") == "Deployment":
            return doc["metadata"]["name"]
    raise ValueError(f"no Deployment in scenarios/{name}.yaml")


def fetch_alerts() -> list[dict]:
    out = subprocess.run(["kubectl", "get", "--raw", AM_ALERTS], capture_output=True, text=True,
                         check=True, timeout=30)
    return json.loads(out.stdout)


def matching_alerts(alerts: list[dict], alertname: str, deployment: str) -> list[dict]:
    """Alerts with this name for this scenario's Deployment: by the `deployment` label, or by a pod
    named <deployment>-<replicaset hash>-<pod hash> (so `catalog` never matches `catalog-v2-...`)."""
    pod_re = re.compile(rf"^{re.escape(deployment)}-[a-z0-9]+-[a-z0-9]+$")
    found = []
    for a in alerts:
        labels = a.get("labels", {})
        if labels.get("alertname") != alertname or labels.get("namespace") != NAMESPACE:
            continue
        if labels.get("deployment") == deployment or pod_re.match(labels.get("pod", "")):
            found.append(a)
    return sorted(found, key=lambda a: a.get("startsAt", ""))


def seen_by_agent(alert: dict) -> dict:
    """The fields the agent and the baseline get (same as agent.graph.alert_summary, minus startsAt)."""
    labels, ann = alert.get("labels", {}), alert.get("annotations", {})
    fields = {k: labels.get(k) for k in ALERT_FIELDS}
    fields["summary"] = ann.get("summary") or ann.get("description")
    return {k: v for k, v in fields.items() if v}


def describe(alert: dict) -> dict:
    status = alert.get("status", {})
    return {"state": status.get("state"), "silenced_by": status.get("silencedBy", []),
            "startsAt": alert.get("startsAt"), "fingerprint": alert.get("fingerprint"),
            "labels": alert.get("labels", {}), "annotations": alert.get("annotations", {}),
            "seen_by_agent_and_baseline": seen_by_agent(alert)}


def started_since(alerts: list[dict], since_utc: str | None) -> list[dict]:
    """Drop alerts that started before `since_utc` (ISO, UTC). A deleted scenario's alert keeps firing
    for up to 5 min (keep_firing_for), so the runner must not pick up the previous run's alert."""
    if not since_utc:
        return alerts
    return [a for a in alerts if a.get("startsAt", "") >= since_utc]


def wait_for_alert(scenario: str, timeout: int, since_utc: str | None = None, poll: int = 10,
                   fetch=fetch_alerts) -> list[dict]:
    """Poll Alertmanager until the scenario's expected alert exists (any state), or the timeout ends."""
    alertname = load_expected()[scenario]["alert"]
    deployment = scenario_deployment(scenario)
    deadline = time.monotonic() + timeout
    while True:
        found = started_since(matching_alerts(fetch(), alertname, deployment), since_utc)
        if found or time.monotonic() >= deadline:
            return found
        time.sleep(poll)


def silence_ids() -> list[str]:
    """IDs of active silences that match namespace="scenarios" (empty list = the webhook is live)."""
    out = subprocess.run(
        ["kubectl", "-n", "monitoring", "exec", "alertmanager-kps-kube-prometheus-stack-alertmanager-0",
         "-c", "alertmanager", "--", "amtool", "silence", "query", "-q", 'namespace="scenarios"',
         "--alertmanager.url=http://localhost:9093"],
        capture_output=True, text=True, timeout=30)
    return [line.strip() for line in out.stdout.splitlines() if line.strip()]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("scenario", help="e.g. crashloop-02")
    p.add_argument("--wait", type=int, default=0, help="poll up to N seconds for the alert")
    args = p.parse_args()

    alertname = load_expected()[args.scenario]["alert"]
    deployment = scenario_deployment(args.scenario)
    found = wait_for_alert(args.scenario, args.wait)
    if not found:
        print(f"{args.scenario}: no {alertname} alert for deployment {deployment} yet")
        return 1
    print(f"{args.scenario}: {len(found)} {alertname} alert(s) for deployment {deployment}")
    for a in found:
        print(json.dumps(describe(a), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
