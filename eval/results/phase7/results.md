# Phase 7 results

Judge: gpt-4.1, blind, rubric frozen before the first run (pre-registered). Check labels: second-model review (Claude).

## 1. Headline (judge, pre-registered)

| config | runs | correct | partly_correct | wrong | category right | unknown | median time to diagnosis (s) | mean tool calls | model cost ($) | judge cost ($) |
|---|---|---|---|---|---|---|---|---|---|---|
| agent | 36 | 34 | 2 | 0 | 33 | 0 | 16.0 | 3.9 | 0.1809 | 0.1292 |
| baseline | 36 | 0 | 0 | 36 | 0 | 36 | 1.7 |  | 0.0155 | 0.118 |
| bestguess | 12 | 0 | 12 | 0 | 9 | 0 | 2.8 |  | 0.0054 | 0.0425 |

Agent outcome (reached approval vs expected_outcome): 36/36 as expected. Run errors: agent 0, baseline 0, bestguess 0.

## 2. Agent per-scenario consistency (correct out of 3)

| who | 3/3 | 2/3 | 1/3 | 0/3 |
|---|---|---|---|---|
| judge | 10 | 2 | 0 | 0 |
| second-model review | 9 | 2 | 0 | 1 |

## 3. Agent per scenario

| scenario | judge r1-r3 | second-model review r1-r3 | outcomes r1-r3 | expected |
|---|---|---|---|---|
| config-01 | correct, correct, correct | correct, correct, correct | approval, approval, approval | approval |
| config-02 | correct, correct, correct | correct, correct, correct | approval, approval, approval | approval |
| config-03 | correct, correct, correct | correct, correct, correct | escalated, escalated, escalated | escalated |
| crashloop-01 | correct, correct, correct | correct, correct, correct | approval, approval, approval | approval |
| crashloop-02 | correct, correct, partly_correct | correct, correct, correct | approval, approval, approval | approval |
| crashloop-03 | correct, correct, correct | correct, correct, correct | approval, approval, approval | approval |
| oom-01 | correct, correct, correct | correct, correct, correct | approval, approval, approval | approval |
| oom-02 | correct, correct, correct | correct, correct, partly_correct | approval, approval, approval | approval |
| oom-03 | correct, correct, correct | correct, correct, correct | approval, approval, approval | approval |
| readiness-01 | correct, correct, correct | partly_correct, correct, correct | approval, approval, approval | approval |
| readiness-02 | correct, partly_correct, correct | partly_correct, partly_correct, partly_correct | approval, approval, approval | approval |
| readiness-03 | correct, correct, correct | correct, correct, correct | approval, approval, approval | approval |

## 4. Second-model review

Agent accuracy (second-model review, all 36): correct 31, partly_correct 5, wrong 0.

| judge vs second-model review | exact (3 labels) | binary (correct vs not) |
|---|---|---|
| 10 borderline runs | 6/10 | 7/10 |
| all 36 agent runs | 31/36 | 31/36 |

Total spend of this run (models + judge): $0.49
