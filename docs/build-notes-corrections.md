# Build-notes corrections (2026-12-08)

> **Status: APPLIED (2026-12-08, commit `0f0682c`).** The master doc had stopped at the Phase 4 hand-off, so more
> than Part B was missing. Phases 4, 5 and 7 and the image sections were appended to the master. A1-A8, plus the earlier
> repo-only fixes (keep_firing_for, the rule correction, no approvals table), were appended as one table, "Corrections
> to Phases 1-3 (checked 2026-12-08)", instead of being edited inline. The master was then re-exported to
> `docs/build-notes.md`. Line numbers below refer to the old export (`2b2ea76`). This file is kept as the evidence
> (commands and live values) behind that table.

`docs/build-notes.md` is an export of the master build-notes doc. These corrections are for the master; after
applying them, re-export. Line numbers refer to `docs/build-notes.md` at commit `2b2ea76`.

Everything below was checked read-only on 2026-12-08. Live = what the cluster runs, not what the notes or the
repo files say. In every case below the repo files (`deploy/kps-values.yaml`, `deploy/alert-rules.yaml`) match the
live config; the mismatches are only in the notes.

## A. Mismatches between the notes and the live config

### A1. `routes: []` was never set; the chart's Watchdog route is live

- **Section:** Phase 1 > "deploy/kps-values.yaml: the monitoring stack", table row "routes: [] and the 'null' receiver"
  (lines 62-64).
- **Says now:** `routes: []` and the `'null'` receiver "neutralize the chart's default Watchdog route".
- **Live:** the Helm values have no `routes` key at all, so the chart's default sub-route is merged in and active:
  `routes: - receiver: "null", matchers: [alertname="Watchdog"]`. The `'null'` receiver exists, so the config is
  valid. Effect: a `Watchdog` alert would go to `"null"`; with `defaultRules.create: false` no Watchdog alert exists,
  so nothing is routed there in practice.
- **Shown by:**
  - `helm get values kps -n monitoring -o yaml` (no `routes`)
  - `kubectl get --raw '/api/v1/namespaces/monitoring/services/kps-kube-prometheus-stack-alertmanager:9093/proxy/api/v2/status' | python3 -c "import json,sys; print(json.load(sys.stdin)['config']['original'])"` (the merged config Alertmanager runs: `routes` with the Watchdog -> `"null"` entry)
- **Suggested text:** "The 'null' receiver: the chart adds a sub-route sending `Watchdog` to `"null"`, and that
  receiver must exist or the config is invalid. Our values do not override `routes`, so this route is live; it is
  harmless because `defaultRules` is off and no Watchdog alert exists."

### A2. `repeat_interval` has no value in the notes; live is 4h, not the 5m suggested for development

- **Section:** same table, row "repeat_interval" (lines 59-61), and Phase 1 > "Problems hit and fixes", row "No
  alerts after changing the API code" (lines 135-138: "use repeat_interval: 5m during development").
- **Says now:** the row has no value; the problems row suggests `5m` during development.
- **Live:** `repeat_interval: 4h` (Helm values, `deploy/kps-values.yaml` and the running config). 5m was never set.
- **Shown by:** `helm get values kps -n monitoring -o yaml`; the `/api/v2/status` command in A1.
- **Suggested text:** "repeat_interval: 4h. Since Phase 4 a repeat of an alert that already has a run is skipped by
  the API ('already stored'), so a short repeat_interval would only add webhook traffic. To get a fresh alert during
  development, delete the scenario, wait until its alert has resolved (keep_firing_for: 5m), then re-apply it: the
  new alert gets a new startsAt, so a new thread id."

### A3. `group_by` has no `deployment` (documentation only, no config change)

- **Sections:** the table row "group_by: [alertname, namespace, pod]" (lines 50-52: "One notification per alert type
  per pod / Each incident arrives as its own payload"), and Phase 1 > "Recording lessons", row "Different deployments'
  alerts batched together" (lines 165-167, "Planned: group_by: [alertname, namespace, pod, deployment]").
- **Says now:** each incident arrives as its own payload; `deployment` in `group_by` is planned.
- **Live:** `group_by: [alertname, namespace, pod]`; `deployment` was never added. Since Phase 7 the
  DeploymentReplicasUnavailable rule uses `max by (namespace, deployment)`, so its alerts carry no `pod` label: all
  DRU alerts in one namespace share one Alertmanager group. A second deployment's DRU alert then arrives with that
  group's next update (`group_interval`, 1m) instead of after `group_wait` (10s), in the same payload as the first.
- **Why this is only a delay, not a correctness problem:** `POST /alerts` handles every alert in a payload
  separately (`api/main.py`, the `for alert in payload.get("alerts", [])` loop, lines 97-106): each firing alert
  starts or skips its own run, keyed by that alert's own fingerprint and startsAt. Deduplication (`already running`,
  `already stored`, `open run <thread_id>`) is per alert fingerprint, never per Alertmanager group. So the missing
  `deployment` affects only batching delay (up to `group_interval`), not deduplication and not which runs start.
- **Decision (user, 2026-12-08):** document only; no `helm upgrade`.
- **Shown by:** `helm get values kps -n monitoring -o yaml`; the `/api/v2/status` command in A1; `kubectl diff -f
  deploy/alert-rules.yaml` (exit 0: the `max by` rule is live); `api/main.py:97-106`.

### A4. Chart-default `inhibit_rules` are live and not mentioned

- **Section:** none (missing). Belongs in the kps-values table.
- **Live:** four inhibit rules from the chart's defaults: `severity="critical"` inhibits `warning|info`;
  `severity="warning"` inhibits `info` (both with `equal: [namespace, alertname]`); `alertname="InfoInhibitor"`
  inhibits `severity="info"` (`equal: [namespace]`); and one with only a target matcher `alertname="InfoInhibitor"`.
- **Effect on the lab:** none. The four lab rules set no `labels` (so no `severity`), and with `defaultRules` off
  there is no `InfoInhibitor` alert, so these rules can neither inhibit nor be inhibited by the lab's alerts.
- **Shown by:** the `/api/v2/status` command in A1 (`inhibit_rules`); `kubectl diff -f deploy/alert-rules.yaml`
  exit 0 plus the file, whose rules have no `labels` or `annotations`.
- **Suggested text:** "inhibit_rules: the chart's four severity-based defaults are live. They don't affect the lab:
  our rules set no severity label."

### A5. The rule table and the 2026-12-07 correction are out of date: `max_over_time` and `max by` are live

- **Section:** Phase 1 > "deploy/alert-rules.yaml: the four alerts": the correction paragraph (line 71) and the
  rule table rows PodCrashLooping and DeploymentReplicasUnavailable (lines 75-77 and 84-86).
- **Says now:** the `max_over_time` and `max by` rules "were never in the applied file"; the table shows
  `kube_pod_container_status_waiting_reason{reason="CrashLoopBackOff"} == 1` and
  `kube_deployment_status_replicas_available < kube_deployment_spec_replicas`.
- **Live (applied 2026-12-07, Phase 7 step 2; identical to `deploy/alert-rules.yaml`):**
  - PodCrashLooping: `max_over_time(kube_pod_container_status_waiting_reason{namespace="scenarios",reason="CrashLoopBackOff"}[3m]) >= 1`, `for: 1m`, `keep_firing_for: 5m`
  - DeploymentReplicasUnavailable: `max by (namespace, deployment) (kube_deployment_status_replicas_available{namespace="scenarios"}) < max by (namespace, deployment) (kube_deployment_spec_replicas{namespace="scenarios"})`, `for: 2m`, `keep_firing_for: 5m`
  - PodOOMKilled and ContainerConfigError: as in the table (`== 1`, `for: 30s`), plus `keep_firing_for: 5m`
- **Shown by:** `kubectl diff -f deploy/alert-rules.yaml; echo "diff exit=$?"` -> `diff exit=0` (live == file).
- **Suggested text for line 71:** "Correction (2026-12-07): the max_over_time and max by rules planned in Phase 1
  were not applied until Phase 7 step 2 (2026-12-07). They are live now; the table shows the rules as they run."

### A6. "Planned ... not applied" in Recording lessons: both are applied now

- **Section:** Phase 1 > "Recording lessons", rows "DeploymentReplicasUnavailable carried pod=kps-kube-state-metrics-..."
  (lines 159-161) and "PodCrashLooping didn't fire for crashloop-01" (lines 162-164).
- **Says now:** "Planned: max by ... Not in the applied rule (checked 2026-12-07)"; "Planned: max_over_time(...[3m])
  >= 1, but never applied ...".
- **Live:** both applied (see A5). The DRU alert no longer carries the kube-state-metrics `pod` label.
- **Shown by:** as A5.
- **Suggested text (fix column):** "max by (namespace, deployment) (...): applied in Phase 7 step 2 (2026-12-07)" and
  "max_over_time(...[3m]) >= 1: applied in Phase 7 step 2 (2026-12-07); keep_firing_for: 5m since Phase 4".

### A7. `annotations.summary` never existed

- **Section:** Phase 1 > "api/main.py and recordings/", the bullet "alerts[]: one entry per alert, with labels,
  annotations.summary, startsAt and fingerprint" (line 120). (Line 71 also mentions it; covered by A5.)
- **Says now:** each alert has `annotations.summary`.
- **Live:** no rule has `annotations`, and none of the 38 recordings contains a `summary`.
- **Shown by:** `kubectl diff -f deploy/alert-rules.yaml` (exit 0; the file has no `annotations`);
  `grep -l '"summary"' recordings/*.json | wc -l` -> `0`.
- **Suggested text:** "alerts[]: one entry per alert, with labels, startsAt and fingerprint. (The rules set no
  annotations, so there is no summary; the agent works from the labels.)"

### A8. Recordings: 31 raw files undocumented; the API only records with `RECORD_ALERTS=1` since Phase 4

- **Sections:** Phase 1 intro step 6 (line 12: "The API saves the payload as a JSON file in recordings/");
  "api/main.py and recordings/" (line 115, POST /alerts "writes each payload to its own file"); "Final recordings"
  (line 169: 7 files).
- **Says now:** the API saves every payload; the recordings are the 7 named files.
- **Live:** `recordings/` holds 38 files, all committed: the 7 named ones plus 31 raw
  `<Alertname>-<status>-<epoch>.json` payloads from Phase 1 recording sessions. Since Phase 4, `POST /alerts` saves
  a payload only when `RECORD_ALERTS=1` (`api/main.py:93`); the in-cluster agent runs with `RECORD_ALERTS=0`
  (`deploy/agent.yaml`; its root filesystem is read-only anyway).
- **Shown by:** `ls recordings | wc -l` -> `38`; `git ls-files recordings | wc -l` -> `38`; `api/main.py:93`.
- **Suggested text (after line 169):** "recordings/ also keeps the 31 raw payloads from the recording sessions
  (<Alertname>-<status>-<epoch>.json), for reference only; the 7 named files are the ones used for replays. Since
  Phase 4 the API records payloads only with RECORD_ALERTS=1."

## B. Edits already in the export, probably missing from the master

These were made directly in `docs/build-notes.md` before it was clear the file is an export. A re-export will
overwrite them, so copy them into the master first. All of them are in lines 663 to the end of the file:

```
git show 2b2ea76:docs/build-notes.md | sed -n '663,$p'
```

| Commit | Edit |
|---|---|
| `0e88b4d` | Phase 5 "Hand-off to Phase 7" (line 663): "10 runs labelled to check the judge (as run: a second-model review, see Phase 7)"; and the whole "Phase 7: Evaluation" section (from line 664) |
| `deba4dc` | Phase 7 problems table, config-03 row (lines 686-688): "Guard gap found while designing config-03 ... Not triggered in the eval: in all 3 config-03 runs the model itself proposed kind none with no commands, and no run had a command dropped" |
| `2845c4c` | Phase 7 "Known limits" (line 708): "the pod ran image 0.1.0 without the guard fix during the eval (rebuilt as 0.1.1 afterwards, see below)"; new section "README and image 0.1.1 (2026-12-08)" (lines 710-712) |
| `2b2ea76` | New section "Image 0.1.2 (2026-12-08)" (lines 713 to the end) |

From now on `docs/build-notes.md` is not edited in the repo; changes go into a corrections file like this one.
