K8s Triage Agent: Build Notes
Nov 27, 2026 · @sandhra royston
A running record of what each phase built, what every file does, and what broke along the way. A new section is added at the end of each phase.
Phase 1: The lab
Phase 1 built a test lab: a k3s cluster that breaks in four controlled ways, raises real alerts, and saves them as replayable JSON. There is no AI yet; this is the incident environment the agent will investigate, plus an answer key to grade it against.
How one alert travels through the lab:
1.  A broken Deployment from scenarios/ starts failing in the scenarios namespace.
2.  kube-state-metrics turns pod and deployment status into metrics.
3.  Prometheus scrapes them every 30 seconds and evaluates the rules in alert-rules.yaml.
4.  When a rule stays true for its for: time, the alert fires and goes to Alertmanager.
5.  Alertmanager groups it and posts a webhook to the API in api/main.py.
6.  The API saves the payload as a JSON file in recordings/.
Files produced:
File
Role
deploy/kps-values.yaml
Settings for the monitoring stack (Prometheus, Alertmanager, kube-state-metrics, operator)
deploy/alert-rules.yaml
The four alert rules
scenarios/*.yaml
Four Deployments broken on purpose
scenarios/expected.yaml
The answer key: correct root cause per scenario
api/main.py
Webhook receiver that saves alerts
recordings/*.json
Real alert payloads for replay
runbooks/*.md
Seven investigation guides the agent will search
deploy/kps-values.yaml: the monitoring stack
kube-prometheus-stack ("kps") is one Helm chart that installs Prometheus, Alertmanager, kube-state-metrics and the Prometheus Operator. The values file customizes it for a small, quiet lab.
Setting
What it does
Why
defaultRules: { create: false }
Turns off the ~100 alert rules the chart ships with
Several fire constantly on k3s (for example "scheduler down"); false alarms would confuse the agent and spoil the evaluation
enabled: false on Grafana, node-exporter, apiserver, scheduler, controller-manager, etcd, proxy, CoreDNS
Skips components the lab doesn't need
Saves memory; k3s bundles several of them so they can't be scraped anyway
prometheus.prometheusSpec
1 day retention, 30 s scrape interval, memory request and limit
Keeps Prometheus from taking over WSL's memory
alertmanager.alertmanagerSpec.resources
Memory request 32Mi, limit 128Mi
Both must be set; see the problems section
alertmanager.config.route
Sends every alert to triage-agent
One destination for all lab alerts
group_by: [alertname, namespace, pod]
One notification per alert type per pod
Each incident arrives as its own payload
group_wait: 10s
Waits briefly to batch related alerts
Fast enough for testing
group_interval: 1m
How often changes to a group are sent

repeat_interval
How long before a still-firing alert is sent again
Why no new alerts arrived after the code changed: they had already been sent
routes: [] and the 'null' receiver
Neutralize the chart's default Watchdog route
Otherwise the config can refer to a receiver that doesn't exist
receivers: triage-agent webhook, send_resolved: true
Posts alerts to the API, including when they clear
During development the URL is the WSL IP; in Phase 5 it becomes http://triage-agent.triage.svc:8080/alerts
deploy/alert-rules.yaml: the four alerts
The file is a PrometheusRule, a custom Kubernetes resource the operator watches and loads into Prometheus. The operator only picks up rules labelled release: kps, so that label is required.
Each rule has three parts: expr (a PromQL condition that is true while the problem exists), for (how long it must stay true before firing, so short blips are ignored), and annotations.summary (a readable sentence the agent receives). All four are filtered to namespace="scenarios", so only test workloads can trigger them.
Alert
Condition (kube-state-metrics metric)
Fires when
PodCrashLooping
max_over_time(kube_pod_container_status_waiting_reason{reason="CrashLoopBackOff"}[3m]) >= 1
A container waits in CrashLoopBackOff for 1 minute
PodOOMKilled
kube_pod_container_status_last_terminated_reason{reason="OOMKilled"} == 1
The container's last exit was an out-of-memory kill (30 s)
ContainerConfigError
kube_pod_container_status_waiting_reason{reason="CreateContainerConfigError"} == 1
Kubernetes can't create the container because its config is broken (30 s)
DeploymentReplicasUnavailable
max by (namespace, deployment) (kube_deployment_status_replicas_available) < max by (namespace, deployment) (kube_deployment_spec_replicas)
Fewer ready pods than desired for 2 minutes
scenarios/: four workloads broken on purpose
Each scenario is a realistic Deployment with one planted fault, kept as a flat file.
File
Planted fault
What you see
Alert(s)
oom-01.yaml
Stress container allocates 150 MB under a 64 MB limit
OOMKilled, then CrashLoopBackOff
PodOOMKilled, then PodCrashLooping
crashloop-01.yaml
Python app reads DATABASE_URL, which isn't set
Error, then CrashLoopBackOff
PodCrashLooping
config-01.yaml
Pod references ConfigMap key PAYMENT_GATEWAY_URL, which doesn't exist
CreateContainerConfigError, no logs
ContainerConfigError
readiness-01.yaml
nginx readiness probe checks /healthz, which returns 404
Running but 0/1 Ready
DeploymentReplicasUnavailable
The OOM scenario firing two alerts is realistic: the agent has to work out that the crash loop is caused by the OOM.
scenarios/expected.yaml is the answer key: for each scenario, the alert, the correct root cause and the key evidence. It was written before the agent sees anything, so the Phase 7 accuracy score stays honest.
Run one at a time: kubectl apply -f scenarios/<name>.yaml, watch localhost:9090/alerts, then kubectl delete -f the same file.
api/main.py and recordings/: capturing real alerts
api/main.py is a minimal FastAPI app with two endpoints:
• GET /healthz returns {"status": "ok"}. It becomes the Kubernetes liveness check later.
• POST /alerts receives Alertmanager's JSON, creates recordings/ if needed, and writes each payload to its own file named <alertname>-<status>-<timestamp>.json.
It runs with uv run uvicorn api.main:app --reload --host 0.0.0.0 --port 8080. 0.0.0.0 matters: pods reach the API through the WSL IP, and 127.0.0.1 only accepts connections from WSL itself. In Phase 4 this same endpoint starts the LangGraph run instead of only saving the alert.
Each file in recordings/ is exactly what the agent will receive:
• status: firing or resolved
• commonLabels: alertname, namespace, pod, container
• alerts[]: one entry per alert, with labels, annotations.summary, startsAt and fingerprint (a unique ID for that alert)
Keep one clean file per scenario (for example crashloop-01.json) plus one resolved example, and commit them. From Phase 2 on, test with curl -X POST localhost:8080/alerts -H 'Content-Type: application/json' -d @recordings/crashloop-01.json instead of breaking pods.
runbooks/: investigation guides
Seven short markdown notes on how to investigate each kind of failure: oom.md, crashloop.md, config-error.md, readiness.md, image-pull.md, pending-pod.md, rollout-stuck.md. The last three cover failures the lab doesn't trigger yet, so the agent has to pick the right runbook from similar ones.
Each uses the same five sections: Symptoms, What to check (using the agent's tool names and real PromQL), Usual causes, Usual fixes, and Safe automatic action. Most say "none, escalate", because a restart doesn't fix an OOM, a missing ConfigMap or a wrong probe.
They tell the agent where to look, never the answer to a specific scenario. In Phase 2 they are loaded into Postgres for full-text search.
Problems hit and fixes
Problem
Cause
Fix
How it was found
Alertmanager pod never appeared
Only a 64Mi memory limit was set; the operator added a default 200Mi request, and Kubernetes rejects a request larger than the limit
Set both: request 32Mi, limit 128Mi
kubectl describe alertmanager: status condition ReconciliationFailed
No alerts after changing the API code
Alertmanager had already sent those alerts and waits repeat_interval before re-sending
Delete and re-apply the scenario to create fresh alerts; use repeat_interval: 5m during development
The first payloads arrived before the code reload in the uvicorn log
API returned 500 Internal Server Error
NameError: name 'OUT' is not defined: the file on disk was missing the OUT = pathlib.Path("recordings") line
Rewrote api/main.py from the terminal
Traceback in the uvicorn terminal
Pods couldn't reach the API
uvicorn listened only on 127.0.0.1
Run with --host 0.0.0.0; webhook URL uses the WSL IP
Test pod with curl
To watch for: the WSL IP changes after wsl --shutdown or a reboot. If alerts stop arriving, update the webhook URL and run helm upgrade again.
Recording lessons
Recording the alerts surfaced five more problems, all in the alerting config rather than the code.
Problem
Cause
Fix
Alertmanager logged no such host
Webhook still pointed at triage-agent.triage.svc, which doesn't exist until Phase 5
Set the URL to the WSL IP; helm upgrade
Alertmanager logged connection refused on :9093
Wrong port in the URL (9093 is Alertmanager's own)
http://<WSL IP>:8080/alerts
DeploymentReplicasUnavailable carried pod=kps-kube-state-metrics-...
Deployment metrics have no pod of their own, so Prometheus attached the exporter's pod
max by (namespace, deployment) (...) in the rule
PodCrashLooping didn't fire for crashloop-01
Each restart briefly sets the container to Running, resetting the rule's 1-minute for: timer
max_over_time(...[3m]) >= 1
Different deployments' alerts batched together
With no pod label, all deployment alerts shared one Alertmanager group
group_by: [alertname, namespace, pod, deployment]
One root cause fires several alerts: the OOM scenario fires PodOOMKilled, then PodCrashLooping, then DeploymentReplicasUnavailable. Every scenario where pods aren't Ready also fires DeploymentReplicasUnavailable after about 2 minutes.
Final recordings: oom-01, oom-01-crashloop, oom-01-deployment, crashloop-01, config-01, readiness-01 and resolved-example.
Hand-off to Phase 2
Phase 1 delivers a predictable incident environment with known answers, and replayable alerts. Phase 2 builds the agent's read-only tools (PromQL, pod logs, events, describe, list pods, runbook search) and tests them by hand against these scenarios.
Phase 2: Read-only tools
Phase 2 built the agent's eyes: six read-only Python tools, tested by hand against every scenario before any LLM is involved. If the agent gets something wrong in Phase 3, the cause is its reasoning, not missing data.
File
Role
deploy/postgres.yaml
Postgres in the triage namespace: Secret, PVC, Deployment, Service
.env.example / .env
Settings template (in git) and real settings (not in git)
agent/config.py
Reads settings from the environment
agent/safety.py
redact() and clip()
agent/k8s.py
Kubernetes API clients
agent/tools.py
The six tools and READ_TOOLS
scripts/load_runbooks.py
Loads runbooks/*.md into Postgres
scripts/try_tools.py
Runs every tool against one scenario
tests/test_safety.py
7 tests for redaction and clipping
Postgres, config and safety
Postgres runs as a single pod in triage with a 1Gi local-path volume, strategy: Recreate (never two pods on one disk), a 256Mi limit and a pg_isready readiness probe. It holds the runbooks now, and the agent's run state and approvals in Phase 4. During development, Prometheus and Postgres are reached through kubectl port-forward on 9090 and 5432.
Config: every URL and limit is read from the environment, so the same code runs on the laptop (from .env) and later in the cluster (from a Secret). .env holds passwords and stays out of git; .env.example documents the settings.
Safety: every tool's output passes through safe() before the model sees it.
• redact() hides secret-looking KEY=value pairs, Authorization headers, passwords inside URLs, and JWTs. Logs and environment variables often contain secrets, and everything the model sees also ends up in Langfuse.
• clip() caps output at 4,000 characters. For logs it keeps the end, because the crash message is usually in the last lines.
Runbook search uses Postgres full-text search: a generated tsvector column with a GIN index. Queries match any word and rank results, because requiring every word in a model-written query would usually match nothing.
The six tools
Tool
Returns
Why the agent needs it
list_pods
A deployment's current pods: status, readiness, restarts, age
Alerts name a deployment or a pod that may be gone; pod names change on every restart
describe_pod
Container state, last exit reason and code, restarts, requests and limits, probes, env sources
Shows OOMKilled with exit 137, the 64Mi limit, the /healthz probe, the ConfigMap key reference
get_pod_events
Kubernetes events, newest first
The only evidence when a container never started; gives the probe's exact HTTP status
get_pod_logs
Last 200 lines; previous=True for the run before the crash
Where the app states its own error, such as KeyError: 'DATABASE_URL'
promql_query
Metric values with noisy labels removed
Numbers: restarts, memory against limits, replicas
search_runbooks
The two best-matching runbooks
Tells the agent what to check next
Rules every tool follows:
• Read only. Nothing can change the cluster.
• Namespace allowlist. The Kubernetes tools only read ALLOWED_NAMESPACES (scenarios).
• Errors as text, never exceptions. The model reads error 404: Not Found and can try another name instead of the run crashing.
• Secret-looking environment variables show <redacted> instead of their value.
• The docstring is the model's manual. It says what the tool is for and when not to use it (for example, no logs exist for a container that never started).
Tool test results
Each scenario was applied, given 1.5–2.5 minutes to break, then run through try_tools.py. All four produced the evidence needed for a correct diagnosis, and the right runbook ranked first every time.
Scenario
Decisive evidence
Notes
crashloop-01
Logs: KeyError: 'DATABASE_URL'; describe_pod: exit code 1, env: []
Memory query empty: the container dies within a second
oom-01
describe_pod: OOMKilled, exit 137, limit 64Mi against --vm-bytes 150M
Memory query empty: killed before Prometheus can scrape it; previous logs already removed
config-01
State and events: couldn't find key PAYMENT_GATEWAY_URL in ConfigMap scenarios/payments-config; env shows GATEWAY_URL needs it
No logs: the container never started
readiness-01
Events: Readiness probe failed ... statuscode: 404 (24 times); probe on /healthz port 80; nginx logs the missing file
One early connection refused while nginx started: realistic noise
Safety checks passed: a blocked namespace and a missing pod both return clear error text. uv run pytest: 7 passed.
Problems hit and fixes
Problem
Cause
Fix
previous=True returned unable to retrieve container logs for containerd://... as if it were log content
Kubernetes answers 200 with that text once the old container is removed
get_pod_logs detects it and tells the agent to read the current logs
Missing CrashLoopBackOff status and PromQL data on the first run
Tools ran seconds after kubectl apply, before Prometheus scraped anything
Wait about 2 minutes. In real use the alert's own delay (scrape plus for:) guarantees the evidence exists
ImportError: attempted relative import in try_tools.py
The tools code was pasted into scripts/try_tools.py
Restored both files
UnboundLocalError: ... 'noise'
The noise line was indented into the if block above it
Moved it back to function level
Two lessons for testing:
• A replayed recording makes the agent investigate the live cluster, not the recording. The scenario must be running, and its alert firing, before a replay; otherwise the tools find nothing and the agent looks wrong.
• In real use, the bigger risk is evidence disappearing: events expire after about an hour, previous logs get removed, pods get replaced. The agent should run as soon as an alert arrives.
Hand-off to Phase 3
The tools return clean, redacted, size-capped evidence for all four failure types. Phase 3 builds the LangGraph agent that calls them: triage, an evidence-gathering loop, a structured diagnosis and a proposed fix, traced in Langfuse.
Phase 3 + 6: The agent and tracing
Phase 3 built the LangGraph agent. It triages an alert, gathers evidence with the six tools (8 calls at most), writes a structured diagnosis, proposes one fix and pauses for a human. Phase 6 traces every run in Langfuse Cloud. The model is OpenAI gpt-4.1-mini through LangChain's init_chat_model, so switching provider or model is one line in .env.
File
Role
agent/llm.py
Loads .env, the model (LLM_MODEL) and the limits (MAX_TOOL_CALLS, MIN_CONFIDENCE, MIN_GROUNDING, ALLOWED_NAMESPACES)
agent/schemas.py
Diagnosis and ProposedAction (Pydantic)
agent/prompts.py
Prompts for triage, gather, diagnose and propose
agent/guards.py
Deterministic checks: tool cap, evidence grounding, command sanitizing, escalation rules
agent/tracing.py
Langfuse callback, session per incident, flush
agent/graph.py
State, nodes, routing, build_graph(checkpointer)
scripts/run_agent.py
Runs the agent on a recording; prints every step; --decision, --save, --no-trace
tests/test_guards.py
7 tests for the guards
How a run flows
1.  triage: checks the namespace is allowed, then one model call writes a 3–5 point plan.
2.  gather and tools loop: the model asks for tools; the tools node runs them and counts the calls. A request that would go past 8 calls goes straight to diagnose.
3.  diagnose: one structured call returns Diagnosis (root cause, category, evidence quotes, confidence). Code then measures grounding: the share of quotes that appear word for word in tool output.
4.  propose: one structured call returns ProposedAction (kind, summary, 1–3 kubectl commands, risk). Code drops unsafe commands.
5.  If the fix is safe and well supported, approval pauses with interrupt(). Approve goes to approved (a human applies the commands); reject goes to escalate.
6.  Unknown cause, no safe fix, confidence below 0.6 or grounding below 0.5 go straight to escalate.
Guardrails
Guard
What it does
Why
Tool cap
Runs a batch of tool calls only if all of them fit in the 8-call budget
Bounds cost and latency per incident
Grounding score
Checks each evidence quote against the real tool output, comparing words and numbers in order and ignoring punctuation
Catches invented evidence; low grounding escalates
Command sanitizer
Keeps only kubectl commands with -n <allowed namespace>; drops delete, exec, drain, secrets, -A
The commands go to a human, but they should be safe to copy
Namespace allowlist
Alerts outside ALLOWED_NAMESPACES escalate before any model call
Same scope as the tools
Escalation rules
Unknown cause, no fix, low confidence, low grounding or a rejection all go to a human
The agent never acts on weak evidence
Design decisions
• No executor. approved only records the decision; a human runs the commands. The agent stays read-only, and no model output reaches the Kubernetes API.
• Custom tools node instead of ToolNode. It counts calls for the cap and turns every exception into text the model can read.
• diagnose builds its own prompt from the alert and a digest of tool results. When the cap cuts the loop, the message history ends in unanswered tool calls, which OpenAI rejects.
• Structured output with method="function_calling". OpenAI's strict JSON-schema mode rejects optional fields with defaults; function calling also works with every provider.
• State holds plain dicts (model_dump()), so the Postgres checkpointer and the API in Phase 4 can store and return them as JSON.
• One Langfuse session per incident (thread_id = fingerprint + startsAt); the first run and the resume after approval share it. Dev runs add a timestamp suffix so repeated runs stay apart.
• Tested before any real model call: a fake model and stub tools exercised every path (approve, reject, cap, low confidence, invented evidence, unknown cause, blocked namespace, tool exception). This caught one bug: commands for a blocked namespace were kept.
Live test: crashloop-01
The first live run found the right root cause, the missing DATABASE_URL, but used 6 tool calls and only just passed the grounding check. Fixing three problems in the prompts and the grounding check halved the tool calls and raised grounding to 1.0, with the same correct diagnosis.
Measure
First run
After the fixes
Diagnosis
crashloop: DATABASE_URL not set, KeyError, exit code 1 (confidence 0.95)
Same
Tool calls
6 (2 wasted on a replaced pod)
3: list_pods → describe_pod → get_pod_logs(previous=True)
Grounding
0.5: 2 of 4 quotes not matched
1.0: 5 of 5 quotes found in tool output
Time to diagnosis
18.3 s
14.1 s
Triage plan
Suggested kubectl commands and a node check the agent can't run
Names only the agent's six tools
Proposed fix
kubectl set env ... plus an unneeded kubectl rollout restart
kubectl set env deployment/orders-api DATABASE_URL=<value> -n scenarios only
Problems hit and fixes
Problem
Cause
Fix
Grounding 0.5 on a correct diagnosis
The model reformatted JSON when quoting, writing exit_code: 1 for "exit_code": 1, and the check compared exact characters
guards.py now compares only words and numbers, in order, ignoring punctuation and spacing. DIAGNOSE_SYSTEM asks for quotes copied character for character. New test test_grounding_ignores_json_punctuation
Two wasted tool calls and error 404: Not Found
The first turn called list_pods and describe_pod together, using the pod name from the alert, which had already been replaced; it then called list_pods again
GATHER_SYSTEM: the first turn is list_pods alone, and only pod names it returned may be inspected
Triage plan listed kubectl commands and a node check
The prompt didn't name the agent's tools
TRIAGE_SYSTEM lists the six tools and forbids kubectl commands
Unneeded rollout restart in the fix
The model didn't know that kubectl set env already rolls out new pods
PROPOSE_SYSTEM says set env, set resources and patch already roll out new pods
Lesson: a correct answer can still fail a guard. With one more reformatted quote, the 0.5 grounding threshold would have sent a right diagnosis to a human. Check the guard numbers on real runs, not only the final verdict. After the fixes: uv run pytest -q shows 14 passed.
Live test: oom-01, one cause behind three alerts
One broken app (report-worker allocates 150M under a 64Mi limit) fires three different alerts. The agent found the same root cause, OOM, from all three. That includes the PodCrashLooping alert, whose text never mentions memory. The first round escalated one correct answer and proposed vague or too-tight memory values. After two fixes, all three runs were approved with grounding 1.0 and a 256Mi fix.
Run (alert received)
First round
After the fixes
oom-01 (PodOOMKilled)
oom, grounding 0.67, 5 tool calls, approved, fix 200Mi, $0.0065
oom, grounding 1.0, 4 tool calls, approved, fix 256Mi, $0.0055
oom-01-crashloop (PodCrashLooping)
oom, grounding 0.4, 3 tool calls, escalated, fix 150Mi, $0.0043
oom, grounding 1.0, 2 tool calls, approved, fix 256Mi, $0.0035
oom-01-deployment (DeploymentReplicasUnavailable)
oom, grounding 1.0, 2 tool calls, approved, fix <new-memory-limit>, $0.0031
oom, grounding 1.0, 2 tool calls, approved, fix 256Mi, $0.0038
Time to diagnosis after the fixes: 15.8–20.9 s. Cost: under 1 cent per run (6–8 model calls, 6k–11k tokens).
The agent also handled two awkward inputs. The DeploymentReplicasUnavailable recording carries a wrong pod label (kps-kube-state-metrics-..., recorded before the Phase 1 rule fix); the agent used the deployment name instead. When the previous container's logs were already removed, it followed the tool's hint and read the current logs.
Problems hit and fixes
Problem
Cause
Fix
A correct OOM diagnosis escalated with grounding 0.4
The model put labels inside its quotes (Memory limits: "64Mi", Event: "Back-off ..."), and those labels are not in any tool output
Evidence is now structured: each item has source (the tool) and quote (the exact text). DIAGNOSE_SYSTEM forbids labels inside quotes. graph.py checks only the quote field
Fix proposed <new-memory-limit>, or exactly 150Mi, which would still OOM
The diagnosis didn't always state the numbers, and the propose prompt gave no sizing rule
DIAGNOSE_SYSTEM: name the limit and the amount needed. PROPOSE_SYSTEM: use concrete values and size memory at about 1.5x the need, rounded up (150M → 256Mi)
PodCrashLooping stayed pending for the OOM app
CrashLoopBackOff only shows between restarts, and the OOM container runs a few seconds before each kill
No change needed: the agent reads pods, events and logs, not the alert state. The alert fires after a few more restarts
The structured evidence also adds traceability: every quote in a diagnosis now names the tool that proved it.
Live test: config-01, the reject path
The diagnosis was right on every run: config, key PAYMENT_GATEWAY_URL missing from ConfigMap payments-config, grounding 1.0, 3 tool calls, and no get_pod_logs call (a container that never started has no logs). Run with --decision reject, each run ended escalated with fix rejected by run_agent.py, which proves the reject path. The proposed fix took three rounds to get right, and the second round exposed a hole in the command filter.
Round
Proposed fix
Verdict
1
kubectl edit configmap payments-config -n scenarios
Interactive: opens an editor, so a human can't copy-paste it
2
kubectl create configmap ... --dry-run=client -o yaml | kubectl apply -f -, labelled fix_env_var
Dangerous: rebuilds the ConfigMap with one key and deletes the others. The pipe passed the filter. Wrong kind
3
kubectl patch configmap payments-config -n scenarios --type merge -p '{"data":{"PAYMENT_GATEWAY_URL":"<value>"}}', labelled fix_configmap
Correct: adds only the missing key (12.0 s, $0.0036)
Live test: readiness-01, ignoring startup noise
The first run got the category right (probe) but built part of the root cause on one early connection refused event from while nginx was starting. It claimed port 80 wasn't listening and proposed changing the port to <correct_port>. The 24 later probe failures all got HTTP 404, which proves nginx was answering on port 80. After the fix, the root cause names only the unserved /healthz path, and the fix patches only the path, to /.
Measure
First run
After the fixes
Root cause
/healthz not served and port 80 not listening (false)
/healthz not served by nginx
Fix
Change the port to <correct_port> and the path to <correct_path>
kubectl patch deployment storefront ... setting only the readiness path to /, with a note to confirm
Tool calls
5 (both pods described, events for both)
4 (both pods described, events for one)
Grounding
0.75
0.8
Time to diagnosis
20.0 s
17.4 s
Known minor inefficiency: the model still describes both replicas, because it asks for them together in one turn before the "one pod is enough" rule can apply. That's one extra call per run; not fixed.
Problems hit and fixes
Problem
Cause
Fix
Command filter let | kubectl apply -f - through
The filter only checked that a command starts with kubectl and has -n scenarios, so anything could follow a pipe, ; or && (even ; rm -rf /)
guards.py drops any command containing |, ;, &, a backtick or $(. New test test_sanitize_blocks_shell_chaining uses the exact command from the run
ConfigMap fix would delete other keys
No rule on how to change one key
PROPOSE_SYSTEM: add only the missing key with kubectl patch configmap ... --type merge; never recreate or re-apply a whole ConfigMap
Interactive kubectl edit; ConfigMap fix labelled fix_env_var
No rule against interactive commands or on naming the kind
PROPOSE_SYSTEM: one plain non-interactive command each; name the kind after what changes
Readiness root cause built on one startup event
The model gave one early connection refused the same weight as 24 later 404s
DIAGNOSE_SYSTEM: base the cause on the repeated, most recent failure; an HTTP status code proves the port is answering
Fix changed a working port and used placeholders
No rule to change only what is wrong
PROPOSE_SYSTEM: leave correct settings alone; for a 404 probe path, use a path shown to work, or / with a note to confirm
Duplicate calls on both replicas
Pods of one deployment were inspected one by one
GATHER_SYSTEM: inspect one failing pod; a second only if the first doesn't explain it
After these fixes: uv run pytest -q shows 15 passed.
Phase 3 summary
With the final prompts and guards, the agent named the right root cause for all 6 firing recordings (4 failure types, including 3 different alerts for the OOM app). It used 3.0 tool calls on average (never more than 4 of the 8 allowed) and took a median of 16.6 s to diagnosis, at about $0.004 per run. The resolved recording printed "nothing to triage", as it should. Across all 13 dev runs, the category was right every time; the only wrong outcome was one correct OOM diagnosis escalated by the grounding check before the evidence fix.
Final run per recording (scripts/summarize_runs.py):
Recording
Category
Grounding
Tool calls
Time to diagnosis
Cost
Outcome
crashloop-01
crashloop
1.0
3
14.1 s
not recorded*
approved
oom-01
oom
1.0
4
17.5 s
$0.0055
approved
oom-01-crashloop
oom
1.0
2
15.8 s
$0.0035
approved
oom-01-deployment
oom
1.0
2
20.9 s
$0.0038
approved
config-01
config
1.0
3
12.0 s
$0.0036
escalated (rejected on purpose)
readiness-01
probe
0.8
4
17.4 s
$0.0051
approved
resolved-example
none
none
0
none
$0
nothing to triage
*Run before the usage counter existed. The OpenAI dashboard shows both crashloop runs plus the smoke test cost $0.01 together.
Total model spend for all Phase 3 testing: about $0.06. runs/summary.csv holds every run.
Caveat for the CV numbers: the prompts were tuned on these same scenarios, so these results are optimistic. The honest accuracy figure comes from Phase 7, which runs new variants whose answers are written before the agent sees them.
Also added in this phase: UsageCounter in agent/tracing.py (a LangChain callback counting model calls and tokens per run, priced from LLM_PRICE_INPUT_PER_M / LLM_PRICE_OUTPUT_PER_M) and scripts/summarize_runs.py (one table plus runs/summary.csv from all saved runs). Both work without Langfuse and will be reused by the Phase 7 eval runner.
Hand-off to Phase 4
The agent works from a script, with its state held in memory: if the process stops while a run is waiting for approval, the run is lost. Phase 4 swaps the in-memory checkpointer for PostgresSaver, so a paused run survives a restart. It also extends api/main.py so that POST /alerts starts a run, GET /runs/{id} shows it, and approve and reject endpoints resume it. build_graph(checkpointer) already accepts the new checkpointer, and the state is stored as plain dicts, so the graph itself doesn't change.
Phase 4: Persistence and the API
Phase 4 turned the agent from a script with in-memory state into an HTTP service whose runs live in Postgres. Alertmanager's webhook starts a run, a human approves or rejects it over HTTP with a token, and a run paused at approval survives the API process being stopped and started again. The graph, prompts and guards did not change. Full details: docs/phase-4-notes.md.
File
Role
agent/store.py
Connection pool (autocommit, dict_row, prepare_threshold=0, max 5), PostgresSaver + setup(), threads_for_fingerprint() for the flap check; python -m agent.store checks tables, migrations and stored threads
agent/runs.py
RunService (no HTTP): start(alert) in a background thread, status(thread_id), resume(thread_id, decision); dedupe of repeats and flaps
api/main.py
Lifespan (token check, pool, graph), POST /alerts, GET /runs/{id}, POST /runs/{id}/approve and /reject (X-Approval-Token), GET /healthz
tests/test_runs.py
10 tests: RunService on a tiny real graph with InMemorySaver
tests/test_api.py
21 tests: TestClient with a stub run service
How an alert becomes a run
1.  Alertmanager posts to POST /alerts. Resolved alerts are ignored.
2.  Each firing alert gets thread_id = fingerprint-startsAt. It is skipped if that thread is running or stored (a repeat notification), or if another run for the same fingerprint is still running or awaiting approval (a flap). The response lists each skip with its reason.
3.  Otherwise the graph runs in a background thread until it pauses at approval or ends; the endpoint returns at once.
4.  GET /runs/{id} shows status (running, awaiting_approval, approved, escalated, failed, stopped), diagnosis, grounding, proposed action and usage.
5.  POST /runs/{id}/approve or /reject checks the token, then resumes the graph inline with Command(resume=...). Only approved or escalate run after that, with no model calls (23-25 ms live).
Design decisions
• PostgresSaver on a sync connection pool, autocommit (setup() runs CREATE INDEX CONCURRENTLY) and dict_row (the saver reads columns by name). setup() runs on every startup; it is safe to repeat.
• Run logic lives in agent/runs.py, not the API, so it is tested against a real graph without HTTP, and the API tests stub it.
• Blocking endpoints are plain def, so FastAPI runs them in its threadpool and never blocks the event loop.
• A resume while the run is busy gives 409, so a double click cannot resume twice.
• failed (error caught in this process, traceback in logs/api.log) is kept apart from stopped (state left over with no known error, e.g. killed by a restart).
• The token is compared with secrets.compare_digest and checked before the run lookup (401, not 404), and the API refuses to start without one.
• Flapping alerts: an alert that resolves and fires again gets a new startsAt, so a new thread_id. Before starting, the service looks up earlier runs with thread_id LIKE 'fingerprint-%' in LangGraph's checkpoints table and skips the alert while one is running or awaiting approval. Finished, failed and stopped runs don't block, so a new episode is still investigated. The whole start decision runs under one lock, so two flaps arriving together cannot both start or both skip.
• No approvals table: the decision (who, approved, comment) lives in graph state and in Langfuse.
Problems hit and fixes
Problem
Cause
Fix
API refused to start
APPROVAL_TOKEN not yet in .env
Generated a token; the startup check worked as designed
tail: cannot open 'logs/api.log'
The logs/ folder did not exist, so tee could not create the file
mkdir -p logs (logs/ is git-ignored)
Log lines lost across a restart
Ctrl+C also stops tee; restarting without -a overwrote the file
tee -a logs/api.log
A kubectl get pods -w started with ! kept running in the background
A watch never exits
Run watches in a separate terminal; use plain kubectl get with !
Four paused runs for one PodCrashLooping incident (10:46, 10:49, 10:53, 10:59 UTC)
The alert flapped; each firing had a new startsAt, so a new thread_id
Fingerprint check above; the three later runs were rejected as duplicates
Why the alert flapped (Prometheus, 10:40-11:05 UTC)
The rule is waiting_reason == 1 with for: 1m. Each container restart (restart count 6, 7, 8 at 10:46:45, 10:51:45, 10:56:45) cleared CrashLoopBackOff for 45-75 s, so the alert resolved; when it came back, the 1-minute for: timer started again. Prometheus (up since 2026-12-05) and kube-state-metrics did not restart
keep_firing_for: 5m on all four rules (applied; Prometheus reports 300 s). The longest gap between firings was about 2.5 min
Results
Tests: 15 -> 46 passing, about 3 s, no model calls.
Live runs from crashloop-01: approve (200, then 409 on a second approve), reject (escalated with the reason), and the restart test: a run paused at approval, uvicorn stopped and started as a new process (PID 751601 -> 772647), the run still awaiting_approval, approved, finished. Resume took 23-25 ms.
Live flap check, no model calls: an alert with the flapping fingerprint and a new startsAt was skipped with "open run 58b887a579b5bf40-2026-12-07T10:46:14.425Z"; the rejected runs for that fingerprint did not block.
Findings for later: the category once came back config instead of crashloop for a missing env var; proposed commands contain <value> instead of <value> (from the model); the Phase 1 alert-rule fixes (max by, annotations.summary, group_by deployment) were documented but never applied; decide whether to restore them. Run A used 5 tool calls (grounding 0.75) where runs B and C on the same recording used 3; cause not confirmed. Thread ids contain ":" and work in URLs (curl sends %3A, FastAPI decodes it; covered by a test).
New script: scripts/prom_range.py prints a Prometheus range query as time ranges per series (read-only; used for the flap investigation).
Spend in Phase 4: about $0.04 (3 posted runs + 5 started by Alertmanager).
Hand-off to Phase 5
The API runs on the laptop and reaches Prometheus and Postgres through port-forwards. Phase 5 packages it as one image, deploys it in triage as Deployment + Service triage-agent with a read-only ClusterRole (no Secrets, no write verbs), reads config from a Kubernetes Secret, uses load_incluster_config() and in-cluster URLs, points the webhook at http://triage-agent.triage.svc:8080/alerts, and saves kubectl auth can-i output as proof. It still runs as one replica, because the running set is in process memory.
Phase 5: The agent in the cluster, read-only
Phase 5 moved the triage API from a uvicorn process on the laptop into the cluster: one image, a read-only ServiceAccount limited to the scenarios namespace, a Secret built from .env on the command line, a hardened Deployment and a Service that Alertmanager's webhook now calls. Reduced scope: no executor; a human applies approved fixes. No Python code changed. Full details: docs/phase-5-notes.md.
Done when met (2026-12-07): a real PodCrashLooping alert went Alertmanager -> triage-agent.triage.svc -> run paused at approval; the agent pod was deleted, the new pod still showed the run awaiting_approval, and it was approved through the new pod. scripts/rbac_proof.sh shows the agent cannot change anything (45 checks, all passed, docs/rbac-proof.txt).
File
Role
Dockerfile
Two stages. Build: uv image, uv sync --locked --no-install-project --no-dev on pyproject.toml + uv.lock first, then agent/ and api/. Runtime: python:3.12-slim-bookworm, user 10001, code owned by root, uvicorn with 1 worker
.dockerignore
Allowlist: everything ignored except pyproject.toml, uv.lock, agent/, api/
deploy/agent-rbac.yaml
ServiceAccount triage-agent (triage); Role + RoleBinding triage-agent-read in scenarios: pods get/list, pods/log get, events list, deployments get
deploy/agent.yaml
Deployment triage-agent + ClusterIP Service triage-agent:8080 in triage. Secrets via envFrom secretRef, other settings as plain env
deploy/kps-values.yaml
Webhook URL: WSL IP -> http://triage-agent.triage.svc:8080/alerts
scripts/rbac_proof.sh, docs/rbac-proof.txt
Read-only proof: 38 kubectl auth can-i --as checks + 7 real API calls with the pod's own token; exit 0 only if all pass. Output saved
Secret triage-agent (cluster only, never in git)
OPENAI_API_KEY, LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, APPROVAL_TOKEN, DATABASE_URL (host postgres.triage.svc)
How it was built (steps)
1.  Prep: checked the Phase 4 runs, rotated APPROVAL_TOKEN in .env (64 hex characters, written by sed without printing), checked Docker (Engine 29.10.1 in WSL).
2.  Dockerfile + .dockerignore; uv lock --check confirmed the lockfile matches.
3.  sudo docker build -t triage-agent:0.1.0 . (context 660 kB); checked the image: uid 10001, no .env, /app read-only, dependencies import. Imported into k3s with sudo docker save --platform linux/amd64 triage-agent:0.1.0 | sudo k3s ctr images import -; Docker stopped to free RAM.
4.  RBAC: server dry run, apply, kubectl auth can-i --list as the ServiceAccount.
5.  Secret from .env in a subshell; kubectl describe secret showed 5 keys and their sizes only.
6.  Deployment + Service: compared every non-secret setting with .env without printing values, server dry run, apply, rollout status; startup log "ready: Postgres checkpointer set up"; 128Mi at rest; the pod read a run the laptop had stored.
7.  RBAC proof script, saved to docs/rbac-proof.txt.
8.  Webhook: compared live Helm values with the file (only the URL differed), helm upgrade pinned to chart 93.11.0 (revision 10), stopped the laptop uvicorn, confirmed Alertmanager reloaded the new URL, sent a free test alert with amtool.
9.  End to end: broke crashloop-01, run paused, agent pod deleted, run still waiting in the new pod, approved; scenario deleted; checked no run was left open.
Design decisions
• Dependencies layer before the code: a code change rebuilds in seconds; the 91-package layer stays cached. --locked fails the build if uv.lock is out of date, so the image has exactly the tested versions. --no-dev keeps pytest and ruff out.
• Two stages, both Debian bookworm with Python 3.12: no uv or cache in the runtime image, and compiled wheels (psycopg-binary, pydantic-core) match its C library.
• Numeric USER 10001: Kubernetes runAsNonRoot can only verify a numeric user. Code owned by root, so the app cannot change it.
• .dockerignore as an allowlist: .env, logs/, recordings/, .git and any file added later stay out by default.
• Tag 0.1.0 with imagePullPolicy: Never and no registry: the image lives only in k3s containerd; :latest would default to pull Always and try Docker Hub.
• sudo docker instead of adding the user to the docker group, because that group is root-equivalent.
• Namespaced Role in scenarios (not the ClusterRole from the plan), bound to a ServiceAccount in triage: the API server enforces the same namespace limit as ALLOWED_NAMESPACES (defence in depth). The agent cannot read triage (Postgres, its own Secret) or monitoring.
• RBAC rules taken from the tools' actual API calls: the plan's services, configmaps, replicasets and watch were unused and left out. No Secrets, exec, portforward, eviction or write verbs.
• Secret created with kubectl create secret --from-env-file=<(printf ...) from .env in a subshell: values never printed, never on disk, not in the process list. Only real secrets in the Secret; settings stay as plain env in the Deployment, reviewable in git.
• 1 replica with strategy Recreate: the running set and the start lock live in the process, so two pods even during a rollout would mean duplicate runs. Cost: 10-20 s downtime per rollout; Alertmanager retries.
• automountServiceAccountToken: true on purpose, with a comment: agent/k8s.py loads in-cluster config at import, so the pod cannot start without the token.
• readOnlyRootFilesystem with a 64Mi /tmp emptyDir and HOME=/tmp; allowPrivilegeEscalation false; all capabilities dropped; seccomp RuntimeDefault.
• Probes on /healthz: startup up to 60 s (imports, pool, setup()), readiness, and a generous liveness (3 x 20 s) because a restart kills runs mid-gather.
• Memory 256Mi request / 384Mi limit, CPU request 50m, no CPU limit: the memory limit protects the 8 GB node; a CPU limit would only slow runs down.
• Webhook to the Service DNS name, which survives wsl --shutdown (the WSL IP did not). helm upgrade pinned to the installed chart version and run only after comparing live values with the file.
• The RBAC proof uses two independent checks: the policy (auth can-i as the ServiceAccount) and the real credential (API calls with the pod's token). Write attempts use dry_run=All on names that do not exist, so even a wrong RBAC rule could not change anything; a correct one answers 403 before the object is looked up.
Problems hit and fixes
Problem
Cause
Fix
permission denied on /var/run/docker.sock
User not in the docker group
sudo docker (kept out of the group on purpose)
Full app import in a plain docker run failed: ConfigException "Service host/port is not set", then "Invalid kube-config file"
agent/k8s.py needs in-cluster config or a kubeconfig; a plain container has neither
Expected outside a pod; checked the dependencies without agent.k8s; the pod loads in-cluster config
LANGFUSE_BASE_URL differed from the Deployment's EU value
The Langfuse project is in the US region; .env's LANGFUSE_HOST was a stale EU value (SDK v5 reads BASE_URL)
Deployment uses https://us.cloud.langfuse.com for both; found by a check that compares without printing values
curl to the port-forward failed
Port-forward not running in WSL (a Windows one is not reachable from WSL)
Run port-forwards in a WSL terminal
"kube<all>system" in the RBAC proof
The label code replaced the first "-" in any namespace name
Label set only when the namespace is exactly "-"
kubectl create --raw to Alertmanager returned UnsupportedMediaType
kubectl does not send Content-Type: application/json
amtool alert add inside the Alertmanager pod
Alertmanager's status API showed url: <secret>
Alertmanager masks webhook URLs
Read the operator's alertmanager-...-generated Secret and the "Completed loading of configuration file" log line
Laptop :8080 still answered after "stopping" uvicorn
The laptop uvicorn from earlier was still running
kill its uv run PID; the pod's uvicorn also shows in ps (/app/.venv/...) and must be left alone
Approve after the pod delete: "Empty reply", then "Failed to connect"
A port-forward to a Service attaches to one pod and dies with it
Start a new port-forward after any pod restart
DeploymentReplicasUnavailable started no run
"open run e4d6cfd767765367-2026-12-07T10:43:14.425Z": a third Phase 4 run, still awaiting approval, that the prep step missed
Rejected it; a read-only script in the pod listed all 11 stored threads: none open
Results
Tests: 46 passing (no Python code changed). RBAC proof: 45/45. Image 545 MB on disk, 95.9 MB compressed. Pod memory at rest 128Mi of 384Mi.
Free path test: a synthetic alert (namespace phase5-test) went Alertmanager -> pod in 9.9 s and escalated before any model call.
Live run: 40f6fd853ceb5041-2026-12-07T15:14:14.425Z, PodCrashLooping, category crashloop, confidence 0.95, grounding 0.8, 5 tool calls, correct cause (DATABASE_URL missing). Survived the pod delete (f9pf2 -> hftx4), approved.
Findings for later: an awaiting_approval run with no timeout blocked its fingerprint for 4.5 hours (seen live); DeploymentReplicasUnavailable has the same fingerprint on every rerun of a scenario (its pod label is the kube-state-metrics pod), so the Phase 7 runner must close each DRU run; this run used 5 tool calls (dev-set max 4, cap 8); proposed commands still contain <value>.
Known limits added: Secrets not encrypted at rest (k3s default), no NetworkPolicy, manual image rebuilds, 10-20 s downtime per rollout.
Spend in Phase 5: 1 model run, about $0.005 (about $4.85 left, estimate).
Hand-off to Phase 7
The agent runs in the cluster and cannot change anything. Phase 7 measures it: 12 scenarios (the four -01 scenarios plus two new variants of each type, each a different root cause), answer keys written before any run, an eval runner, a no-tools baseline and an LLM judge. Decided so far (2026-12-07): runs in-process on the laptop on the real alerts, with the webhook silenced for scenarios during eval; each scenario broken once and run 3 times on the same alert; 36 baseline runs separately (same alert, model, diagnose prompt and schema, no tools); judge gpt-4.1, blind and shuffled, rubric shown to the user before any run; 10 runs labelled to check the judge (as run: a second-model review, see Phase 7); expected.yaml frozen at the first run. Before the first run: a guard fix (a proposed action whose commands were all dropped becomes kind none, so it escalates).
Phase 7: Evaluation
Phase 7 measured the agent on 12 scenarios (3 variants x 4 failure types) on the real alerts, 3 runs each, against a no-tools baseline from the same alert. A blind gpt-4.1 judge graded every diagnosis with a rubric frozen before the first run. The judge was then checked against a second-model review (Claude) on 10 borderline runs and on all 36 agent runs; there is no human check of the judge. Full details: docs/phase-7-notes.md.
Done when met (2026-12-08): 84 runs (36 agent, 36 baseline, 12 best guess) and 84 judgments, 0 errors; tables and CSV generated by eval/report.py.
Results
Agent: 34/36 correct by the judge (pre-registered), 31/36 by the second-model review, 0 wrong either way; category right 33/36; outcome as expected 36/36 (config-03 escalated 3/3 as "no safe fix"); median 16.0 s to diagnosis; 3.9 tool calls on average; $0.005 per run.
Baseline (same model, prompt, schema and alert, no tools): 0/36 correct, answered unknown 36/36. Best-guess side check: 0/12 correct, 12/12 partly correct, category right 9/12.
Per-scenario consistency (agent, correct out of 3): judge 10 scenarios 3/3 and 2 scenarios 2/3; second-model review 9 at 3/3, 2 at 2/3, 1 at 0/3 (readiness-02).
Dev set (-01) vs new variants (-02/-03): judge 12/12 vs 22/24; second-model review 11/12 vs 20/24.
Judge vs second-model review: 6/10 exact and 7/10 binary on 10 runs chosen as borderline; 31/36 exact and binary on all 36 agent runs. The review labelled the 6 overlapping runs the same way twice.
Judge weaknesses: lenient on hedges and framing (in 4 of 5 disagreements the judge was more lenient); inconsistent at temperature 0 (crashloop-02 r1, r2 and r3 state nearly the same cause; r1 and r2 correct, r3 partly correct).
Agent failure pattern: misses are about framing, not facts. readiness-02: never says nginx listens on 80 (only "nothing on 8080"); oom-02 r3: "needs more memory than its limit" for a leak; readiness-01 r1: hedges with an alternative that changes the fix.
Design decisions
• Real alerts with an Alertmanager silence on scenarios (24 h expiry, expired by hand after the run), agent in-process: real labels and timing, no duplicate paid runs in the pod; the runner refuses to start without the silence.
• Break each scenario once, run the agent 3 times on the same alert: measures model variance, not cluster timing.
• Baseline = the agent's diagnose step with no evidence: the tools are the only difference. Best guess as a side check only.
• Answer key and rubric frozen before the first run (pre-registration); judge blind and shuffled with a recorded seed; outcome scored in code.
• Judge check on borderline runs first, then on all 36 agent runs for an unbiased agreement number; every judge-check file carries labeller: second-model review (Claude).
• All tables generated by eval/report.py from the raw files.
Problems hit and fixes
Problem
Cause
Fix
Guard gap found while designing config-03: a fix whose commands were all dropped as unsafe still asked for approval
The guard dropped every unsafe command but kept the action kind
Guard fix: all commands dropped -> kind none -> "no safe fix" escalation (2 unit tests). Not triggered in the eval: in all 3 config-03 runs the model itself proposed kind none with no commands, and no run had a command dropped
DeploymentReplicasUnavailable had the kube-state-metrics pod label and one fingerprint for every rerun
Phase 1 max by fix missing from the live rule
Re-applied max by (namespace, deployment); live == file
crashloop-03's alert took ~5 min
A fast-crashing container is rarely scraped while waiting in CrashLoopBackOff
Restored max_over_time[3m] makes it fire; runner waits up to 600 s
Long commands moved to the background
! commands time out after 120 s
Long jobs in a separate WSL terminal with tee
tee: No such file or directory
eval/results did not exist yet
mkdir -p first
Dry run used the previous attempt's alert for a deleted pod
30 s clock-skew margin in the stale-alert filter
Margin removed; preflight fails loudly; stdout line-buffered
Judge-check labels first recorded as the user's own
Later clarified: they came from a second-model review (Claude)
Renamed to secondmodel-*, labeller field in every file, wording fixed
Known limits
No human check of the judge (second model only, and Claude also helped write the rubric and scenarios); small n (12 x 3, one day); 4 of 12 scenarios are the dev set; judge lenient and inconsistent, so 34/36 is an upper bound. The eval ran in-process on the laptop at commit 585033d (includes the guard fix); the pod ran image 0.1.0 at the time but received no eval alerts (silence), and was rebuilt as 0.1.1 afterwards (see below).
Tests: 46 -> 66. Spend in Phase 7: about $0.53 (dry run $0.036, full run $0.49); about $4.30 left (estimate).
README and image 0.1.1 (2026-12-08)
README written: headline results, architecture and graph diagrams, safety design, eval method and results, failure analysis, RBAC proof (re-run: all passed), two example traces from the eval, setup checked against the live machine.
Image 0.1.1 = 0.1.0 + the Phase 7 guard fix: git showed agent/guards.py (5 lines) as the only change to the image's contents since 0.1.0, dependencies unchanged. Built (dependency layer cached), guard line and uid 10001 checked inside the image, imported into k3s next to 0.1.0 (kept for rollback). kubectl diff showed only the image line (generation 1: no drift since Phase 5), rolled out with Recreate; new pod Ready, 0 restarts, /healthz ok, guard line present. End-to-end test: an amtool alert in phase5-test reached the new pod (POST /alerts 200) and escalated 0.37 s later before any model call; the pod sees 12 stored threads (the 11 from before the rollout plus the test; 3 approved, 9 escalated, none open). No model calls, $0.
Image 0.1.2 (2026-12-08)
Guard: any fix kind with no runnable command left now escalates, with two reasons kept apart ("no safe fix to propose: all proposed commands blocked by the sanitizer" / "...: no runnable command proposed"); the model choosing kind none keeps the plain "no safe fix to propose". describe_pod: lists each container's declared ports (name, containerPort, protocol); an empty list means none declared. readiness-02 declares none, so its result would not change; prompt and scenario deliberately not changed, no re-run.
Read-only check first: 0 of the 33 Phase 7 runs that reached approval had zero commands, so no Phase 7 outcome would change. The eval ran in-process at commit 585033d (meta.jsonl; no code change before 7b9f421); eval/run_eval.py now records git and git_dirty per run and per stage.
Tests 66 -> 70 (guards +2, tools +1, eval runner +1). Built (dependency layer cached), both changes and uid 10001 checked in the image, imported next to 0.1.0/0.1.1; kubectl diff = generation + image only; rolled out; new pod Ready, 0 restarts, /healthz ok, both changes present in /app. Test alert in phase5-test escalated 0.17 s after arriving, no model call; 13 stored threads (3 approved, 10 escalated, none open). $0.
Docs and runbook (2026-12-08)
README gained a "How it was built" section (one row per phase) and a link to docs/RUNBOOK.md, a new operations runbook: session start and the open-runs check, approve/reject, the free end-to-end test, laptop runs, the eval and judge check, image rollout and rollback, Secret, RBAC, alerting, troubleshooting.
Corrections to Phases 1-3 (checked 2026-12-08)
The Phase 1-3 sections above describe the plan as written at the time. Checked read-only against the live cluster on 2026-12-08 (Helm values, Alertmanager's /api/v2/status, kubectl diff on the rules, the recordings folder). In every case the repo files (deploy/kps-values.yaml, deploy/alert-rules.yaml) match the live config; only the notes were wrong. Details and commands: docs/build-notes-corrections.md.
Section above
What it says
What is true (live)
kps-values table: routes: [] and the 'null' receiver
routes: [] neutralizes the chart's Watchdog route
routes was never set. The chart adds a sub-route sending Watchdog to "null", and that receiver must exist or the config is invalid. The route is live but harmless: defaultRules is off, so no Watchdog alert exists
kps-values table: repeat_interval; Problems row "No alerts after changing the API code"
No value; suggests 5m during development
repeat_interval: 4h; 5m was never set. Since Phase 4 a repeat of an alert that already has a run is skipped ("already stored"), so a short repeat_interval would only add webhook traffic. For a fresh alert: delete the scenario, wait until its alert resolves (keep_firing_for: 5m), re-apply; the new startsAt gives a new thread id
kps-values table: group_by; Recording lessons "Different deployments' alerts batched together"
One payload per incident; deployment in group_by planned
group_by: [alertname, namespace, pod]; deployment never added (decision 2026-12-08: document only). With max by, DeploymentReplicasUnavailable alerts have no pod label, so all of them in one namespace share a group: a second one arrives up to group_interval (1m) later in the same payload. Only a delay: POST /alerts handles each alert in a payload separately, and dedupe is per alert fingerprint, never per group
kps-values table (missing)
Nothing about inhibit_rules
The chart's four severity-based inhibit_rules are live. They don't affect the lab: our rules set no severity label, and no InfoInhibitor alert exists
alert-rules: the rule descriptions and table
PodCrashLooping as max_over_time(...[3m]) and DeploymentReplicasUnavailable with max by, from Phase 1; no keep_firing_for
Neither was applied in Phase 1 (until then: waiting_reason == 1 and a plain available < spec comparison). Both were applied in Phase 7 step 2 (2026-12-07): PodCrashLooping max_over_time(kube_pod_container_status_waiting_reason{namespace="scenarios",reason="CrashLoopBackOff"}[3m]) >= 1, for 1m; DeploymentReplicasUnavailable max by (namespace, deployment) (available) < max by (namespace, deployment) (spec), for 2m. All four rules have keep_firing_for: 5m (added in Phase 4: an alert keeps firing 5 min after the condition clears, so a brief gap doesn't resolve and re-fire it). live == file (kubectl diff exit 0)
Recording lessons: DRU pod label and PodCrashLooping rows
Fixes listed as if applied in Phase 1
max by (namespace, deployment): applied in Phase 7 step 2 (2026-12-07). max_over_time(...[3m]) >= 1: applied in Phase 7 step 2; keep_firing_for: 5m since Phase 4
api/main.py and recordings: alerts[] bullet
Each alert has annotations.summary
No rule has annotations, and none of the 38 recordings has a summary. alerts[] carries labels, startsAt and fingerprint; the agent works from the labels
Intro step 6, api/main.py, Final recordings
The API saves every payload; the recordings are the 7 named files
recordings/ holds 38 committed files: the 7 named ones (used for replays) plus 31 raw <Alertname>-<status>-<epoch>.json payloads from the recording sessions. Since Phase 4 the API records payloads only with RECORD_ALERTS=1; the in-cluster agent runs with RECORD_ALERTS=0
Postgres paragraph (Phase 2)
Postgres will hold the run state and approvals in Phase 4
It holds the run state (LangGraph's checkpoint tables); the approval decision lives in that state, so there is no approvals table