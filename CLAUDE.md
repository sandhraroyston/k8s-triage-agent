# K8s Triage Agent

LangGraph agent that takes a firing Alertmanager alert, gathers evidence with read-only tools,
writes a root-cause diagnosis, proposes a fix, and waits for human approval. LLMOps CV project.
The agent is read-only: a human applies approved fixes. There is no executor service.

## How we work (most important section)

- **You edit files. You never run commands.** Bash is denied in `.claude/settings.json`.
  The user runs every command, usually inside this session with the `!` prefix
  (e.g. `! uv run pytest -q`), so the output lands in your context. React to that output.
- Long-running processes (port-forwards, `kubectl logs -f`, a laptop uvicorn) run in separate WSL terminals
  (not PowerShell: a Windows port-forward is not reachable from WSL). Watches (`kubectl get -w`) never behind `!`.
- Since Phase 5 the API runs in the cluster: debug it with `kubectl -n triage logs deploy/triage-agent`
  (`logs/api.log` only has laptop runs up to Phase 5).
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
- Model spend matters ($5 prepaid OpenAI credit, about $4.30 left after Phase 7 (estimate), ~$0.005 per agent run).
  The webhook points at the in-cluster agent: breaking any scenario starts real runs (usually 2: the scenario's
  alert + DeploymentReplicasUnavailable) and costs money. Alerts outside `scenarios` escalate before any model call.
  Prefer fake-graph or stub tests; say before any step that makes real model calls and how many.

## Environment

- Windows laptop, WSL2 with 8 GB, k3s (Traefik and ServiceLB disabled), Helm. WSL user: jarvis, repo: ~/k8s-triage-agent
- Python 3.12 via uv (`uv add`, `uv run`). Tests: `uv run pytest -q` (70 passing: 66 after Phase 7, +4 for the 0.1.2 changes)
- kube-prometheus-stack release `kps` in namespace `monitoring`; Postgres (postgres:16-alpine) in `triage`; broken test apps in `scenarios`
- Model: OpenAI gpt-4.1-mini via langchain-openai and `init_chat_model` (`LLM_MODEL=openai:gpt-4.1-mini`)
- Tracing: Langfuse Cloud (SDK v5, `LANGFUSE_BASE_URL`), one session per incident (`thread_id`)
- In-cluster agent (Phase 5): Deployment + Service `triage-agent` in `triage`, image `triage-agent:0.1.2`
  (0.1.1 = 0.1.0 + the Phase 7 guard fix; 0.1.2 = 0.1.1 + "no runnable command" escalation with two reasons +
  declared container ports in describe_pod; both rolled out 2026-12-08; 0.1.0 and 0.1.1 kept in k3s for rollback)
  (imported into k3s, `imagePullPolicy: Never`), Secret `triage-agent` (never in git), ServiceAccount `triage-agent`
  (read-only Role in `scenarios`). Alertmanager webhook: `http://triage-agent.triage.svc:8080/alerts`
  - Approve/reject: `kubectl -n triage port-forward svc/triage-agent 18080:8080` (WSL terminal; it dies when the pod
    is replaced, restart it), then curl `localhost:18080` with `X-Approval-Token` from `.env` (same value as the Secret)
  - Read a run without a port-forward: `kubectl get --raw '/api/v1/namespaces/triage/services/triage-agent:8080/proxy/runs/<id>'`
  - Code change -> image: `sudo systemctl start docker`; `sudo docker build -t triage-agent:0.1.N .`;
    `sudo docker save --platform linux/amd64 triage-agent:0.1.N | sudo k3s ctr images import -`; bump the tag in
    `deploy/agent.yaml`; `kubectl apply`; `sudo systemctl stop docker.socket docker`. `sudo` because jarvis is not in
    the root-equivalent `docker` group (on purpose)
  - Secret change: delete + re-create Secret `triage-agent` from `.env` (see `docs/phase-5-notes.md`), then restart the pod
  - RBAC change: re-run `bash scripts/rbac_proof.sh | tee docs/rbac-proof.txt` (must exit 0)
  - Never run a laptop uvicorn that receives alerts at the same time: two processes = two running sets = duplicate runs
- Laptop dev (scripts, replays): port-forwards Prometheus 9090 (`svc/kps-kube-prometheus-stack-prometheus` in
  monitoring), Postgres 5432 (`svc/postgres` in triage). `uv run python -m agent.store` checks the checkpointer.
  Laptop API (only if needed; it gets no alerts now): `uv run uvicorn api.main:app --reload --host 0.0.0.0 --port 8080
  2>&1 | tee -a logs/api.log`; `--reload` kills runs that are mid-gather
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
- `Dockerfile` (two stages, uv deps layer first, `--locked --no-install-project --no-dev`, runtime user 10001, 1 worker),
  `.dockerignore` (allowlist: pyproject.toml, uv.lock, agent/, api/)
- `deploy/agent-rbac.yaml` (ServiceAccount; Role in `scenarios`: pods get/list, pods/log get, events list, deployments
  get), `deploy/agent.yaml` (Deployment: Recreate, non-root, read-only root fs + /tmp emptyDir, probes, 384Mi; Service)
- `scripts/rbac_proof.sh` (read-only; `auth can-i --as` checks + real calls with the pod token; exit 0 = all pass) ->
  `docs/rbac-proof.txt`
- `tests/`: `test_safety.py`, `test_guards.py`, `test_runs.py` (RunService on a tiny real graph with InMemorySaver),
  `test_api.py` (TestClient with a stub run service; no lifespan, no Postgres, no model), plus Phase 7: `test_judge.py`,
  `test_alerts.py`, `test_eval_runner.py`, `test_handcheck.py`, `test_report.py` (fakes only, no model)
- `eval/` (Phase 7): `rubric.md` (frozen), `judge.py` (blind gpt-4.1 judge), `alerts.py` (Alertmanager reader),
  `check_scenarios.sh`, `run_eval.py` (stages agent|baseline|bestguess|judge, resumable), `baseline.py`,
  `handcheck.py` (judge check vs second-model review), `report.py` (tables + CSV); results in `eval/results/phase7/`

## Done

Phase 1 (lab), Phase 2 (tools), Phase 3 + 6 (agent + Langfuse tracing). Dev-set result (prompts tuned on it, so
optimistic): 6/6 firing recordings correct; mean 3.0 tool calls (max 4); median 16.6 s to diagnosis; ~$0.004 per run.

Phase 4 (persistence and API, 2026-12-07): runs checkpointed in Postgres (`PostgresSaver`); the webhook starts runs;
approve/reject over HTTP with a token; restart test passed (paused run resumed by a new process); flapping alerts
deduplicated by fingerprint (verified live). Tests 15 -> 46.
Details, decisions and live numbers: `docs/phase-4-notes.md`.

Phase 5 (reduced: agent in the cluster, read-only, 2026-12-07): image, read-only namespaced Role, Secret from `.env`,
hardened Deployment + Service, webhook to `triage-agent.triage.svc`. A real PodCrashLooping alert reached the pod,
paused at approval, survived a pod delete, approved. RBAC proof 45/45 (`docs/rbac-proof.txt`). Tests 46 (no code change).
Details, decisions and live numbers: `docs/phase-5-notes.md`.

Phase 7 (evaluation, 2026-12-08): 12 scenarios x 3 runs on real (silenced) alerts, in-process. Agent 34/36 correct
by the blind gpt-4.1 judge (pre-registered), 31/36 by a second-model review (Claude), 0 wrong; outcome as expected
36/36 (config-03 escalated 3/3: the model proposed kind none itself; the step 3 guard fix was never triggered); new variants 22/24 (judge) / 20/24 (review). No-tools baseline 0/36 (unknown 36/36);
best guess 0/12 (12 partly). Judge vs second-model review: 6/10 / 7/10 on 10 borderline runs, 31/36 on all 36; judge
lenient on hedges/framing and inconsistent (crashloop-02 r1/r2 vs r3). Tests 46 -> 66. Spend ~$0.53.
Details: `docs/phase-7-notes.md`; tables: `eval/results/phase7/results.md` (from `python -m eval.report`).
LABELLER RULE: all judge-check labels are a "second-model review (Claude)", never "human"; there is no human check.

README (2026-12-08): headline table, architecture + graph diagrams (Mermaid), safety design, results, failure
analysis, RBAC proof (re-run 2026-12-08: passed), two example traces (agent:oom-03:r1 approval, agent:config-03:r1
escalated, from `eval/results/phase7/runs.jsonl`), setup (checked against the live k3s/Helm/WSL/Docker setup),
known limits. Every number comes from `results.md` / `phase-7-notes.md` / `runs.jsonl`.

## Open items (decide with the user)

- Flapping alerts: FIXED twice. The API skips an alert while a run for the same fingerprint is running or
  awaiting_approval, and all four rules have `keep_firing_for: 5m` (applied 2026-12-07). Cause: each restart
  cleared CrashLoopBackOff for 45-75 s and restarted the `for: 1m` timer. `scripts/prom_range.py` (read-only)
  prints Prometheus range queries as time ranges
- Docs drift: FIXED 2026-12-08 (commit 0f0682c). All 8 mismatches (A1-A8: routes/Watchdog, repeat_interval 4h,
  group_by without deployment, chart inhibit_rules, rule table, "planned" rows, annotations.summary, recordings) from
  `docs/build-notes-corrections.md` were appended to the master doc as a "Corrections to Phases 1-3" table, together
  with Phases 4, 5, 7 and the image sections (the master had stopped at the Phase 4 hand-off); then re-exported to
  `docs/build-notes.md`. The corrections file is history now. Repo files
  match the live config. group_by: document only (user decision; /alerts handles each alert separately, so it only
  adds batching delay). `deploy/alert-rules.yaml` is no longer frozen
- Image: DONE 2026-12-08, the pod runs 0.1.1 with the Phase 7 guard fix (built, imported, `kubectl diff` = image
  line only, rolled out; pod Ready, guard line present in /app). The fix was never triggered in the eval (unit tests
  only). Guard edge case FIXED (2026-12-08, live in image 0.1.2): any fix kind with no command left escalates;
  reasons "no safe fix to propose: all proposed commands blocked by the sanitizer" / "...: no runnable command
  proposed"; the model choosing kind none keeps the plain "no safe fix to propose". 0 Phase 7 runs affected
- Agent gap seen in Phase 7: readiness-02 (probe on 8080, nginx on 80) never states the port mismatch (0/3 by the
  second-model review). Two causes: describe_pod showed no container ports, and the agent did not infer nginx's
  default port. Tool gap FIXED (describe_pod lists declared ports, live in image 0.1.2); readiness-02 declares
  none, so it would not change. Prompt and scenario deliberately NOT changed; no re-run (user decision). Future
  work: Service ports/targetPort in a tool, needs a new Role rule (services get/list) + RBAC proof re-run
- Eval code version: Phase 7 ran in-process at commit 585033d (meta.jsonl; no code change before 7b9f421).
  `eval/run_eval.py` now records `git` + `git_dirty` per run and per stage
- Known limits: a run killed mid-gather is not resumed (shows `stopped`); one uvicorn worker / one replica; usage lost
  on restart; an awaiting_approval run blocks its fingerprint with no timeout (seen live in Phase 5: a forgotten Phase 4
  run blocked DeploymentReplicasUnavailable for 4.5 h). Phase 5 adds: Secrets not encrypted at rest (k3s default),
  no NetworkPolicy, manual image rebuilds, ~10-20 s downtime per rollout (Recreate)
- Breaking a scenario now reaches the in-cluster pod (silence expired) and starts paid runs. With `max by`, the DRU
  fingerprint no longer comes from the kube-state-metrics pod. Before a session that breaks scenarios, check for open
  runs (read-only; script in phase-5-notes, "Checks to reuse")
- Model quirks, prompts unchanged: category `config` instead of `crashloop` for a missing env var or file (3/36 in
  Phase 7); commands contain `&lt;value&gt;` instead of `<value>` (when a command has a placeholder; oom-03 r1 had none)

## After each phase

Write `docs/phase-N-notes.md` for the user to copy into the build notes doc: files added or changed (path + role),
design decisions with the reason, problems hit (problem, cause, fix), test results with before/after numbers.
Also list the lines to change in the project status file. Keep it short and factual.

## Later phases (do not start without the user)

- Phase 7 is DONE (see "Done"). Its working log (steps 2-10, decisions) is kept below for reference only;
  `docs/phase-7-notes.md` is the authoritative record
- Phase 7 working log (user decisions, 2026-12-07/08):
  - Runs in-process on the laptop (InMemorySaver), on REAL alerts: an Alertmanager silence for `scenarios` during
    eval; the runner breaks a scenario, waits until its alert (expected.yaml `alert`) is active in Alertmanager,
    takes that alert, runs the graph, auto-rejects
  - Break each scenario ONCE, run the agent 3 times back to back on that alert (separate thread ids), clean up.
    The 36 baseline runs are separate (no cluster needed). CSV records the repeat number. Report total correct /36
    and per-scenario consistency (scenarios correct 3/3, 2/3, 1/3, 0/3)
  - Judge gpt-4.1, temperature 0, structured output, one-sentence reason per score. It sees only the expected.yaml
    entry + the diagnosis, never which config produced it; order shuffled. Rubric (correct / partly correct / wrong
    + key_evidence yes/no per item) written into eval/ and SHOWN TO THE USER before any run
  - Judge check: 10 runs (mixed agent/baseline, include some "wrong") in a label file; as run, the labels came from
    a second-model review (Claude), see LABELLER below
  - Scenarios: 8 new variants (crashloop/oom/config/readiness -02 and -03), each a different root cause;
    `expected.yaml` has `expected_outcome` per entry (approval | escalated before approval); CSV records the actual
    one. Before any run, show the user each alert's labels/annotations (no leak of the cause to the baseline)
  - Baseline: same alert JSON (alert_summary), same model, DIAGNOSE_SYSTEM unchanged with no evidence, same Diagnosis
    schema, same judge; no grounding/escalation. Report category accuracy, root-cause accuracy and "unknown" rate
    separately. Optional side check: a "best guess" baseline prompt in eval/, 12 runs, not the headline.
    `agent/prompts.py` stays untouched
  - config-03 expected_outcome `escalated`, which needs a guard fix (own step, 2 unit tests, before any eval run):
    `sanitize_action` sets kind `none` when every command was dropped. oom-03 key_evidence adds 32Mi; results must
    note the baseline gets `log-shipper` from the alert's container label
  - `scenarios/expected.yaml` is FROZEN once the first eval run starts
  - Step 3 DONE (5a71912): `sanitize_action` sets kind `none` + guard note "every proposed command was dropped as
    unsafe" when commands were proposed and all dropped -> "no safe fix" escalation. Not covered (user may decide):
    a kind with ZERO proposed commands still reaches approval. Pod still runs image 0.1.0 (old guard); eval runs
    in-process, so unaffected; rebuild 0.1.1 later
  - Step 4: `eval/rubric.md` (principle: correct = a human can apply the right fix from the diagnosis alone AND it
    states a specific fact not in the alert; restating the alert = partly_correct for every type; wrong component
    (container, variable, key, file, ConfigMap, Secret, port, path) = wrong; hedge = correct only if the primary
    claim is right and the alternative doesn't change the fix; one worked example per verdict). `eval/judge.py`:
    prompt = rubric "Judge instructions" + "Worked examples" sections word for word; blind input (answer key,
    alert 5 fields, diagnosis root_cause + quote texts); no diagnosis = wrong without a call; key_evidence aligned
    to key order; gpt-4.1 temp 0. `tests/test_judge.py` (5, fake model). Rubric may change only before the first run
  - Step 5: silence `9adce477-b489-4b94-810c-0d6619e3df45` on namespace="scenarios" (EXPIRED after step 8). `eval/alerts.py`: read alerts via
    `kubectl get --raw` (`python -m eval.alerts <scenario> --wait N`); `tests/test_alerts.py` (3). Tests: 56.
    Checked by hand: crashloop-02/03, oom-02/03 (no leak; crashloop-03 alert took ~5 min: fast crashes are rarely
    scraped as CrashLoopBackOff, max_over_time[3m] makes it fire). Rest: `bash eval/check_scenarios.sh 2>&1 | tee
    eval/scenario-checks.txt` (all 12, separate WSL terminal; aborts without the silence)
  - Step 6: `eval/run_eval.py` stages agent | baseline | bestguess | judge (resumable; runs.jsonl, judgments.jsonl,
    alerts/<scenario>.json, meta.jsonl in --out). Agent stage preflight: silence, Prometheus, Postgres, empty
    `scenarios`; alert wait 600 s; alerts older than the apply ignored (keep_firing_for). `eval/baseline.py`
    (DIAGNOSE_* unchanged + evidence_digest([]); BEST_GUESS_SYSTEM). `tests/test_eval_runner.py` (7). Tests: 63
  - Step 5 DONE: `eval/scenario-checks.txt` 12/12 alerts fired, all suppressed, no leak (alert after: oom 81-103 s,
    crashloop 266-276 s, config 82-93 s, readiness 174-184 s). readiness-03 events also show "connection refused"
    at start-up (distractor). `get_pod_events` filters by pod name, so old events of deleted pods are not seen
  - Step 7 DONE (2026-12-07, dry run config-01 in `eval/results/dry-run`, ~$0.036): agent 3/3 correct, baseline
    0/3 (2 unknown), bestguess partly_correct; judge ~$0.0034/call. Found + fixed: the 30 s margin in the stale-alert
    filter picked up an aborted attempt's alert (deleted pod); preflight now fails loudly; stdout line-buffered.
    expected.yaml and rubric.md are FROZEN from here
  - Step 8 DONE (2026-12-08, commit 7b9f421, ~$0.50): judge agent 34/36 correct (2 partly: readiness-02 r2,
    crashloop-02 r3), baseline 36/36 wrong, bestguess 12/12 partly_correct; 36/36 outcomes as expected (config-03
    escalated 3/3). Silence 9adce477 EXPIRED: broken scenarios reach the in-cluster pod again (paid runs)
  - LABELLER (user, 2026-12-08): ALL step 9 labels (H01-H10 and A01-A36) come from a SECOND-MODEL REVIEW
    (Claude), supplied by the user. Results, tables and notes say "second-model review", NEVER "human"; every
    judge-check file carries `labeller: "second-model review (Claude)"`. There is no human check of the judge.
  - Step 9 DONE: `eval/handcheck.py` make|score (10 chosen borderline runs, H01-H10, seed 9),
    `tests/test_handcheck.py` (2); second-model labels in `eval/results/phase7/handcheck-labels.yaml`. Judge vs
    second-model review: exact 6/10, binary 7/10. Judge more lenient than the review on hedges (agent readiness-01 r1) and on "limit too
    low" framing of the leak (agent oom-02 r3, bestguess oom-02); stricter on agent crashloop-02 r3 (asked for
    "nothing mounted"), while r1/r2 with near-identical text were judged correct = judge inconsistency at temp 0.
    Caveat: 2 judge labels were visible in this chat before labelling; unknown whether the reviewer saw them.
  - Step 9b: second-model review labels ALL 36 agent runs (`--set agent`: secondmodel-agent.md, -labels.yaml,
    -key.json; ids A01-A36, seed 36; includes the 6 borderline agent runs again = self-consistency).
  - Step 10 reporting (user decision): pre-registered judge numbers as planned; second-model-review agent accuracy
    over 36; judge vs second-model review agreement (exact + binary) on the 10 borderline and on all 36; the two judge weaknesses
    (lenient on hedges / limit-vs-leak framing; inconsistent: crashloop-02 r1/r2 correct vs r3 partly). Rubric
    and judge outputs stay unchanged. Commit after
  - Step 10 DONE: `eval/report.py` (`tests/test_report.py`, 1) -> `results.md` + `results.csv` (84 rows);
    `docs/phase-7-notes.md`; build-notes Phase 7 section. Tests: 66
  - Step 2 DONE (applied 2026-12-07): PodCrashLooping `max_over_time(...[3m]) >= 1`, DeploymentReplicasUnavailable
    `max by (namespace, deployment)` (no kube-state-metrics pod/container labels any more); keep_firing_for 5m on
    all four; live == file, all `health: ok`. `deploy/alert-rules.yaml` is FROZEN until Phase 7 ends.
    Docs-vs-config differences listed, NOT fixed (user decides later): group_by has no `deployment` (with max by,
    DRU alerts of different deployments now share one Alertmanager group; eval unaffected, it doesn't use the
    webhook); repeat_interval 4h is undocumented (build-notes suggests 5m for dev); build-notes says `routes: []`
    but the chart's Watchdog -> 'null' sub-route is live; build-notes rule table + line 71 correction now outdated;
    `annotations.summary` never existed (0 recordings have it); 31 raw recordings undocumented
- README: DONE (see "Done"). No further phase planned; next work only when the user picks it (open items above,
  user labels of the 5 judge disagreements)


## Reference docs (read when a step needs them, not every session)

- `docs/build-notes.md`: what Phases 1-3 built, every design decision and every bug already fixed.
  Read the relevant section before changing a file it covers, so earlier fixes are not undone.
  NEVER EDIT IT: it is an export of the user's claude.ai master doc and gets overwritten on re-export. Put changes in
  a corrections file (e.g. `docs/build-notes-corrections.md`: section, says now, live/correct, evidence)
- `docs/RUNBOOK.md`: day-to-day operations (session start, approve/reject, free test, eval, judge check, image
  rollout/rollback, Secret, RBAC, alerting, troubleshooting). Keep its commands in sync when a procedure changes.
- `docs/phase-4-notes.md`: Phase 4 files, design decisions, problems, live results and known limits.
- `docs/phase-5-notes.md`: Phase 5 (in-cluster agent) files, design decisions, problems, live results, known limits.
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
  - Its 5.3 Dockerfile and manifests differ: see `Dockerfile` and `deploy/agent*.yaml` (Role not ClusterRole,
    `--locked`, `imagePullPolicy: Never`, 384Mi)