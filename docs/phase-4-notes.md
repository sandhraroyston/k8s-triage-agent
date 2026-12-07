# Phase 4: Persistence and the API

Phase 4 moved the agent from a script with in-memory state to an HTTP service whose runs live in
Postgres. Alertmanager's webhook starts a run, a human approves or rejects it over HTTP, and a run
paused at approval survives the API process being stopped and started again.

Done-when met (2026-12-07): alert posted, run paused at approval, uvicorn stopped (Ctrl+C), started
again as a new process, run still `awaiting_approval`, approved, finished as `approved`.

## Files added or changed

| File | Role |
|---|---|
| `agent/store.py` (new) | `open_pool()`: psycopg `ConnectionPool` (autocommit, dict_row, prepare_threshold=0; min 1, max 5; waits up to 10 s at open). `make_checkpointer(pool)`: `PostgresSaver` + `setup()`. `threads_for_fingerprint(pool, fp)`: stored thread_ids starting with `fp-` (flap check). `python -m agent.store` lists the checkpoint tables, migrations and stored threads |
| `agent/runs.py` (new) | `RunService`, no HTTP: `start(alert) -> (thread_id, started, skip_reason)` runs the graph in a background thread, `status(thread_id)`, `resume(thread_id, decision)`. Process-local running set, errors and usage counters |
| `api/main.py` (rewritten) | Lifespan (token check, pool, checkpointer, graph with the fingerprint lookup; Langfuse flush and pool close at shutdown). `POST /alerts` (returns `skipped` as `{thread_id, reason}` and logs each skip), `GET /runs/{id}`, `POST /runs/{id}/approve` and `/reject`, `GET /healthz` |
| `.env.example` | `APPROVAL_TOKEN` (with how to generate one) and `RECORD_ALERTS=0` |
| `tests/test_runs.py` (new) | 10 tests: `RunService` against a tiny real LangGraph graph with `InMemorySaver` (4 of them for flapping alerts) |
| `tests/test_api.py` (new) | 21 tests: FastAPI `TestClient` with a stub run service |
| `.gitignore` | `logs/` (alert payloads, thread ids and decisions stay local) |
| `logs/` (new folder) | Where `tee -a` writes `api.log` |

The graph (`agent/graph.py`), prompts and guards did not change.

## Design decisions

| Decision | Reason |
|---|---|
| `PostgresSaver` on a connection pool, sync | The graph's nodes are sync. The pool is shared safely by the background run threads and the request threads |
| Pool `autocommit=True` | `setup()` runs migrations including `CREATE INDEX CONCURRENTLY`, which cannot run inside a transaction; every checkpoint write must be committed at once |
| Pool `row_factory=dict_row` | `PostgresSaver` reads rows by column name |
| Pool `max_size=5`, open with `wait=True, timeout=10` | Postgres has a 256Mi limit. A missing port-forward or wrong password fails at startup, not on the first alert |
| `setup()` on every startup | Safe to repeat (checked: same 10 migrations on two runs); no separate migration step |
| Run logic in `agent/runs.py`, not in the API | It can be tested against a real graph without HTTP, and the API tests can stub it |
| Dedupe repeats: skip a thread_id that is running or already stored | Alertmanager re-sends a firing alert with the same fingerprint and `startsAt`, so the same thread_id means the same notification |
| Dedupe flaps: skip an alert while another run for the same fingerprint is `running` or `awaiting_approval`; the skip reason is `open run <thread_id>` | A flapping alert resolves and fires again with a new `startsAt`, so it gets a new thread_id; without this check each flap was a new paid run and a new approval request for one incident |
| Only `running` and `awaiting_approval` block; `approved`, `escalated`, `failed`, `stopped` do not | After a decision or a crash, a new firing is a new episode and should be investigated; a dead run must never block new alerts forever |
| Find earlier runs with `thread_id LIKE '<fingerprint>-%'` on LangGraph's `checkpoints` table | No extra table to keep in sync. It relies on `PostgresSaver`'s table layout (commented in `store.py`); fingerprints are hex, so no LIKE escaping is needed; the table is small, so no index |
| The lookup is passed into `RunService` as `find_threads` | `RunService` stays free of SQL, and the tests use an `InMemorySaver` lookup instead of Postgres |
| The whole start decision (repeat, stored, open run, claim) runs under one `_start_lock` | Two alerts with one fingerprint and different thread_ids arriving together could otherwise both start, or both skip each other. Costs a few ms of queuing when alerts arrive together |
| `POST /alerts` returns `skipped` as `[{thread_id, reason}]` and logs each skip | You can tell a repeat (`already stored`) from a flap (`open run …`) in the response and in `logs/api.log` |
| Runs in daemon threads; `POST /alerts` returns at once | Alertmanager gets a fast 200; a run takes ~20-40 s |
| Approve/reject resume inline in the request | After approval only `approved` or `escalate` run; neither calls the model (resume took 23-25 ms live) |
| Blocking endpoints are plain `def` | FastAPI runs them in its threadpool, so a resume or Postgres query never blocks the event loop and incoming alerts |
| Resume while the thread is running gives 409 | A double click, or approve during reject, cannot resume twice |
| Status order: running, outcome, failed, awaiting_approval, stopped | `failed` = error caught in this process (traceback in `logs/api.log`); `stopped` = state left over with no known error, e.g. a run killed mid-gather by a restart |
| `X-Approval-Token` compared with `secrets.compare_digest` on bytes; checked before the run lookup | Constant-time comparison; callers without the token cannot probe which thread_ids exist (401, not 404) |
| API refuses to start without `APPROVAL_TOKEN` | An empty token would make `compare_digest("", "")` accept an empty header |
| Decision body needs a non-empty `by` | Every decision in the state and in Langfuse names who made it |
| No `approvals` table | The decision lives in graph state (CLAUDE.md overrides the build plan) |
| Start and resume use `run_config(thread_id, ["live", alertname])` and `trace_attributes` inside the worker thread | Same session and tags, so one incident is one Langfuse session; `trace_attributes` is contextvar-based, so it must be entered in the thread that runs the graph |
| `RECORD_ALERTS` off by default | Recording is only needed to capture new replay files |

## Problems hit

| Problem | Cause | Fix |
|---|---|---|
| uvicorn exited: `RuntimeError: APPROVAL_TOKEN is not set` | The token was not yet in `.env` | Added a generated token to `.env`. This is the startup check working as designed |
| `tail: cannot open 'logs/api.log'` | The `logs/` folder did not exist, so `tee` could not create the file | `mkdir -p logs` |
| Log lines from before the restart were missing | Ctrl+C also stops `tee`, so uvicorn's shutdown lines never reach the file; restarting without `tee -a` overwrote the file | Use `tee -a logs/api.log`. The restart evidence is the PID change (751601 -> 772647) |
| A `kubectl get pods -w` started with `!` kept running in the background | A watch never exits | Run watches in a separate terminal; use the plain `kubectl get` with `!` |
| Four paused runs for one incident: PodCrashLooping on orders-api (fingerprint `58b887a579b5bf40`) fired at 10:46, 10:49, 10:53 and 10:59 UTC | The alert resolved and fired again each time with a new `startsAt`, so `thread_id = fingerprint + startsAt` made a new thread; only exact repeats were deduplicated | Fingerprint check (design decisions above). The three later runs were rejected as duplicates (`escalated`, no model calls); 10:46 stays the real run. Fix live from 15:15:39 local; the 10:59 run (started 14:59:43) ran on the old code |

## Findings from the live runs

- **Fixed: flapping alert started a new run each time** (see Problems hit).
- **Why it flapped (checked in Prometheus with `scripts/prom_range.py`, 10:40-11:05 UTC).** The live rule
  is `waiting_reason{reason="CrashLoopBackOff"} == 1` with `for: 1m`; the `max_over_time[3m]` version in
  build-notes was never applied. Each container restart (count 6, 7, 8 at 10:46:45, 10:51:45, 10:56:45)
  cleared CrashLoopBackOff for 45-75 s, so the alert resolved, then waited a new 1-minute `for:` and
  fired with a new `startsAt`. Prometheus (up since 2026-12-05) and kube-state-metrics did not restart.
  Fix: `keep_firing_for: 5m` on all four rules (applied; Prometheus reports 300 s). The longest gap
  between firings was about 2.5 min, so the four alerts would have been one.
- **Docs drift.** Also described in Phase 1 but not in `deploy/` or the cluster: `max by (namespace,
  deployment)` in DeploymentReplicasUnavailable, `annotations.summary`, and `deployment` in `group_by`.
- **Category varied between runs.** Run B named the right root cause (`DATABASE_URL` missing,
  KeyError) but chose category `config`; `DIAGNOSE_SYSTEM` defines a missing env var as
  `crashloop`. Phase 3 never showed this. It matters for Phase 7 scoring.
- **`&lt;value&gt;` in the proposed command.** `prompts.py` writes a plain `<value>` and no code
  between the model and the API escapes text, so the HTML entities come from the model's
  structured output. They appeared in every run. Harmless as a placeholder, but bad to copy.
- **Run A used 5 tool calls with grounding 0.75**; runs B and C from the same recording used 3
  tool calls (B: grounding 1.0). The cause is not confirmed; the Langfuse trace for session
  `14f5d8d6db7ff98f-2026-11-27T12:48:44.425Z` shows the call sequence and the unmatched quote.
- **Thread ids with `:` work in URLs.** curl sends them as `%3A`; FastAPI decodes them back
  (`test_thread_id_with_colons_in_path`).

## Known limits

- A run killed mid-gather (not at the interrupt) is not resumed after a restart; it shows as `stopped`.
- One uvicorn worker only: the running set, errors and usage counters are in process memory.
- `usage` in `GET /runs` is `null` after a restart (the counter lived in the old process); Langfuse keeps the cost.
- Stopping the API while a run is mid-gather closes the pool under it; after restart that run shows as `stopped`.
- A run left `awaiting_approval` blocks new runs for its fingerprint until someone approves or rejects it
  (intended: one incident, one decision). There is no timeout.
- The flap check finds earlier runs by thread_id prefix in LangGraph's own table; a change to
  `langgraph-checkpoint-postgres`'s schema would break it (re-check on upgrade).

## Test results

| | Before Phase 4 | After |
|---|---|---|
| `uv run pytest -q` | 15 passed | 46 passed (15 + 10 `test_runs.py` + 21 `test_api.py`), ~3 s, no model calls |

The flap fix added 5 of these (41 -> 46): flap while the first run is awaiting approval (skipped),
while it is running (skipped), after it finished (started), after it failed or stopped (started),
and the skip reason in the API response.

Live flap check (no model calls): `threads_for_fingerprint` found all 4 stored threads for
`58b887a579b5bf40` in Postgres; a posted alert with that fingerprint and a new `startsAt` (11:30)
came back `skipped` with `open run 58b887a579b5bf40-2026-12-07T10:46:14.425Z`, and the log showed the
`skip` line. The three rejected (`escalated`) runs did not block; the one still awaiting approval did.

Smoke checks without model calls (Step 4): healthz ok; resolved alert ignored; unknown run 404;
no token 401; wrong token 401; right token and unknown run 404; missing `by` 422.

Live runs, crashloop-01 (2026-12-07):

| Run | Path tested | Category | Grounding | Tool calls | Model calls | Cost | Start to pause | Result |
|---|---|---|---|---|---|---|---|---|
| A | approve, then approve again | crashloop | 0.75 | 5 | 9 | $0.0059 | 30 s | `approved` (200); second approve 409 "run is not waiting for approval" |
| B | reject | config | 1.0 | 3 | 7 | $0.0044 | 23 s | `escalated`, reason "fix rejected by sandhra: live reject test" |
| C | restart, then approve | not captured | not captured | not captured | 8 | $0.0050 | under 1 min | `awaiting_approval` after restart; `approved` |

- Duplicate post while running: skipped. Duplicate post after the run finished: skipped.
- Resume after a decision: 23-25 ms (no model calls; usage unchanged).
- Restart: API down (`curl` 000); Postgres held 8 threads; new process (PID 772647) showed C as
  `awaiting_approval` with `usage: null`, approved it, and it finished.
- Alertmanager's real webhook also started 5 runs end to end (4 for the flapping PodCrashLooping
  alert, 1 for `e4d6cfd767765367`); all reached `awaiting_approval`.
- Spend this phase: about $0.04 (3 posted runs + 5 from Alertmanager).

CV line: human-approval runs survive API restarts; graph state is checkpointed in Postgres
(LangGraph `PostgresSaver`), and a paused run was resumed by a new process after a full shutdown.

## Lines to change in the project status file (CLAUDE.md)

- `## Done`: add "Phase 4 (persistence and API): runs checkpointed in Postgres; webhook starts runs;
  approve/reject over HTTP with a token; restart test passed; flapping alerts deduplicated by
  fingerprint. Tests: 46 passing."
- `## Environment`, Tests: "15 passing at the start of Phase 4" -> "46 passing at the end of Phase 4".
- `## Environment`, API command: `tee logs/api.log` -> `tee -a logs/api.log`; add "`logs/` must exist"
  and "`APPROVAL_TOKEN` must be set in `.env` or the API will not start".
- `## Code map`: `api/main.py` -> "FastAPI: `POST /alerts` (starts runs; records only with
  `RECORD_ALERTS=1`), `GET /runs/{id}`, `POST /runs/{id}/approve|reject` (`X-Approval-Token`), `GET /healthz`";
  add `agent/store.py` (pool + PostgresSaver; `python -m agent.store` check) and `agent/runs.py`
  (`RunService`: start, status, resume; statuses running | awaiting_approval | approved | escalated |
  failed | stopped | not_found); add `tests/test_runs.py` and `tests/test_api.py`.
- Replace `## Phase 4 (NOW)` with the Phase 5 section, marked NOW. Flapping-alert dedupe: done
  (open item left: why the rule flaps; `keep_firing_for` step).
