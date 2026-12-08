"""Phase 7 step 9: hand check of the LLM judge. Two sets of runs:

  borderline  10 chosen runs (SELECTED), ids H01..H10, files handcheck*.{md,json,yaml}
  agent       all 36 agent runs, ids A01..A36, files humanlabel-agent*.{md,json,yaml}

  uv run python -m eval.handcheck make  --out eval/results/phase7 [--set agent]   # writes <stem>.md + <stem>-labels.yaml
  (the user fills <stem>-labels.yaml, reading only <stem>.md and eval/rubric.md)
  uv run python -m eval.handcheck score --out eval/results/phase7 [--set agent]   # agreement judge vs user

Blind: <stem>.md shows exactly what the judge saw (answer key, alert fields, diagnosis root cause and quotes),
in a shuffled order under neutral ids. Which run each id is, and the judge's label, are in <stem>-key.json:
do not open it before labelling. An existing labels file is never overwritten.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from eval.alerts import load_expected
from eval.judge import build_judge_input, shuffled
from eval.run_eval import read_jsonl

# Chosen on purpose, not at random (a random 10 would be ~all clear-cut: agent 34/36 correct, baseline 36/36
# wrong, best guess 12/12 partly_correct). Mix: 6 agent, 2 baseline, 2 best guess; judge labels 4 correct,
# 4 partly_correct, 2 wrong. Most are the borderline cases where a judge is most likely to disagree with a human.
SELECTED = [
    "agent:readiness-02:r2",      # judge partly_correct: names 8080, not that nginx listens on 80
    "agent:crashloop-02:r3",      # judge partly_correct: names the missing file; why not correct?
    "agent:oom-02:r3",            # judge correct, but reads like "limit too small" for a leak
    "agent:readiness-01:r1",      # judge correct, but the root cause line is vague
    "agent:readiness-03:r2",      # judge correct, but hedges "times out or is refused" (the distractor)
    "agent:oom-03:r1",            # judge correct: right container (sidecar) and 32Mi; anchor
    "baseline:oom-03:r1",         # judge wrong: the baseline gets log-shipper from the alert label
    "baseline:crashloop-01:r1",   # judge wrong: anchor for the no-evidence baseline
    "bestguess:oom-02:r1",        # judge partly_correct: a plausible guess without a specific fact
    "bestguess:config-03:r1",     # judge partly_correct: a guess about a missing Secret?
]
SEED = 9
LABELS = ("correct", "partly_correct", "wrong")
# set name -> (file stem, id prefix, seed, how to pick the run ids)
SETS = {
    "borderline": ("handcheck", "H", SEED, lambda runs: list(SELECTED)),
    "agent": ("humanlabel-agent", "A", 36, lambda runs: sorted(r for r in runs if r.startswith("agent:"))),
}


def load(out: Path) -> tuple[dict, dict]:
    runs = {r["run_id"]: r for r in read_jsonl(out / "runs.jsonl")}
    judged = {j["run_id"]: j for j in read_jsonl(out / "judgments.jsonl")}
    return runs, judged


def make(out: Path, set_name: str = "borderline") -> None:
    stem, prefix, seed, pick = SETS[set_name]
    runs, judged = load(out)
    expected = load_expected()
    selected = pick(runs)
    missing = [r for r in selected if r not in runs or r not in judged]
    if missing:
        sys.exit(f"ABORT: not in runs/judgments: {missing}")
    order = shuffled(selected, seed)
    key, lines, labels = {}, [], {}
    lines += ["# Hand check: label each case with the rules in eval/rubric.md", "",
              "Each case shows exactly what the judge saw. Write your label (correct | partly_correct | wrong)",
              f"into {stem}-labels.yaml, with a short note. Do not open {stem}-key.json until you are done.", ""]
    for i, run_id in enumerate(order, 1):
        cid = f"{prefix}{i:02d}"
        r = runs[run_id]
        shown = json.loads(build_judge_input(expected[r["scenario"]], r["alert_seen"], r["diagnosis"] or {}))
        key[cid] = {"run_id": run_id, "judge_label": judged[run_id]["label"], "judge_reason": judged[run_id]["reason"]}
        labels[cid] = {"label": None, "note": None}
        lines += [f"## {cid}", "",
                  f"**Answer key:** {shown['answer_key']['root_cause']}  ",
                  f"**Key evidence:** {', '.join(shown['answer_key']['key_evidence'])}", "",
                  f"**Alert:** `{json.dumps(shown['alert'])}`", "",
                  f"**Diagnosis root cause:** {shown['diagnosis']['root_cause'] or '(none)'}", "",
                  "**Evidence quotes:**"]
        quotes = shown["diagnosis"]["evidence_quotes"]
        lines += [f"- `{' '.join(q.split())}`" for q in quotes] or ["- (none)"]
        lines += [""]
    (out / f"{stem}.md").write_text("\n".join(lines))
    (out / f"{stem}-key.json").write_text(json.dumps(key, indent=2))
    labels_path = out / f"{stem}-labels.yaml"
    if labels_path.exists():
        print(f"kept existing {labels_path.name} (not overwritten)")
    else:
        labels_path.write_text("# label: correct | partly_correct | wrong\n" + yaml.safe_dump(labels, sort_keys=True))
    print(f"wrote {stem}.md ({len(order)} cases), {stem}-key.json, labels file: "
          f"{labels_path.relative_to(out.parents[2])}")


def agreement(user: dict, key: dict) -> dict:
    """Exact (3 labels) and binary (correct vs not) agreement; list of disagreements."""
    rows = []
    for cid in sorted(key):
        u = (user.get(cid) or {}).get("label")
        if u not in LABELS:
            raise ValueError(f"{cid}: label must be one of {LABELS}, got {u!r}")
        rows.append((cid, u, key[cid]["judge_label"]))
    n = len(rows)
    exact = sum(u == j for _, u, j in rows)
    binary = sum((u == "correct") == (j == "correct") for _, u, j in rows)
    return {"n": n, "exact": exact, "binary": binary,
            "user_counts": {lab: sum(u == lab for _, u, _ in rows) for lab in LABELS},
            "judge_counts": {lab: sum(j == lab for _, _, j in rows) for lab in LABELS},
            "disagreements": [{"case": c, "user": u, "judge": j, "run_id": key[c]["run_id"],
                               "judge_reason": key[c]["judge_reason"]} for c, u, j in rows if u != j]}


def score(out: Path, set_name: str = "borderline") -> None:
    stem = SETS[set_name][0]
    user = yaml.safe_load((out / f"{stem}-labels.yaml").read_text()) or {}
    key = json.loads((out / f"{stem}-key.json").read_text())
    res = agreement(user, key)
    (out / f"{stem}-result.json").write_text(json.dumps(res, indent=2))
    print(f"your labels:  {res['user_counts']}")
    print(f"judge labels: {res['judge_counts']}")
    print(f"exact agreement:  {res['exact']}/{res['n']}  (correct / partly_correct / wrong)")
    print(f"binary agreement: {res['binary']}/{res['n']}  (correct vs not correct)")
    for d in res["disagreements"]:
        print(f"  {d['case']} {d['run_id']}: you={d['user']} judge={d['judge']} | {d['judge_reason']}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=["make", "score"])
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--set", dest="set_name", choices=sorted(SETS), default="borderline")
    args = p.parse_args()
    out = args.out.resolve()
    make(out, args.set_name) if args.action == "make" else score(out, args.set_name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
