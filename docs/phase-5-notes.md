# Phase 5: The agent in the cluster, read-only

Phase 5 moved the triage API from a uvicorn process on the laptop into the cluster: one image, a
read-only ServiceAccount limited to `scenarios`, a Secret built from `.env` on the command line, a
hardened Deployment and a Service that Alertmanager's webhook now calls. Reduced scope: no executor;
a human applies approved fixes.

Done-when met (2026-12-07): a real `PodCrashLooping` alert went Alertmanager -> `triage-agent.triage.svc`
-> run paused at approval; the agent pod was deleted and the new pod still showed the run
`awaiting_approval`; it was approved through the new pod. `scripts/rbac_proof.sh` shows the agent cannot
change anything (45 checks, all passed, `docs/rbac-proof.txt`).

## Files added or changed

| File | Role |
|---|---|
| `Dockerfile` (new) | Two stages. Build: `ghcr.io/astral-sh/uv:python3.12-bookworm-slim`, `uv sync --locked --no-install-project --no-dev` on `pyproject.toml` + `uv.lock` first, then `agent/` and `api/`. Runtime: `python:3.12-slim-bookworm`, user 10001, code owned by root, `uvicorn api.main:app --port 8080 --workers 1` |
| `.dockerignore` (new) | Allowlist: everything ignored except `pyproject.toml`, `uv.lock`, `agent/`, `api/` |
| `deploy/agent-rbac.yaml` (new) | ServiceAccount `triage-agent` (triage); Role + RoleBinding `triage-agent-read` in `scenarios`: pods get/list, pods/log get, events list, deployments get |
| `deploy/agent.yaml` (new) | Deployment `triage-agent` (triage) + ClusterIP Service `triage-agent:8080`. Secrets via `envFrom: secretRef`, non-secret settings as plain env |
| `deploy/kps-values.yaml` | Webhook URL: WSL IP -> `http://triage-agent.triage.svc:8080/alerts` |
| `scripts/rbac_proof.sh` (new) | Read-only proof: 38 `kubectl auth can-i --as` checks + 7 real API calls with the pod's own token; exit 0 only if all pass |
| `docs/rbac-proof.txt` (new) | Saved output of the proof script |
| Secret `triage-agent` (cluster only, not in git) | OPENAI_API_KEY, LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, APPROVAL_TOKEN, DATABASE_URL (host `postgres.triage.svc`) |

No Python code changed. Image: `triage-agent:0.1.0` (545 MB on disk, 95.9 MB compressed).

## Design decisions

| Decision | Reason |
|---|---|
| Dependencies layer before the code | A code change rebuilds in seconds; the 91-package layer (13 s) stays cached |
| `uv sync --locked` | The build fails if `uv.lock` does not match `pyproject.toml`, so the image has exactly the tested versions |
| `--no-install-project`, code run from `/app` | The declared `src/k8s_triage_agent` package is unused; runs the same way as `uv run uvicorn` on the laptop |
| Two stages, both bookworm + Python 3.12 | No uv or cache in the runtime image; compiled wheels (psycopg-binary, pydantic-core) match its glibc |
| Numeric `USER 10001:10001`, code owned by root | `runAsNonRoot` can only verify a numeric user; the app cannot modify its own code |
| `.dockerignore` as an allowlist | `.env`, `logs/`, `recordings/`, `.git` and any future file stay out by default; build context 660 kB |
| Tag `0.1.0`, `imagePullPolicy: Never`, no registry | Image imported into k3s containerd; `:latest` would default to `Always` and try Docker Hub |
| `sudo docker`, user not in the `docker` group | The `docker` group is root-equivalent (`docker run -v /:/host`) |
| `docker save --platform linux/amd64` | Skips the attestation manifest Docker 29 adds, which `ctr import` can fail on |
| Namespaced Role in `scenarios`, ServiceAccount in `triage` | The API server enforces the same namespace limit as `ALLOWED_NAMESPACES` (defence in depth); the agent cannot read `triage` (Postgres, its own Secret) or `monitoring` |
| Rules taken from the tools' API calls, not the plan | Plan had services, configmaps, replicasets, `watch`; no tool uses them. Least privilege = what is used |
| No Secrets, configmaps, exec, portforward, eviction, write verbs | `describe_pod` shows which configmap/secret an env var refers to (from the pod spec), never the values |
| Secret built with `--from-env-file=<(printf ...)` from `.env` in a subshell | Values never printed, never on disk, not in `ps` (`printf` is a builtin); checks run first and print only names |
| Only real secrets in the Secret; settings as plain env | Settings are reviewable in git and in `kubectl get deploy -o yaml` |
| 1 replica, `strategy: Recreate` | Running set and start lock are process-local: two pods, even during a rollout, mean duplicate runs |
| `automountServiceAccountToken: true`, with a comment | `agent/k8s.py` loads in-cluster config at import; without the token the app fails at startup |
| `readOnlyRootFilesystem`, `/tmp` emptyDir (64Mi), `HOME=/tmp` | Code execution cannot change the app or drop tools on disk; library caches go to `/tmp` |
| `allowPrivilegeEscalation: false`, all capabilities dropped, seccomp `RuntimeDefault` | Standard restricted pod security |
| startup (60 s), readiness, liveness (3 x 20 s) probes on `/healthz` | Startup covers imports + pool + `setup()`; liveness is generous because a restart kills runs mid-gather |
| Memory 256Mi request / 384Mi limit, CPU request 50m, no CPU limit | A memory limit protects the 8 GB node; a CPU limit would only throttle runs |
| Webhook to the Service DNS name | Survives `wsl --shutdown` (the WSL IP did not) |
| `helm upgrade --version 93.11.0 -f deploy/kps-values.yaml` after comparing live values | No hidden chart upgrade; the file is the source of truth and differed only in the URL |
| Same Postgres for laptop and pod | Runs stored by the laptop are visible to the pod; one checkpoint history |

## Problems hit

| Problem | Cause | Fix |
|---|---|---|
| `permission denied ... docker.sock` | User `jarvis` not in the `docker` group | `sudo docker` (kept out of the group on purpose) |
| Full import in `docker run` failed: `ConfigException: Service host/port is not set` then `Invalid kube-config file` | `agent/k8s.py` needs in-cluster config or a kubeconfig; a plain container has neither | Expected outside a pod; checked dependencies without `agent.k8s`; the pod loads in-cluster config |
| `LANGFUSE_BASE_URL: DIFFERS` | Langfuse project is in the US region; `.env`'s `LANGFUSE_HOST` was a stale EU value (SDK v5 reads `BASE_URL`) | Deployment uses `https://us.cloud.langfuse.com` for both; found by a check that compares without printing values |
| `curl localhost:18080` failed | Port-forward started outside WSL / not running | Run port-forwards in a WSL terminal |
| `kube<all>system` label in the proof | `${ns/-/<all>}` replaced the first `-` in any namespace | Label set only when the namespace is exactly `-` |
| `kubectl create --raw` to Alertmanager: `UnsupportedMediaType` | kubectl does not send `Content-Type: application/json` | `amtool alert add` inside the Alertmanager pod |
| Alertmanager status API shows `url: <secret>` | Alertmanager masks webhook URLs | Read the operator's `alertmanager-...-generated` Secret and the `Completed loading of configuration file` log line |
| Laptop `curl :8080` still 200 after "stopping" uvicorn | The laptop uvicorn (started an hour earlier) was still running | `kill` its `uv run` PID; the pod's uvicorn also shows in `ps` (`/app/.venv/...`) and must be left alone |
| Approve after the pod delete: `Empty reply`, then `Failed to connect` | A port-forward to a Service attaches to one pod and dies with it | Start a new port-forward after any pod restart |
| DeploymentReplicasUnavailable started no run | `skip ...: open run e4d6cfd767765367-2026-12-07T10:43:14.425Z`, a third Phase 4 run still `awaiting_approval` that step 0 missed | Rejected; a read-only check in the pod listed all 11 stored threads: none open |

## Findings from the live run

- **Dedupe worked across processes and a restart.** The skip came from a run stored by the laptop in Phase 4.
- **The "no timeout" limit seen live.** An `awaiting_approval` run blocked its fingerprint for 4.5 hours.
- **DeploymentReplicasUnavailable's fingerprint repeats across reruns of a scenario.** Its `pod` label is the
  kube-state-metrics pod, so it does not change when the broken pod does; PodCrashLooping's does. Phase 7's
  eval runner must close the DRU run of each scenario, or the next scenario's DRU is skipped.
- **5 tool calls** on this run (dev-set max 4, cap 8), grounding 0.8. Same as Phase 4 run A.
- **`&lt;value&gt;`** in the proposed command again (known model quirk).
- **`amtool` without `--start`:** Alertmanager sets `startsAt = endsAt`, so the test thread id had the end time.

## Known limits (new or changed)

- Secrets are base64 in the k3s datastore, not encrypted at rest (k3s needs `--secrets-encryption`).
- No NetworkPolicy: the pod can reach anything in the cluster and the internet (it needs OpenAI and Langfuse).
- Rebuilds are manual (start Docker, new tag, build, import, update `deploy/agent.yaml`); no registry, no CI.
- Downtime of ~10-20 s on every rollout (`Recreate`); Alertmanager retries failed webhooks.
- `usage` in `GET /runs` is null after a pod restart (unchanged from Phase 4); Langfuse keeps the cost.
- `awaiting_approval` runs never time out (unchanged; now seen live).

## Test results

| | Before Phase 5 | After |
|---|---|---|
| `uv run pytest -q` | 46 passed | 46 passed (no Python code changed) |
| RBAC proof | none | 45/45 passed (38 `auth can-i` + 7 real calls with the pod token) |
| Image | none | 545 MB disk / 95.9 MB compressed; UID 10001, no `.env`, `/app` read-only |
| Pod memory at rest | 128Mi of a 384Mi limit | |

Live (2026-12-07, UTC):

| Check | Result |
|---|---|
| Synthetic alert via `amtool` (namespace `phase5-test`) | Alertmanager -> pod in 9.9 s (`group_wait` 10 s); run escalated before any model call; $0 |
| crashloop-01, PodCrashLooping | Run `40f6fd853ceb5041-2026-12-07T15:14:14.425Z`: crashloop, confidence 0.95, grounding 0.8, 5 tool calls, correct cause (missing `DATABASE_URL`) |
| Pod deleted (`f9pf2` -> `hftx4`) | Run still `awaiting_approval` in the new pod; approved -> `approved` |
| Stored threads after the phase | 11: 3 approved, 8 escalated, none open |
| Spend this phase | 1 model run, about $0.005 (credit about $4.85 left, estimate) |

CV line: deployed the agent to Kubernetes as a non-root, read-only-filesystem pod with a namespaced read-only
Role; a script proves with `kubectl auth can-i` and the pod's own token that it cannot write, exec or read
Secrets; a paused human-approval run survived the pod being deleted.

## Checks to reuse

Secret from `.env` (prints only names or `created`; the DB host is rewritten for the cluster):

```
(set -a; . ./.env; set +a; DB="${DATABASE_URL/@localhost:/@postgres.triage.svc:}"; DB="${DB/@127.0.0.1:/@postgres.triage.svc:}"; for v in OPENAI_API_KEY LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY APPROVAL_TOKEN; do [ -n "${!v}" ] || { echo "MISSING $v"; exit 1; }; done; case "$DB" in *@postgres.triage.svc:*) ;; *) echo "DATABASE_URL host not rewritten"; exit 1;; esac; kubectl create secret generic triage-agent -n triage --from-env-file=<(printf 'OPENAI_API_KEY=%s\nLANGFUSE_PUBLIC_KEY=%s\nLANGFUSE_SECRET_KEY=%s\nAPPROVAL_TOKEN=%s\nDATABASE_URL=%s\n' "$OPENAI_API_KEY" "$LANGFUSE_PUBLIC_KEY" "$LANGFUSE_SECRET_KEY" "$APPROVAL_TOKEN" "$DB"))
kubectl -n triage describe secret triage-agent    # key names and sizes only
```

Open runs (read-only, inside the pod; any `OPEN` line blocks new runs for that fingerprint):

```
kubectl -n triage exec -i deploy/triage-agent -- python - <<'PY'
import json, urllib.parse, urllib.request
from collections import Counter
from agent.store import open_pool
pool = open_pool()
with pool.connection() as c:
    ids = [r["thread_id"] for r in c.execute("SELECT DISTINCT thread_id FROM checkpoints ORDER BY 1").fetchall()]
pool.close()
count = Counter()
for t in ids:
    r = json.load(urllib.request.urlopen("http://localhost:8080/runs/" + urllib.parse.quote(t)))
    count[r["status"]] += 1
    if r["status"] in ("awaiting_approval", "running"):
        print("OPEN", t, r["status"], r["alert"]["alertname"])
print(len(ids), "threads:", dict(count))
PY
```

Free end-to-end path test (no model call; namespace outside the allowlist):

```
end=$(date -u -d '+3 min' +%FT%TZ); kubectl -n monitoring exec alertmanager-kps-kube-prometheus-stack-alertmanager-0 -c alertmanager -- amtool alert add alertname=Phase5WebhookTest namespace=phase5-test severity=info --end="$end" --alertmanager.url=http://localhost:9093
kubectl -n triage logs deploy/triage-agent --since=60s | grep -E 'POST /alerts|alerts:'
```

## Lines to change in the project status file (CLAUDE.md; already applied in step 9)

- `## Done`: add Phase 5 (agent in the cluster, read-only) with the done-when evidence above.
- `## Environment`: the API runs in the cluster; dev setup no longer needs the laptop uvicorn or the WSL IP step.
- `## Code map`: add `Dockerfile`, `.dockerignore`, `deploy/agent-rbac.yaml`, `deploy/agent.yaml`, `scripts/rbac_proof.sh`.
- Model spend: about $4.85 left after Phase 5 (estimate).
- `## Open items`: add the DRU fingerprint finding for Phase 7 and the stale-run check; keep docs drift and limits.
- `## Later phases`: Phase 5 moves to Done; Phase 7 is NEXT.
