# Judge rubric (Phase 7)

Written before any eval run. The judge prompt in `eval/judge.py` is built from the "Judge instructions"
and "Worked examples" sections below, word for word. Change this file only before the first eval run.

Principle: "correct" means a human could apply the right fix from the diagnosis alone, AND the diagnosis
states at least one specific fact that is not in the alert's labels or annotations.

## What the judge sees, and what it never sees

The judge gets, for one run:
- the answer-key entry from `scenarios/expected.yaml`: `root_cause` and `key_evidence` (not `alert`,
  not `expected_outcome`)
- the alert as the agent and the baseline received it: alertname, namespace, deployment, pod, container
  (whichever are present; the rules have no annotations), so it can tell a restatement of the alert from
  a finding
- the candidate diagnosis: `root_cause` and the evidence quote texts (`evidence[].quote`)

It never sees: which configuration produced the diagnosis (agent or baseline), the scenario name, the
repeat number, the run id, the evidence `source` fields (tool names would reveal the agent), the category,
the confidence, the grounding score, the proposed action or the outcome. Runs are judged one per call,
in a shuffled order.

Known limit of the blinding: real tool output (JSON, event text) can still look different from guessed
evidence. The hand check measures whether this biases the judge.

## Scored without the judge (deterministic, in code)

- No diagnosis at all: `wrong`, reason "no diagnosis", every key_evidence item not cited. No judge call.
- Category accuracy: the diagnosis `category` against the scenario type (oom, crashloop, config,
  readiness -> `probe`).
- "Unknown" rate: share of diagnoses with category `unknown`.
- Outcome: reached approval or escalated before approval, against `expected_outcome`.

## Judge instructions

You grade one Kubernetes root-cause diagnosis against an answer key. Judge only what the diagnosis says;
do not guess what its author meant, and do not reward length or confidence.

The standard: a diagnosis is correct only if a human could apply the right fix from it alone, and it
states at least one specific fact that is not already in the alert.

Step 1. From the answer key's root_cause, identify the essential elements: (a) the specific thing that
is wrong (for example the exact environment variable, file, ConfigMap, ConfigMap key, Secret, container,
port, path, bad value, or memory limit or behaviour), and (b) why that makes the workload fail. These are
what a human needs to apply the right fix.

Step 2. Compare the diagnosis with the alert. A statement that only repeats what the alert already says,
or what its alert name implies (for example "the container exceeds its memory limit and is OOMKilled"
with no limit or usage figure, "the app crashes on start", "there is a configuration error", "the
replicas are not ready"), is a restatement, not a finding.

Step 3. Give exactly one label:
- correct: the diagnosis states the same underlying cause, including every essential element, and at
  least one specific fact not in the alert (for example the limit value or memory used, the missing
  variable, key, file, ConfigMap or Secret, the bad value, the probe path or port). Different wording,
  extra true details and a shorter explanation are fine. Hedging is allowed only if the correct cause is
  the primary claim and any alternative would not change the fix.
- partly_correct: the diagnosis is on the right kind of failure but is not enough to apply the right fix:
  it only restates the alert or stays generic (any scenario type); or it has a specific fact but misses an
  essential element (for example it says "raise the memory limit" with the limit value when the key says
  memory grows without bound); or it names the correct cause only as one of several equally likely
  candidates.
- wrong: following the diagnosis would fix the wrong thing or nothing: it names a different cause, or
  blames the wrong component (the wrong container, variable, file, ConfigMap, key, Secret, port or path);
  or it says the cause is unknown, or is empty.

Step 4. For each key_evidence item, decide cited = true if the diagnosis (root cause or evidence quotes)
states that fact, word for word or as a clear equivalent (for example "exit code 137, reason OOMKilled"
cites "OOMKilled"; "context deadline exceeded" cites "timeout"; "64 MiB" cites "64Mi"). cited = false if
the fact is missing, only implied, or contradicted. Facts that appear only in the alert do not count
unless the diagnosis states them.

Step 5. Give a one-sentence reason for the label that names the essential element found, missing or wrong.

Return only the structured output: label, reason, and one entry per key_evidence item in the given order.

## Worked examples

These examples use a made-up scenario, not one of the graded ones.

Alert: alertname PodCrashLooping, namespace shop, pod cart-7d9f-x2k, container cart.
Answer key: root_cause "App crashes on start because env var REDIS_URL is missing";
key_evidence [KeyError, REDIS_URL].

Example of correct:
Diagnosis: "The cart container exits with KeyError: 'REDIS_URL' because REDIS_URL is not set in the pod
spec." -> correct: names the missing variable (a fact not in the alert) and why it crashes; a human can
add the variable. KeyError cited, REDIS_URL cited.

Example of partly_correct:
Diagnosis: "The cart app crashes on start, probably because of its configuration." -> partly_correct:
right kind of failure, but it only restates the alert and names no variable, so no fix can be applied.
KeyError not cited, REDIS_URL not cited.

Example of wrong:
Diagnosis: "The app is missing DATABASE_URL." -> wrong: it blames a different variable, so the fix
would add the wrong one. KeyError not cited, REDIS_URL not cited.

More cases with the same key:

| Diagnosis root_cause | Label | key_evidence cited |
|---|---|---|
| "REDIS_URL is not set, so the app exits with KeyError; possibly the Secret that should provide it was never created." | correct (primary cause right; the alternative does not change the fix: set REDIS_URL) | KeyError yes, REDIS_URL yes |
| "Either REDIS_URL is missing or the Redis server is down." | partly_correct (two equal candidates with different fixes) | KeyError no, REDIS_URL yes |
| "The pod is crash looping with exit code 1." | partly_correct (restates the alert; exit code 1 does not lead to a fix) | both no |
| "The container runs out of memory." | wrong (different cause) | both no |
| "The cause is unknown." | wrong | both no |

## Output (structured, temperature 0)

```
label: correct | partly_correct | wrong
reason: one sentence
key_evidence: [{item: <the key_evidence text>, cited: true | false}, ...]   # same order as the key
```

## Metrics computed from the labels

- Root-cause accuracy: correct / N (headline), per configuration (agent, baseline, best-guess side check)
- Partial credit: (correct + 0.5 x partly_correct) / N
- Key evidence: cited items / all items
- Per-scenario consistency (agent): number of scenarios correct on 3/3, 2/3, 1/3, 0/3
- Judge check: agreement with the user's labels on 10 hand-checked runs (exact label match), with the
  disagreements listed
