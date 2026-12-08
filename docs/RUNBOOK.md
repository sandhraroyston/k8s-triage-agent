# Runbook: operating the K8s Triage Agent

How to run, test, evaluate, change and debug everything in this repo, as it was actually done. First-time setup is
in the [README](../README.md#setup); this file covers day-to-day work on a machine that is already set up.

Markers on every block:

- **(cluster)** changes the cluster. **(paid)** makes OpenAI calls, with the expected count and cost.
- **(WSL terminal)** must run in its own WSL terminal, not behind `!` in a Claude Code session (long jobs, `sudo`,
  watches, port-forwards). Everything else is read-only and free.
- Silence the scenarios namespace before an eval, otherwise every broken scenario also starts paid runs in the pod
  (usually 2 runs, about $0.01, per break: the scenario's alert and DeploymentReplicasUnavailable).

## Contents

1. [Start of a session](#1-start-of-a-session)
2. [Tests](#2-tests)
3. [Break a scenario and approve or reject the fix](#3-break-a-scenario-and-approve-or-reject-the-fix)
4. [Read a run](#4-read-a-run)
5. [Free end-to-end test](#5-free-end-to-end-test)
6. [Run the agent on the laptop](#6-run-the-agent-on-the-laptop)
7. [Run the evaluation](#7-run-the-evaluation)
8. [Check the judge](#8-check-the-judge)
9. [Ship a code change: new image, rollout, rollback](#9-ship-a-code-change-new-image-rollout-rollback)
10. [Change the Secret](#10-change-the-secret)
11. [Change or prove RBAC](#11-change-or-prove-rbac)
12. [Change alerting (rules, Alertmanager)](#12-change-alerting-rules-alertmanager)
13. [Postgres and runbooks](#13-postgres-and-runbooks)
14. [Troubleshooting](#14-troubleshooting)

## 1. Start of a session

```bash
kubectl get nodes                                    # Ready
kubectl -n triage get pods                           # triage-agent and postgres 1/1 Running
kubectl -n triage get deploy triage-agent -o jsonpath='{.spec.template.spec.containers[0].image}{"\n"}'   # triage-agent:0.1.2
kubectl get --raw '/api/v1/namespaces/triage/services/triage-agent:8080/proxy/healthz'                     # {"status":"ok"}
kubectl -n scenarios get deploy,pods                 # empty unless you broke something on purpose
```

Open runs. An `awaiting_approval` run blocks new runs for its fingerprint until someone answers it (one blocked
DeploymentReplicasUnavailable for 4.5 h in Phase 5), so check before breaking anything:

```bash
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

No `OPEN` lines = nothing blocked. An `OPEN ... awaiting_approval` line: approve or reject it (section 3).

Port-forwards, only when needed **(WSL terminal, one each; they die when the pod is replaced)**:

```bash
kubectl -n triage port-forward svc/triage-agent 18080:8080                              # approve/reject
kubectl -n monitoring port-forward svc/kps-kube-prometheus-stack-prometheus 9090         # laptop runs, eval
kubectl -n triage port-forward svc/postgres 5432                                        # laptop runs, eval, runbooks
```

## 2. Tests

```bash
uv sync
uv run pytest -q              # 70 passed: fakes and stubs only, no model, no cluster calls
```

## 3. Break a scenario and approve or reject the fix

**(cluster, paid: about 2 runs, ~$0.01)**. The 12 scenarios and their answers: `scenarios/*.yaml`,
`scenarios/expected.yaml`. Time to alert after apply: config ~1.5 min, OOM ~1.5 min, readiness ~3 min,
crashloop ~4.5 min.

```bash
kubectl apply -f scenarios/crashloop-01.yaml
kubectl -n triage logs deploy/triage-agent -f        # WSL terminal: watch "alerts: started=[...]" and the run
```

The log line `alerts: started=['<thread_id>']` gives the thread id. With the port-forward on 18080 running:

```bash
set -a; . ./.env; set +a                             # loads APPROVAL_TOKEN into this shell without printing it
curl -s localhost:18080/runs/<thread_id>             # status, diagnosis, grounding, proposed commands
curl -s -X POST localhost:18080/runs/<thread_id>/approve -H "X-Approval-Token: $APPROVAL_TOKEN" \
  -H 'Content-Type: application/json' -d '{"by": "you", "comment": "looks right"}'
# or .../reject with the same body: the run escalates with your comment as the reason
```

Answers: 200 done; 401 wrong token (checked first); 404 unknown thread; 409 busy or not waiting; 422 no `by`.
Approve only records the decision: apply the commands yourself if you want the fix. Then clean up **(cluster)**:

```bash
kubectl delete -f scenarios/crashloop-01.yaml
```

Run the open-runs check (section 1) afterwards: answer the DeploymentReplicasUnavailable run too.

## 4. Read a run

Without a port-forward (read-only):

```bash
kubectl get --raw '/api/v1/namespaces/triage/services/triage-agent:8080/proxy/runs/<thread_id>'
```

Statuses: `running`, `awaiting_approval`, `approved`, `escalated`, `failed` (error in this process, traceback in
the pod log), `stopped` (left over with no known error, e.g. killed by a restart mid-gather). Every run is also a
Langfuse session named by its thread id, with each model call, tool call, token count and cost.

## 5. Free end-to-end test

Proves Alertmanager -> webhook -> pod -> graph -> Postgres without a model call: an alert outside
`ALLOWED_NAMESPACES` escalates in `triage`. Adds an alert to Alertmanager that expires after 3 minutes.

```bash
end=$(date -u -d '+3 min' +%FT%TZ); kubectl -n monitoring exec alertmanager-kps-kube-prometheus-stack-alertmanager-0 -c alertmanager -- amtool alert add alertname=PathTest namespace=phase5-test severity=info --end="$end" --alertmanager.url=http://localhost:9093
sleep 20; kubectl -n triage logs deploy/triage-agent --since=2m | grep -E 'POST /alerts|alerts:|ESCALATE'
```

Expected: `POST /alerts ... 200` and `ESCALATE PathTest phase5-test/None: namespace 'phase5-test' is outside
ALLOWED_NAMESPACES`. (Without `--start`, Alertmanager sets startsAt = the end time, so the thread id carries a
time in the future; each new `--end` gives a new thread.)

## 6. Run the agent on the laptop

**(paid: 1 run, ~$0.005)**. Needs the Prometheus (9090) and Postgres (5432) port-forwards, and the recording's
scenario running and visibly broken: the agent investigates the live cluster, not the recording.

```bash
kubectl apply -f scenarios/crashloop-01.yaml          # (cluster); wait ~2 min
uv run python scripts/run_agent.py recordings/crashloop-01.json --decision reject   # ask | approve | reject; --save; --no-trace
kubectl delete -f scenarios/crashloop-01.yaml          # (cluster)
```

Never run a laptop uvicorn that receives alerts while the pod does: two processes mean duplicate runs.

## 7. Run the evaluation

**(cluster, paid: about $0.50 for all stages)**. Breaks each of the 12 scenarios once, runs the agent 3 times on
its real alert, auto-rejects, cleans up. Results land in `eval/results/<name>/`. Every stage is resumable:
finished runs are skipped on a rerun.

1. Silence `scenarios`, so the pod does not also run (the runner refuses to start without it) **(cluster)**:

   ```bash
   kubectl -n monitoring exec alertmanager-kps-kube-prometheus-stack-alertmanager-0 -c alertmanager -- amtool silence add 'namespace="scenarios"' --duration=24h --author=<name> --comment="eval" --alertmanager.url=http://localhost:9093
   ```

2. Port-forwards for Prometheus (9090) and Postgres (5432); `kubectl -n scenarios get deploy,pods` empty.
3. Stages **(WSL terminal; the agent stage takes about 40 minutes)**:

   ```bash
   mkdir -p eval/results/<name>
   uv run python -m eval.run_eval agent --out eval/results/<name> 2>&1 | tee eval/results/<name>/agent.log
   uv run python -m eval.run_eval baseline --out eval/results/<name>
   uv run python -m eval.run_eval bestguess --out eval/results/<name> --repeats 1
   uv run python -m eval.run_eval judge --out eval/results/<name>
   uv run python -m eval.report --out eval/results/<name>          # free: results.md + results.csv
   ```

   Options: `--scenarios config-01 oom-02` (a subset), `--repeats N`, `--alert-wait 600`, `--seed N` (judge order),
   `--no-trace`. Every run and stage records `git` and `git_dirty`: commit first, so `git_dirty` is empty.
4. Expire the silence **(cluster)**:

   ```bash
   kubectl -n monitoring exec alertmanager-kps-kube-prometheus-stack-alertmanager-0 -c alertmanager -- amtool silence query --alertmanager.url=http://localhost:9093
   kubectl -n monitoring exec alertmanager-kps-kube-prometheus-stack-alertmanager-0 -c alertmanager -- amtool silence expire <id> --alertmanager.url=http://localhost:9093
   ```

Check one scenario's alert by hand without the agent: `uv run python -m eval.alerts crashloop-02 --wait 480`.
Break all 12 once without the agent (refuses to run without the silence) **(cluster, WSL terminal)**:
`bash eval/check_scenarios.sh 2>&1 | tee eval/scenario-checks.txt`.

`scenarios/expected.yaml` and `eval/rubric.md` were frozen at the Phase 7 run: changing them makes new results
incomparable with `eval/results/phase7/`.

## 8. Check the judge

Free. Writes blind case files (the judge's label hidden) for labelling, then scores agreement.

```bash
uv run python -m eval.handcheck make --out eval/results/phase7 --set borderline    # handcheck.md, -key.json, -labels.yaml
uv run python -m eval.handcheck make --out eval/results/phase7 --set agent         # secondmodel-agent.*: all 36 agent runs
# fill in the labels in the -labels.yaml file (correct | partly_correct | wrong), then:
uv run python -m eval.handcheck score --out eval/results/phase7 --set borderline
uv run python -m eval.handcheck score --out eval/results/phase7 --set agent
uv run python -m eval.report --out eval/results/phase7
```

`make` never overwrites an existing labels file. Every file carries a `labeller` field: the Phase 7 labels are a
second-model review (Claude), not human labels. Human labels go in a new labels file with their own `labeller`.

## 9. Ship a code change: new image, rollout, rollback

Only `agent/`, `api/`, `pyproject.toml` and `uv.lock` go into the image (`.dockerignore` is an allowlist). No
model calls; about 15 minutes.

1. Check what changes (read-only): `git log --oneline -- agent api pyproject.toml uv.lock` and `uv run pytest -q`.
   Run the open-runs check (section 1): a rollout kills runs that are mid-gather.
2. Build and import **(WSL terminal; `sudo` because the user is deliberately not in the root-equivalent docker group)**:

   ```bash
   sudo systemctl start docker
   sudo docker build -t triage-agent:0.1.N . 2>&1 | tee logs/build-0.1.N.log
   sudo docker run --rm --entrypoint grep triage-agent:0.1.N -c "<a line you changed>" /app/agent/<file>.py   # proves the new code is inside
   sudo docker run --rm --entrypoint id triage-agent:0.1.N                                                  # uid=10001
   sudo docker save --platform linux/amd64 triage-agent:0.1.N | sudo k3s ctr images import -
   sudo k3s ctr images ls | grep triage-agent | awk '{print $1, $3}'
   sudo systemctl stop docker.socket docker
   ```

   `--platform linux/amd64` skips the attestation manifest Docker 29 adds, which `ctr import` can fail on.
3. Change `image:` in `deploy/agent.yaml` to the new tag (and the header comment), then **(cluster)**:

   ```bash
   kubectl diff -f deploy/agent.yaml | grep '^[-+] ' | grep -v last-applied   # only generation and image; anything else = drift, stop
   kubectl apply -f deploy/agent.yaml && kubectl -n triage rollout status deploy/triage-agent --timeout=100s
   ```

   `Recreate`: the old pod stops before the new one starts (10-20 s down; Alertmanager retries).
4. Verify: section 1 (image, healthz), `kubectl -n triage exec deploy/triage-agent -- grep -c "<changed line>" /app/agent/<file>.py`,
   section 5 (free test), and the open-runs check (the old threads are still there).
5. Update the image tag in the README's Setup and in `CLAUDE.md`, commit, push.

Rollback **(cluster)**: set the previous tag in `deploy/agent.yaml` and apply. Earlier images stay in k3s
(`sudo k3s ctr images ls`); 0.1.0 and 0.1.1 are kept.

## 10. Change the Secret

**(cluster)** Secret `triage-agent` holds OPENAI_API_KEY, LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, APPROVAL_TOKEN and
DATABASE_URL. It is built from `.env` in a subshell: values are never printed, never written to disk, not visible
in `ps`, and the database host is rewritten for the cluster.

```bash
kubectl -n triage delete secret triage-agent
(set -a; . ./.env; set +a; DB="${DATABASE_URL/@localhost:/@postgres.triage.svc:}"; DB="${DB/@127.0.0.1:/@postgres.triage.svc:}"; for v in OPENAI_API_KEY LANGFUSE_PUBLIC_KEY LANGFUSE_SECRET_KEY APPROVAL_TOKEN; do [ -n "${!v}" ] || { echo "MISSING $v"; exit 1; }; done; case "$DB" in *@postgres.triage.svc:*) ;; *) echo "DATABASE_URL host not rewritten"; exit 1;; esac; kubectl create secret generic triage-agent -n triage --from-env-file=<(printf 'OPENAI_API_KEY=%s\nLANGFUSE_PUBLIC_KEY=%s\nLANGFUSE_SECRET_KEY=%s\nAPPROVAL_TOKEN=%s\nDATABASE_URL=%s\n' "$OPENAI_API_KEY" "$LANGFUSE_PUBLIC_KEY" "$LANGFUSE_SECRET_KEY" "$APPROVAL_TOKEN" "$DB"))
kubectl -n triage describe secret triage-agent         # key names and sizes only
kubectl -n triage rollout restart deploy/triage-agent  # the pod reads the Secret at start
```

Never print, cat or commit `.env`. Settings that are not secret live as plain env in `deploy/agent.yaml`.

## 11. Change or prove RBAC

The Role (`deploy/agent-rbac.yaml`) allows exactly what the tools call, in `scenarios` only: pods get/list, pods/log
get, events list, deployments get. After any change **(cluster)**:

```bash
kubectl diff -f deploy/agent-rbac.yaml
kubectl apply -f deploy/agent-rbac.yaml
bash scripts/rbac_proof.sh | tee docs/rbac-proof.txt   # read-only; exit 0 only if all 45 checks pass
```

Adding a tool that reads a new resource (e.g. Services) needs a new rule here, the script updated to expect it,
and a new proof.

## 12. Change alerting (rules, Alertmanager)

Rules **(cluster)**: edit `deploy/alert-rules.yaml` (keep the `release: kps` label or the operator ignores it).

```bash
kubectl diff -f deploy/alert-rules.yaml; echo "diff exit=$?"     # 0 = live already matches the file
kubectl apply -f deploy/alert-rules.yaml
```

Alertmanager **(cluster)**: edit `deploy/kps-values.yaml`, compare with what is live, upgrade pinned to the installed
chart version:

```bash
helm get values kps -n monitoring -o yaml                          # compare with the file before changing anything
helm upgrade kps prometheus-community/kube-prometheus-stack --version 93.11.0 -n monitoring -f deploy/kps-values.yaml
kubectl get --raw '/api/v1/namespaces/monitoring/services/kps-kube-prometheus-stack-alertmanager:9093/proxy/api/v2/status' | python3 -c "import json,sys; print(json.load(sys.stdin)['config']['original'])"   # the config as loaded; the URL shows as <secret>
```

Prometheus history as time ranges (read-only, needs the 9090 port-forward):
`uv run python scripts/prom_range.py '<PromQL>' --start <ISO> --end <ISO> [--step 15] [--as-time]`.

## 13. Postgres and runbooks

```bash
uv run python -m agent.store                   # 5432 port-forward: checkpointer tables, migrations, stored threads
uv run python scripts/load_runbooks.py         # reload runbooks/*.md into Postgres full-text search after editing them
```

## 14. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| A broken scenario starts no run | An open run for the same fingerprint (`skip ...: open run <id>` in the pod log), or the alert is silenced | Open-runs check (section 1) and answer it; `amtool silence query` |
| No new alert after re-applying a scenario | `keep_firing_for: 5m` kept the old alert (same startsAt, `already stored`) | Delete, wait until the alert resolves, re-apply |
| crashloop alert takes ~5 min | Fast crashes are rarely scraped while in CrashLoopBackOff; `max_over_time[3m]` catches them eventually | Wait; the eval waits up to 600 s |
| `curl localhost:18080` fails, `Empty reply` | The port-forward died with the old pod, or runs in Windows instead of WSL | Restart it in a WSL terminal |
| 401 on approve | Token not loaded in this shell, or `.env` and the Secret differ | `set -a; . ./.env; set +a`; recreate the Secret (section 10) |
| Pod `ErrImageNeverPull` | The tag in `deploy/agent.yaml` is not in k3s | `sudo k3s ctr images ls`; import it or roll back |
| `permission denied ... docker.sock` | Expected: the user is not in the docker group | `sudo docker` |
| A `!` command moved to the background in Claude Code | `!` commands time out after 120 s | Run it in a WSL terminal with `tee` |
| `tee: No such file or directory` | The output folder does not exist | `mkdir -p <folder>` first |
| Run shows `stopped` | The process restarted while the run was mid-gather | Not resumable; the next alert starts a new run |
| Eval agent stage aborts at preflight | No silence, Prometheus or Postgres port-forward missing, or `scenarios` not empty | Fix what the ABORT lines name |
| Langfuse traces missing | Wrong region URL (`LANGFUSE_BASE_URL`; the project is US) | Check without printing values; fix `.env` or `deploy/agent.yaml` |
