# K8s Triage Agent

LangGraph agent that takes a firing Alertmanager alert, gathers evidence with read-only tools,
writes a root-cause diagnosis, proposes a fix, and waits for human approval. LLMOps CV project.
The agent is read-only: a human applies approved fixes. There is no executor service.

## How we work (most important section)

- **You edit files. You never run commands.** Bash is denied in `.claude/settings.json`.
  The user runs every command, usually inside this session with the `!` prefix
  (e.g. `! uv run pytest -q`), so the output lands in your context. React to that output.
- Long-running processes (uvicorn, port-forwards) run in separate WSL terminals.
  uvicorn output is appended (`tee -a`) to `logs/api.log` (git-ignored); read that file when debugging the API.
  Watches (`kubectl get -w`) go in a separate terminal, never behind `!`.
- **One step at a time.** For each step give, in this order:
  1. What the step does and why it is needed (2-4 sentences)
  2. The file edits (make them; then list each changed file path and summarise the change)
  3. The exact commands to run, in copy-paste blocks, prefixed with `!` where they should run in this session
  4. What correct output looks like (exact lines or patterns, and what common wrong output means)
  5. A short "done when" checklist
  Then stop and wait for the user's output. Do not start the next step until the user confirms.
- Before editing a file, read it. Change only what the step needs. Never rewrite prompts in
  `agent/prompts.py` or thresholds in `agent/guards.py` unless the user asks.
- Explain non-obvious choices briefly; the user must be able to defend every design decision in an interview.
- Commands that change the cluster (`kubectl apply/delete/patch`, `helm upgrade`) are always the user's call:
  say clearly when a command changes the cluster.
- Never read, print or edit `.env`. Use `.env.example` for variable names. `.env` must stay out of git.
- Model spend matters ($5 prepaid OpenAI credit, about $4.86 left after Phase 4 (estimate), ~$0.004-0.006 per agent run).
  With the webhook pointing at the API, Alertmanager's real alerts also start runs (and cost money).
  Prefer fake-graph or stub tests; say before any step that makes real model calls and how many.

## Environment

- Windows laptop, WSL2 with 8 GB, k3s (Traefik and ServiceLB disabled), Helm. WSL user: jarvis, repo: ~/k8s-triage-agent
- Python 3.12 via uv (`uv add`, `uv run`). Tests: `uv run pytest -q` (46 passing at the end of Phase 4)
- kube-prometheus-stack release `kps` in namespace `monitoring`; Postgres (postgres:16-alpine) in `triage`; broken test apps in `scenarios`
- Model: OpenAI gpt-4.1-mini via langchain-openai and `init_chat_model` (`LLM_MODEL=openai:gpt-4.1-mini`)
- Tracing: Langfuse Cloud (SDK v5, `LANGFUSE_BASE_URL`), one session per incident (`thread_id`)
- Dev setup each session:
  - Port-forwards: Prometheus 9090 (`svc/kps-kube-prometheus-stack-prometheus` in monitoring), Postgres 5432 (`svc/postgres` in triage)
  - API: `uv run uvicorn api.main:app --reload --host 0.0.0.0 --port 8080 2>&1 | tee -a logs/api.log`
    (needs the Postgres port-forward and `APPROVAL_TOKEN` in `.env`, or it refuses to start; Prometheus is needed
    only once runs start). `--reload` restarts on every `.py` save, which kills runs that are mid-gather
  - Check the checkpointer: `uv run python -m agent.store` (tables, migrations, threads stored)
  - The WSL IP changes after `wsl --shutdown`; then update the webhook URL in `deploy/kps-values.yaml` and `helm upgrade`
  - Before replaying a recording, its scenario must be running and visibly broken; one scenario at a time
  - Wait after `kubectl apply`: crashloop ~2 min, oom ~3 min, config ~1 min, readiness ~2.5 min
  - DeploymentReplicasUnavailable fires alongside every scenario after 2 min

## Code map (read the real files before relying on this)

- `api/main.py`: FastAPI, one worker only. `POST /alerts` (starts a run per new firing alert; ignores resolved;
  returns `skipped` as `[{thread_id, reason}]` and logs each skip; saves payloads to `recordings/` only with `RECORD_ALERTS=1`),
  `GET /runs/{thread_id}`, `POST /runs/{thread_id}/approve|reject` (header `X-Approval-Token`, body
  `{"by", "comment"}`; 401 bad token, checked first; 404 unknown; 409 busy or not waiting; 422 no `by`), `GET /healthz`.
  Blocking endpoints are plain `def`. Lifespan opens the pool and builds the graph; flushes Langfuse and closes the pool
- `agent/store.py`: `open_pool()` (autocommit, dict_row, prepare_threshold=0; max 5) and `make_checkpointer(pool)`
  (`PostgresSaver` + `setup()`, safe on every startup), `threads_for_fingerprint(pool, fp)` (`thread_id LIKE 'fp-%'`
  on LangGraph's `checkpoints` table; re-check if langgraph-checkpoint-postgres changes its schema)
- `agent/runs.py`: `RunService(graph, find_threads=...)`: `start(alert) -> (thread_id, started, skip_reason)` in a daemon
  thread. Skip reasons: `already running`, `already stored` (repeat), `open run <thread_id>` (same fingerprint still
  running or awaiting_approval: a flap). The whole start decision runs under one lock. `status(thread_id)`,
  `resume(thread_id, decision)` inline. Statuses: running | awaiting_approval | approved | escalated | failed (error in
  this process, traceback logged) | stopped (left over, no known error) | not found (`RunNotFound`). `RunConflict` = busy
  or not waiting. Running set, errors and `UsageCounter`s are process-local (usage is null after a restart)
- `agent/config.py`, `agent/llm.py`: settings from `.env` (`MAX_TOOL_CALLS`, `MIN_CONFIDENCE`, `MIN_GROUNDING`, `ALLOWED_NAMESPACES`, DB URL, prices)
- `agent/safety.py` (redact, clip), `agent/k8s.py`, `agent/tools.py` (six read-only tools: list_pods, describe_pod,
  get_pod_events, get_pod_logs, promql_query, search_runbooks; namespace allowlist; errors returned as text)
- `agent/schemas.py`: `Evidence{source, quote}`, `Diagnosis`, `ProposedAction`
- `agent/prompts.py`, `agent/guards.py` (tool cap, grounding score, command sanitizer, escalation rules)
- `agent/tracing.py`: `run_config`, `trace_attributes`, `flush`, `UsageCounter` (local tokens and cost)
- `agent/graph.py`: `State`, `build_graph(checkpointer=None)` (defaults to InMemorySaver), `thread_id_for(alert)` =
  fingerprint-startsAt, `initial_state`, `alert_summary`
  - Flow: triage -> gather <-> tools (cap 8) -> diagnose -> propose -> approval (`interrupt()`) -> approved | escalate
  - Interrupt payload: question, alert, diagnosis, grounding, action
  - Resume: `Command(resume={"approved": bool, "by": str, "comment": str})`
  - Escalates on: namespace not allowed, unknown cause, kind none, confidence < 0.6, grounding < 0.5, rejection
  - State holds plain dicts (`model_dump()`), so a Postgres checkpointer can store it
- `scripts/run_agent.py recordings/<x>.json [--decision ask|approve|reject] [--save] [--no-trace]`; `scripts/summarize_runs.py`;
  `scripts/prom_range.py '<PromQL>' [--start --end --step --as-time]` (read-only; series as time ranges, UTC)
- `recordings/`: oom-01, oom-01-crashloop, oom-01-deployment, crashloop-01, config-01, readiness-01, resolved-example
- `scenarios/`: oom-01, crashloop-01, config-01, readiness-01 manifests and `expected.yaml` (answer key)
- `runbooks/`, `scripts/load_runbooks.py` (Postgres full-text search), `deploy/` (kps values, alert rules, postgres.yaml)
- `tests/`: `test_safety.py`, `test_guards.py`, `test_runs.py` (RunService on a tiny real graph with InMemorySaver),
  `test_api.py` (TestClient with a stub run service; no lifespan, no Postgres, no model)

## Done

Phase 1 (lab), Phase 2 (tools), Phase 3 + 6 (agent + Langfuse tracing). Dev-set result (prompts tuned on it, so
optimistic): 6/6 firing recordings correct; mean 3.0 tool calls (max 4); median 16.6 s to diagnosis; ~$0.004 per run.

Phase 4 (persistence and API, 2026-12-07): runs checkpointed in Postgres (`PostgresSaver`); the webhook starts runs;
approve/reject over HTTP with a token; restart test passed (paused run resumed by a new process); flapping alerts
deduplicated by fingerprint (verified live). Tests 15 -> 46.
Details, decisions and live numbers: `docs/phase-4-notes.md`.

## Open items from Phase 4 (decide with the user)

- Flapping alerts: FIXED twice. The API skips an alert while a run for the same fingerprint is running or
  awaiting_approval, and all four rules have `keep_firing_for: 5m` (applied 2026-12-07). Cause: each restart
  cleared CrashLoopBackOff for 45-75 s and restarted the `for: 1m` timer. `scripts/prom_range.py` (read-only)
  prints Prometheus range queries as time ranges
- Docs drift, decide with the user: build-notes Phase 1 describes `max_over_time[3m]`, `max by (namespace,
  deployment)`, `annotations.summary` and `deployment` in `group_by`, but none is in `deploy/` or the cluster
- Known limits: a run killed mid-gather is not resumed (shows `stopped`); one uvicorn worker; usage lost on restart;
  an awaiting_approval run blocks its fingerprint with no timeout
- Model quirks seen live, prompts unchanged: category `config` instead of `crashloop` for a missing env var (once);
  commands contain `&lt;value&gt;` instead of `<value>` (every run)

## After each phase

Write `docs/phase-N-notes.md` for the user to copy into the build notes doc: files added or changed (path + role),
design decisions with the reason, problems hit (problem, cause, fix), test results with before/after numbers.
Also list the lines to change in the project status file. Keep it short and factual.

## Later phases (do not start without the user)

- Phase 5 (reduced, NEXT; plan agreed in outline, start at step 0 when the user says so). Done when a real alert
  reaches the in-cluster agent and `kubectl auth can-i` proves it cannot change anything. Steps:
  0. DONE 2026-12-07: both Phase 4 runs were already rejected (escalated); APPROVAL_TOKEN rotated in `.env`
     (64 hex, old token gets 401); Docker Engine 29.10.1 in WSL, used via `sudo docker` (jarvis is not in the
     `docker` group on purpose: that group is root-equivalent)
  1. `Dockerfile` (uv, deps layer first, non-root) + `.dockerignore` (.env, .venv, logs/, .git)
  2. DONE 2026-12-07: image `triage-agent:0.1.0` (545MB disk, 95.9MB compressed) imported into k3s with
     `sudo docker save --platform linux/amd64 ... | sudo k3s ctr images import -` (--platform skips Docker 29's
     attestation manifest); Docker stopped (`systemctl stop docker.socket docker`). A plain `docker run` of the
     full app fails at import: `agent/k8s.py` needs in-cluster config or kubeconfig, so the pod must keep
     `automountServiceAccountToken` on. Rebuild: start Docker, new tag (0.1.1), repeat build + import
  3. DONE 2026-12-07 (applied): `deploy/agent-rbac.yaml`: ServiceAccount `triage-agent` in `triage`; namespaced
     Role + RoleBinding `triage-agent-read` in `scenarios` (user chose Role over ClusterRole). Rules match the
     tools' API calls only: pods get/list, pods/log get, events list, deployments get. No watch, services,
     configmaps, replicasets (unused). Extra lines in `auth can-i --list` (self*reviews create,
     clustertrustbundles read, /healthz etc.) are Kubernetes defaults for every authenticated user
  4. DONE 2026-12-07 (applied): Secret `triage-agent` in `triage`, built from `.env` in a subshell with
     `--from-env-file=<(printf ...)` (values never printed, never on disk, not in `ps`). Keys: OPENAI_API_KEY,
     LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, APPROVAL_TOKEN (64), DATABASE_URL (host rewritten to
     postgres.triage.svc). Check with `kubectl -n triage describe secret triage-agent` (sizes only).
     Rotating a key = delete + re-create the Secret, then restart the pod. Not encrypted at rest (k3s default)
     Non-secret env goes in the Deployment: PROM_URL=http://kps-kube-prometheus-stack-prometheus.monitoring.svc:9090,
     LLM_MODEL, limits, LANGFUSE_BASE_URL/HOST, ALLOWED_NAMESPACES=scenarios
  5. DONE 2026-12-07 (applied): `deploy/agent.yaml`: Deployment `triage-agent` (1 replica, Recreate,
     imagePullPolicy Never, UID 10001, readOnlyRootFilesystem + /tmp emptyDir, caps dropped, seccomp
     RuntimeDefault, startup/readiness/liveness on /healthz, 256Mi request / 384Mi limit, no CPU limit) + ClusterIP
     Service `triage-agent:8080`. Langfuse is the US region (`.env` LANGFUSE_BASE_URL; its LANGFUSE_HOST was a stale
     EU value). 128Mi at rest. Pod reads runs the laptop stored (same Postgres). Pod logs:
     `kubectl -n triage logs deploy/triage-agent` (not logs/api.log). Port-forward for checks:
     `kubectl -n triage port-forward svc/triage-agent 18080:8080` in a WSL terminal (not Windows)
  6. DONE 2026-12-07: `scripts/rbac_proof.sh | tee docs/rbac-proof.txt` (read-only, exit 0 = all pass).
     Part 1: 38 `auth can-i --as` checks (5 needed reads yes; writes, exec/portforward/eviction, secrets incl. its
     own, other namespaces, bind/escalate/impersonate/token, `* *` no). Part 2: the pod's own token via
     `kubectl exec -i` + agent.k8s: list pods allowed, delete/patch (dry_run=All, nonexistent names) and
     secrets/other namespaces 403. Result: all passed. Re-run after any RBAC change
  7. DONE 2026-12-07: webhook -> `http://triage-agent.triage.svc:8080/alerts`; `helm upgrade ... --version 93.11.0
     -f deploy/kps-values.yaml` (revision 10; live values compared first, only the URL differed); Alertmanager
     reloaded 15:02:54Z. Laptop uvicorn stopped (the pod's uvicorn is visible in `ps` as /app/.venv/...: leave it).
     Alertmanager's status API masks URLs as <secret>: check the `...-alertmanager-generated` Secret instead.
     Free path test: `amtool alert add` inside the Alertmanager pod with namespace=phase5-test -> POST /alerts 200,
     run started, escalates before any model call. Without --start, Alertmanager sets startsAt = endsAt
  8. DONE 2026-12-07: crashloop-01 -> real PodCrashLooping reached the pod -> run
     `40f6fd853ceb5041-2026-12-07T15:14:14.425Z` (crashloop, conf 0.95, grounding 0.8, 5 tool calls) paused;
     agent pod deleted, new pod still showed awaiting_approval; approved via port-forward 18080. 1 model run
     (~$0.005). DeploymentReplicasUnavailable was skipped: `open run e4d6cfd767765367-2026-12-07T10:43:14.425Z`, a
     third Phase 4 run step 0 missed (DRU's fingerprint has no crashing-pod label, so it repeats every rerun of the
     scenario); rejected. A port-forward to a svc dies with its pod: restart it after a pod restart.
     Stale-run check (read-only, in the pod): `kubectl -n triage exec -i deploy/triage-agent -- python -` with
     agent.store + GET /runs per thread -> 11 threads, 3 approved, 8 escalated, none open
  9. `docs/phase-5-notes.md`, update CLAUDE.md, build-notes, build-plan
  Optional, user decides: restore the Phase 1 rule fixes (see open items)
- Phase 7: 12 scenarios (3 variants x 4 types) with `expected.yaml` written before any run; eval runner (break the
  scenario, post the alert, wait for approval or escalation, auto-reject, score, clean up); LLM judge with 10-20% hand
  check; no-tools baseline from alert text only; reuse `UsageCounter` and `summarize_runs.py`; one CSV of results
- README with architecture diagram, setup, RBAC proof, results table, two example traces, failure analysis


## Reference docs (read when a step needs them, not every session)

- `docs/build-notes.md`: what Phases 1-3 built, every design decision and every bug already fixed.
  Read the relevant section before changing a file it covers, so earlier fixes are not undone.
- `docs/phase-4-notes.md`: Phase 4 files, design decisions, problems, live results and known limits.
- `docs/build-plan.md`: the original plan. THIS FILE (CLAUDE.md) OVERRIDES IT. Out of date in the plan:
  - No executor service, no `apply` node, no executor ServiceAccount, no `applied`/`failed` decisions:
    a human applies approved fixes and the agent stays read-only
  - No `approvals` table unless the user asks; the decision lives in graph state
  - `ProposedAction` is no longer restart/scale: it holds 1-3 sanitized kubectl commands (see agent/schemas.py)
  - Tools node is custom, not `ToolNode`; the model is OpenAI gpt-4.1-mini, not Anthropic
  - Scenarios are flat files in `scenarios/` plus one `expected.yaml`, not one folder per scenario
  - Phase 7 is 12 scenarios (3 variants x 4 types), not 20-40
  - Its 4.2 checkpointer snippet is missing `row_factory=dict_row` (use `agent/store.py`)
  - Its 5.1/5.2 executor ServiceAccount, Role and executor service are dropped; Phase 5 is the agent only
  - During development the webhook URL is the WSL IP, not `triage-agent.triage.svc` (that is Phase 5)