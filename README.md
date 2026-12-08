# K8s Triage Agent

A LangGraph agent that takes a firing Prometheus alert, gathers evidence from the cluster with **read-only** tools,
writes a root-cause diagnosis with quoted evidence, proposes a `kubectl` fix, and **waits for a human to approve it**.
The agent never changes the cluster: a human applies approved fixes.

Evaluated on 12 broken-on-purpose workloads (3 runs each, real alerts, blind LLM judge with a rubric frozen before
the first run):

| | Agent (read-only tools) | Same model, no tools |
|---|---|---|
| Correct root cause (judge, pre-registered) | **34/36** (2 partly, 0 wrong) | 0/36 (answered `unknown` 36/36) |
| Correct root cause (second-model review) | 31/36 (5 partly, 0 wrong) | not reviewed |
| Approval / escalation as expected | 36/36 | n/a |
| Median time to diagnosis | 16.0 s | 1.7 s |
| Model cost per run | ~$0.005 | ~$0.0004 |

Stack: Python 3.12, LangGraph, gpt-4.1-mini (agent) and gpt-4.1 (judge) via langchain-openai, FastAPI, Postgres
(checkpoints + runbook search), Langfuse tracing, k3s, kube-prometheus-stack.

## Contents

- [Architecture](#architecture)
- [How a run works](#how-a-run-works)
- [Safety design](#safety-design)
- [Results](#results)
- [Failure analysis](#failure-analysis)
- [RBAC proof](#rbac-proof)
- [Example traces](#example-traces)
- [Setup](#setup)
- [How it was built](#how-it-was-built)
- [Known limits](#known-limits)
- [Future work](#future-work)
- [Repository layout](#repository-layout)

## Architecture

```mermaid
flowchart LR
    subgraph cluster["k3s cluster"]
        subgraph scenarios["namespace: scenarios"]
            apps["Broken test apps<br/>(crashloop, oom, config, readiness)"]
        end
        subgraph monitoring["namespace: monitoring"]
            prom["Prometheus<br/>+ kube-state-metrics"]
            am["Alertmanager"]
        end
        subgraph triage["namespace: triage"]
            api["triage-agent pod<br/>FastAPI + LangGraph<br/>(non-root, read-only fs)"]
            pg[("Postgres<br/>checkpoints + runbooks")]
        end
        k8sapi["Kubernetes API"]
    end
    openai["OpenAI<br/>gpt-4.1-mini"]
    lf["Langfuse Cloud<br/>(traces)"]
    human(["On-call human"])

    apps -- metrics --> prom
    prom -- alert rules --> am
    am -- "webhook POST /alerts" --> api
    api -- "read-only Role<br/>(scenarios only)" --> k8sapi
    k8sapi -. pods, events, logs .-> apps
    api -- PromQL --> prom
    api -- "checkpoint / runbook search" --> pg
    api --> openai
    api --> lf
    human -- "GET /runs, POST approve | reject<br/>(X-Approval-Token)" --> api
    human -- "applies the approved kubectl fix" --> apps
```

- **One run per incident.** The webhook starts a run per new firing alert, keyed by `fingerprint-startsAt`. A
  repeat of the same alert is skipped, and so is a new alert whose fingerprint still has a run open (a flapping alert).
- **Runs survive restarts.** Every step is checkpointed in Postgres (`PostgresSaver`). A run paused at approval was
  approved through a new pod after the old one was deleted.
- **The agent can only read.** Its ServiceAccount has a namespaced Role in `scenarios` (pods get/list, pods/log get,
  events list, deployments get). No Secrets, no exec, no write verbs, nothing in other namespaces.

## How a run works

```mermaid
flowchart LR
    S((alert)) --> triage
    triage -- "namespace not allowed" --> escalate
    triage --> gather
    gather -- "tool calls (cap 8)" --> tools
    tools --> gather
    gather --> diagnose
    diagnose -- "no diagnosis" --> escalate
    diagnose --> propose
    propose -- "guard fails" --> escalate
    propose --> approval{{"approval<br/>interrupt()"}}
    approval -- approved --> approved((approved))
    approval -- rejected --> escalate((escalate))
```

| Node | What it does |
|---|---|
| `triage` | Checks the namespace allowlist (before any model call), then asks the model for a short investigation plan |
| `gather` / `tools` | The model calls six read-only tools: `list_pods`, `describe_pod`, `get_pod_events`, `get_pod_logs`, `promql_query`, `search_runbooks`. Errors come back as text, outputs are redacted and clipped, and the run stops gathering at 8 tool calls |
| `diagnose` | Structured output: category, root cause, confidence, and evidence as `{source, quote}` pairs. A **grounding score** checks how many quotes really appear in the tool output |
| `propose` | Structured output: an action kind and up to 3 `kubectl` commands, which a guard sanitizes (kind `none` when no safe fix exists) |
| `approval` | `interrupt()` pauses the graph and stores the state. A human approves or rejects over HTTP; LangGraph resumes with `Command(resume=...)` |

## Safety design

Every check that decides whether a human sees a fix is plain code in `agent/guards.py`, unit-tested without a model:

| Escalates to a human (no approval request) when | Why |
|---|---|
| The alert's namespace is not in `ALLOWED_NAMESPACES` | Checked before any model call: costs nothing, and the Role would refuse anyway |
| The model's category is `unknown`, or no diagnosis was produced | Nothing to act on |
| Confidence < 0.6 | The model itself is unsure |
| Grounding < 0.5 (under half of the quotes are found in tool output) | Catches invented evidence |
| No runnable command is left | Commands must start with `kubectl`, name the alert's namespace, and contain no `delete`, `drain`, `exec`, `port-forward`, `secrets`, `--all-namespaces`, pipes, `;`, `&&` or `$(...)`. The escalation reason says which case applied: the model chose kind `none` itself (`no safe fix to propose`), every proposed command was blocked (`…: all proposed commands blocked by the sanitizer`), or the model named a fix but gave no command (`…: no runnable command proposed`) |
| The human rejects the fix | The rejection and its comment are kept in the run |

Defence in depth: even if a guard had a bug, the agent's ServiceAccount cannot write anything (see
[RBAC proof](#rbac-proof)), and the proposed commands are text for a human, never executed.

## Results

Method (details in [`docs/phase-7-notes.md`](docs/phase-7-notes.md)):

- **12 scenarios** in `scenarios/`: 4 failure types x 3 variants, each with a different root cause (OOM: limit
  too low, memory leak, sidecar OOM; crash loop: missing env var, missing file, unparsable int; config: missing
  ConfigMap key, missing ConfigMap, missing Secret; readiness: wrong probe path, wrong probe port, probe timeout). The answer key `scenarios/expected.yaml` was frozen before the first run.
- **Real alerts.** The runner breaks a scenario, waits for its real Prometheus alert in Alertmanager, and runs the
  agent 3 times on that alert (an Alertmanager silence kept the in-cluster agent from also running). The runs are
  auto-rejected, so nothing is applied.
- **Baseline.** The agent's own diagnose step, with the same model, prompt, schema and alert but no evidence. The gap
  is the tools. A side check with a "best guess" prompt forces an answer.
- **Judge.** gpt-4.1 at temperature 0, blind (it doesn't see which config produced a diagnosis), in shuffled order,
  with a rubric frozen before the first run (`eval/rubric.md`). Correct means a human could apply the right fix from
  the diagnosis alone, and it states a specific fact not in the alert.
- **Judge check.** The judge's labels were compared with a second-model review (Claude) on 10 borderline runs and on
  all 36 agent runs. **There is no human check of the judge.**

| | Agent | Baseline (no tools) | Best guess (side check) |
|---|---|---|---|
| Runs | 36 | 36 | 12 |
| **Correct (judge, pre-registered)** | **34** (2 partly) | **0** (36 wrong) | **0** (12 partly) |
| Correct (second-model review) | 31 (5 partly) | not reviewed | not reviewed |
| Category right | 33 | 0 | 9 |
| Answered `unknown` | 0 | 36 | 0 |
| Outcome as expected (approval / escalated) | 36/36 | n/a | n/a |
| Median time to diagnosis | 16.0 s | 1.7 s | 2.8 s |
| Mean tool calls | 3.9 (cap 8) | 0 | 0 |
| Model cost, all runs | $0.181 | $0.016 | $0.005 |

| | Dev set (`-01`, prompts tuned on these) | New variants (`-02`, `-03`) |
|---|---|---|
| Judge | 12/12 | 22/24 |
| Second-model review | 11/12 | 20/24 |

| Judge vs second-model review | Exact (3 labels) | Binary (correct vs not) |
|---|---|---|
| 10 borderline runs (chosen on purpose) | 6/10 | 7/10 |
| All 36 agent runs | 31/36 | 31/36 |

Per scenario and per run: [`eval/results/phase7/results.md`](eval/results/phase7/results.md); one row per run:
[`eval/results/phase7/results.csv`](eval/results/phase7/results.csv). Every table is generated by
`eval/report.py` from the raw run files. The full eval cost about $0.49, judge included.

## Failure analysis

**No agent run was wrong.** Every miss found the right evidence but stated a cause that leads to a weaker fix:

| Scenario | What the agent said | What it missed | Judge | Review |
|---|---|---|---|---|
| readiness-02 (probe on 8080, nginx listens on 80) | "nothing listens on 8080" | That the probe port is wrong (the fix is the probe, not the app). Two causes: `describe_pod` did not show container ports at all, and the agent did not infer nginx's default port 80 from the image, which an experienced engineer would. The tool gap was fixed after the eval (`describe_pod` now lists declared ports; this Deployment declares none). The prompt and the scenario were deliberately not changed, and the eval was not re-run | 2/3 | 0/3 |
| oom-02 (memory leak) r3 | the container "needs more memory than its 128Mi limit" | A leak: raising the limit only delays the next kill | correct | partly |
| readiness-01 r1 | "/healthz not served **or** not listening on port 80" | A hedge whose alternative changes the fix | correct | partly |
| crashloop-02 r3 | the app reads a config file that does not exist | Judged partly_correct, while r1 and r2 with almost the same text were judged correct | partly | correct |

Other findings:

- **Escalation works where it should.** config-03 (a missing Secret) has no safe `kubectl` fix, and it escalated 3/3
  with the right diagnosis. In all 3 runs the model itself proposed `kind: none` with no commands, so the guard's
  "no safe fix" rule escalated it. A guard gap found while building the eval was fixed first (if every proposed
  command was dropped as unsafe, the old guard still asked for approval of an empty command list), but no eval run
  ever had a command dropped, so that fix was not exercised: it is covered by unit tests only. After the eval the
  guard was extended to a fix kind with no command at all; 0 of the 33 runs that reached approval had zero commands,
  so no Phase 7 outcome would change. The eval ran in-process at commit `585033d`.
- **Category quirk.** 3/36 crashloop runs (a missing env var or file) were filed as `config`. The root cause was right
  each time, so only the category accuracy suffers (33/36).
- **The judge is lenient and inconsistent.** In 4 of the 5 disagreements with the second-model review, the judge was
  the more lenient one: it checks that key facts are mentioned, not that the diagnosis points to the right fix. At
  temperature 0 it also graded near-identical text differently (crashloop-02 r1/r2 vs r3, readiness-02 r2). So the
  pre-registered 34/36 is an upper bound.
- **Threats to validity.** 12 scenarios x 3 runs, one day, one model version, single-cause synthetic failures. 4 of the
  12 scenarios are the dev set the prompts were tuned on (reported separately above). The second-model reviewer, the
  rubric and much of the code were written with the same model family, so they may share assumptions.

## RBAC proof

The agent's ServiceAccount `triage-agent` (namespace `triage`) is bound to one namespaced Role in `scenarios`. The
rules are exactly the API calls the tools make, nothing more ([`deploy/agent-rbac.yaml`](deploy/agent-rbac.yaml)):

| Rule | Used by |
|---|---|
| `pods` get, list | `list_pods`, `describe_pod` |
| `pods/log` get | `get_pod_logs` |
| `events` list | `get_pod_events` |
| `deployments.apps` get | `list_pods` |

There are no Secrets or ConfigMaps (`describe_pod` shows which ConfigMap or Secret an env var refers to, from the pod
spec, never the values), no `watch`, no `exec` or `port-forward`, no write verbs, and nothing outside `scenarios`. The
Role sits in `scenarios` while the pod runs in `triage`, so the agent cannot read its own Secret or Postgres. The
API server enforces the same namespace limit as the agent's own `ALLOWED_NAMESPACES` check.

[`scripts/rbac_proof.sh`](scripts/rbac_proof.sh) proves it, read-only, in two ways, and exits 0 only if every check
passes:

1. **38 `kubectl auth can-i --as system:serviceaccount:triage:triage-agent` checks:** the 5 permissions the tools
   need must be `yes`; writes, `exec`, `port-forward`, eviction, Secrets, ConfigMaps, `watch`, other namespaces,
   role creation, `bind`, `escalate`, impersonation, token creation and cluster scope must all be `no`.
2. **7 real API calls with the pod's own token, from inside the pod** (`dryRun=All`, names that do not exist): list
   pods in `scenarios` is allowed; delete, patch, Secrets and other namespaces get `403`.

Excerpt from [`docs/rbac-proof.txt`](docs/rbac-proof.txt) (k3s v1.37.2, 2026-12-07; re-run on 2026-12-08, all
checks passed again):

```
-- writes in scenarios: expect no
PASS  want no  got no   scenarios  delete pods
PASS  want no  got no   scenarios  patch  deployments.apps
PASS  want no  got no   scenarios  create pods --subresource=exec
-- reads the tools do not need: expect no
PASS  want no  got no   scenarios  get    secrets
-- other namespaces (allowlist enforced by the API server too): expect no
PASS  want no  got no   triage     get    secrets/triage-agent
-- privilege escalation and cluster scope: expect no
PASS  want no  got no   scenarios  escalate roles.rbac.authorization.k8s.io
PASS  want no  got no   <all>      *      *

== Part 2: the pod's own token, from inside the pod (dry_run=All, names that do not exist)
PASS  want allowed got allowed  list pods        scenarios
PASS  want 403     got 403      delete pod       scenarios
PASS  want 403     got 403      list secrets     triage

RESULT: all checks passed
```

The pod itself is hardened as well ([`deploy/agent.yaml`](deploy/agent.yaml)): non-root user 10001, read-only root
filesystem (only a 64Mi `/tmp` is writable), all capabilities dropped, no privilege escalation, seccomp
`RuntimeDefault`, and a 384Mi memory limit.

## Example traces

Two real runs from the eval, copied from [`eval/results/phase7/runs.jsonl`](eval/results/phase7/runs.jsonl). Each
run is also a Langfuse session (the `thread_id`), with every model call, tool call, token count and cost.

### 1. Sidecar OOM, reaches approval (`agent:oom-03:r1`)

The `api-gateway` Deployment has a healthy main container and a `log-shipper` sidecar that allocates 100M under a
32Mi limit.

**Alert:** `PodOOMKilled`, pod `api-gateway-67c88d79bb-qjzs9`, container `log-shipper`.

**Diagnosis** (5 tool calls, 17.5 s, confidence 0.95, grounding 0.8):

> The log-shipper container requests 100M memory via the stress command but has a memory limit of only 32Mi,
> causing it to be OOMKilled.

| Evidence source | Quote |
|---|---|
| `describe_pod` | `"name": "log-shipper", "command": ["stress"], "args": ["--vm", "1", "--vm-bytes", "100M"]` |
| `describe_pod` | `"limits": {"memory": "32Mi"}` |
| `describe_pod` | `"state": {"terminated": "OOMKilled", "exit_code": 137}` |
| `get_pod_events` | `Warning BackOff x4: Back-off restarting failed container log-shipper` |
| `get_pod_logs` | `stress: info: [1] dispatching hogs: 0 cpu, 0 io, 1 vm, 0 hdd` |

Grounding 0.8 means 4 of the 5 quotes were found word for word in the tool output; one was not. That is above the
0.5 threshold, so the run goes on.

**Proposed fix** (after the guard), shown to the human at the approval pause:

```
kubectl set resources deployment api-gateway -n scenarios --containers=log-shipper --limits=memory=128Mi
```

**Outcome:** reached approval as expected (the eval runner then rejects every run automatically, so nothing is
applied). Judge: correct; second-model review: correct. 9 model calls, 14,020 input + 848 output tokens, $0.007.

### 2. Missing Secret, escalates (`agent:config-03:r1`)

The `ledger` Deployment reads `DB_PASSWORD` from a Secret `ledger-db` that does not exist.

**Alert:** `ContainerConfigError`, pod `ledger-66f458c5cc-jgl4z`, container `ledger`.

**Diagnosis** (2 tool calls, 9.3 s, confidence 0.95, grounding 1.0):

> The container 'ledger' cannot start because the secret 'ledger-db' required for the environment variable
> 'DB_PASSWORD' is missing.

| Evidence source | Quote |
|---|---|
| `describe_pod` | `"state": {"waiting": "CreateContainerConfigError", "message": "secret \"ledger-db\" not found"}` |
| `describe_pod` | `"env": [{"name": "DB_PASSWORD", "from_secret": "ledger-db/password"}]` |

The agent found this without being able to read Secrets: `describe_pod` shows which Secret an env var refers to,
from the pod spec, never the value.

**Proposed fix:** `kind: none`, no commands:

> The secret 'ledger-db' required for the environment variable 'DB_PASSWORD' is missing, so the container cannot
> start. This requires creating or restoring the secret, which is outside the scope of a safe fix here.

**Outcome:** escalated before approval, reason `no safe fix to propose`, as expected. The right result: the fix needs a
secret value that only a human can provide. Judge: correct; second-model review: correct. 6 model calls, $0.003.

## Setup

Tested on a Windows laptop with WSL2 (8 GB, systemd on), k3s v1.37.2, Helm, kube-prometheus-stack chart 93.11.0,
Python 3.12 via [uv](https://docs.astral.sh/uv/). Every step below that changes the cluster is marked **(cluster)**.

**Without a cluster:** the tests use fakes and stubs only (no model, no cluster, no Postgres):

```bash
uv sync
uv run pytest -q          # 70 passed
```

### 1. Cluster and monitoring (cluster)

```bash
curl -sfL https://get.k3s.io | INSTALL_K3S_EXEC="--disable traefik --disable servicelb --write-kubeconfig-mode 644" sh -
mkdir -p ~/.kube && cp /etc/rancher/k3s/k3s.yaml ~/.kube/config
kubectl create namespace monitoring && kubectl create namespace triage && kubectl create namespace scenarios

helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm install kps prometheus-community/kube-prometheus-stack --version 93.11.0 -n monitoring -f deploy/kps-values.yaml
kubectl apply -f deploy/alert-rules.yaml      # 4 rules: PodCrashLooping, PodOOMKilled, ContainerConfigError, DeploymentReplicasUnavailable
```

`deploy/kps-values.yaml` turns off the chart's default rules, Grafana and the scrapers k3s doesn't need, and sends
every alert to the agent's webhook `http://triage-agent.triage.svc:8080/alerts`.

### 2. Postgres and runbooks (cluster)

```bash
kubectl apply -f deploy/postgres.yaml         # local lab password; change it for anything shared
cp .env.example .env                          # then fill in the keys (see .env.example)
kubectl -n triage port-forward svc/postgres 5432 &      # separate terminal in practice
uv run python scripts/load_runbooks.py        # runbooks/ -> Postgres full-text search
```

### 3. The agent in the cluster (cluster)

```bash
sudo systemctl start docker                   # Docker is only needed to build; the user is not in the docker group
sudo docker build -t triage-agent:0.1.2 .   # the tag must match deploy/agent.yaml
sudo docker save --platform linux/amd64 triage-agent:0.1.2 | sudo k3s ctr images import -
sudo systemctl stop docker.socket docker
kubectl apply -f deploy/agent-rbac.yaml
# Secret triage-agent: OPENAI_API_KEY, LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, APPROVAL_TOKEN, DATABASE_URL
kubectl apply -f deploy/agent.yaml
bash scripts/rbac_proof.sh                    # read-only; exit 0 = every check passed
```

The Secret is built from `.env` on the command line, so the values are never printed, written to disk or committed,
and the database host is rewritten to `postgres.triage.svc`. The exact command is in
[`docs/phase-5-notes.md`](docs/phase-5-notes.md) ("Checks to reuse"). There is no registry: the image is imported
into k3s and the Deployment uses `imagePullPolicy: Never`.

### 4. Break something and approve the fix (cluster, paid: about 2 model runs, ~$0.01)

```bash
kubectl apply -f scenarios/crashloop-01.yaml  # PodCrashLooping fires after ~2 min
kubectl -n triage logs deploy/triage-agent -f # watch the run start and pause at approval

kubectl -n triage port-forward svc/triage-agent 18080:8080 &
set -a; . ./.env; set +a                      # puts APPROVAL_TOKEN in this shell without printing it
curl -s localhost:18080/runs/<thread_id>      # diagnosis, grounding, proposed commands
curl -s -X POST localhost:18080/runs/<thread_id>/approve \
  -H "X-Approval-Token: $APPROVAL_TOKEN" -H 'Content-Type: application/json' \
  -d '{"by": "you", "comment": "looks right"}'   # or /reject: the run escalates

kubectl delete -f scenarios/crashloop-01.yaml  # clean up; the agent never applies the fix itself
```

Breaking a scenario usually starts 2 runs: the scenario's own alert and `DeploymentReplicasUnavailable`. The answer
key for every scenario is in [`scenarios/expected.yaml`](scenarios/expected.yaml).

### 5. Run the agent on the laptop instead (paid: 1 model run)

With port-forwards to Prometheus (9090) and Postgres (5432), and the recording's scenario running and visibly broken:

```bash
uv run python scripts/run_agent.py recordings/crashloop-01.json --decision reject
```

### 6. Reproduce the eval (cluster, paid: about $0.50)

Silence the `scenarios` namespace in Alertmanager first, so the in-cluster agent does not also start paid runs (the
runner refuses to start without the silence). The commands, and what each stage writes, are in
[`docs/phase-7-notes.md`](docs/phase-7-notes.md) ("Checks to reuse"):

```bash
uv run python -m eval.run_eval agent --out eval/results/<name>       # breaks each scenario once, 3 runs each
uv run python -m eval.run_eval baseline --out eval/results/<name>
uv run python -m eval.run_eval judge --out eval/results/<name>
uv run python -m eval.report --out eval/results/<name>               # free: tables + CSV
```

Day-to-day operations (approving runs, the free end-to-end test, image rollouts and rollback, Secret and RBAC
changes, the eval and judge check, troubleshooting) are in [`docs/RUNBOOK.md`](docs/RUNBOOK.md).

## How it was built

Seven phases, each ending with a "done when" check, notes and a commit. Every phase's decisions, problems and live
numbers are in `docs/`.

| Phase | What was built | Key decisions | Details |
|---|---|---|---|
| 1. Lab | k3s on WSL2, trimmed kube-prometheus-stack, 4 alert rules, 4 broken scenarios, answer key, 7 runbooks, real alert recordings | Chart default rules off (they fire constantly on k3s); answer key written before any agent existed | `docs/build-notes.md` |
| 2. Tools | 6 read-only tools, `redact()` + `clip()` on every output, Postgres runbook search | Errors returned as text; the docstring is the model's manual; tested by hand on every scenario before any model call | `docs/build-notes.md` |
| 3 + 6. Agent and tracing | LangGraph graph, structured diagnosis and fix, guards, human approval with `interrupt()`, Langfuse | Every path tested with a fake model first; evidence as `{source, quote}` with a grounding score; guards in plain code | `docs/build-notes.md` |
| 4. Persistence and API | Postgres checkpoints, webhook, approve/reject with a token, flap dedupe | A paused run survives a restart; one thread per `fingerprint-startsAt`; `keep_firing_for: 5m` after tracing a real flap | `docs/phase-4-notes.md` |
| 5. In the cluster | Non-root image, namespaced read-only Role, Secret from `.env`, hardened Deployment, webhook to the Service | No executor: a human applies fixes; least privilege = exactly the tools' API calls; RBAC proof 45/45 | `docs/phase-5-notes.md` |
| 7. Evaluation | 12 scenarios x 3 runs on real alerts, no-tools baseline, blind judge, judge check | Pre-registered answer key and rubric; baseline = the same diagnose step with no evidence; outcome scored in code | `docs/phase-7-notes.md` |
| After 7 | README, runbook, images 0.1.1 and 0.1.2, eval pinned to `585033d`, live-config check of the notes | Guard: escalate when no runnable command is left (two reasons); declared ports in `describe_pod`; no re-run, Phase 7 numbers kept | `docs/build-notes.md`, `docs/build-notes-corrections.md` |

How the plan changed: the original plan had an executor that applied approved fixes, restart/scale actions, a
ClusterRole and replayed alerts for the eval. The build dropped the executor (the agent stays provably read-only),
proposes cause-specific `kubectl` commands for a human, uses a namespaced Role with only the verbs the tools need,
and evaluates on real alerts. `CLAUDE.md` lists every difference from `docs/build-plan.md`.

## Known limits

- **No timeout on approval.** A run waiting for approval blocks new runs for its fingerprint until someone answers.
- **One replica, one worker.** The running set and the start lock are process-local, so a second pod would mean
  duplicate runs. The Deployment uses `Recreate`: ~10-20 s of downtime per rollout (Alertmanager retries).
- **A run killed mid-gather is not resumed.** It shows as `stopped`; runs paused at approval do resume.
- **Cluster hardening is basic.** Secrets are not encrypted at rest (the k3s default), there is no NetworkPolicy, and
  image builds are manual (no registry, no CI).
- **Model quirk.** When a proposed command needs a placeholder, the model writes `&lt;value&gt;` instead of `<value>`.

## Future work

- **Show Service ports and `targetPort` in a tool**, so a port mismatch is visible even when the container declares
  no ports. This needs a new Role rule (`services` get/list in `scenarios`) and a re-run of the RBAC proof.
- **Measure the `describe_pod` ports change** on a new scenario that declares its port, reported separately from the
  Phase 7 numbers.
- **A human check of the judge**, starting with the 5 runs where the judge and the second-model review disagree.

## Repository layout

| Path | What it holds |
|---|---|
| `agent/` | Graph (`graph.py`), prompts, guards, read-only tools, Kubernetes client, schemas, Postgres store, run service, tracing |
| `api/main.py` | FastAPI: `POST /alerts` (webhook), `GET /runs/{id}`, `POST /runs/{id}/approve` and `/reject`, `GET /healthz` |
| `deploy/` | kube-prometheus-stack values, alert rules, Postgres, the agent's Deployment/Service and RBAC |
| `scenarios/` | 12 broken workloads and the answer key `expected.yaml` |
| `runbooks/` | Runbooks the agent can search (Postgres full-text search) |
| `eval/` | Rubric, judge, runner, baselines, judge check, report; results in `eval/results/phase7/` |
| `scripts/` | Run the agent on a recorded alert, RBAC proof, Prometheus range queries, runbook loader |
| `recordings/` | Real Alertmanager payloads used during development |
| `tests/` | 70 tests, all with fakes or stubs (no model, no cluster) |
| `docs/` | `RUNBOOK.md` (operations), build notes and per-phase notes (decisions, problems, live results), RBAC proof, build-notes corrections |
