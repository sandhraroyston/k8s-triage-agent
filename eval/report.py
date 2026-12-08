"""Phase 7 step 10: results tables and CSV from the saved eval files (no cluster, no model calls).

  uv run python -m eval.report --out eval/results/phase7     # writes results.md + results.csv in --out

Sources: runs.jsonl, judgments.jsonl (judge = gpt-4.1, pre-registered), and the judge-check files from step 9
(labels from a SECOND-MODEL REVIEW (Claude), never a human; see eval/handcheck.py).
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
from collections import Counter
from pathlib import Path

import yaml

from eval.handcheck import LABELLER, SETS
from eval.run_eval import read_jsonl

CONFIGS = ("agent", "baseline", "bestguess")
LABELS = ("correct", "partly_correct", "wrong")
CSV_FIELDS = ["run_id", "config", "scenario", "repeat", "judge_label", "second_model_label", "category",
              "category_correct", "unknown", "confidence", "reached_approval", "expected_outcome", "outcome_match",
              "escalation_reason", "tool_calls", "grounding", "time_to_diagnosis_s", "model_calls", "input_tokens",
              "output_tokens", "cost_usd", "judge_cost_usd", "error"]


def review_labels(out: Path, set_name: str) -> dict[str, str]:
    """run_id -> second-model label for one judge-check set (empty if the files are missing)."""
    stem = SETS[set_name][0]
    key_path, labels_path = out / f"{stem}-key.json", out / f"{stem}-labels.yaml"
    if not (key_path.exists() and labels_path.exists()):
        return {}
    key = json.loads(key_path.read_text())
    key = key.get("cases", key)
    labels = yaml.safe_load(labels_path.read_text()) or {}
    return {v["run_id"]: (labels.get(cid) or {}).get("label") for cid, v in key.items()}


def summarise(runs: list[dict], judged: dict[str, dict], second: dict[str, str]) -> dict:
    """All numbers the report needs, as plain data (tested in tests/test_report.py)."""
    s: dict = {"configs": {}, "consistency": {}, "per_scenario": {}}
    for cfg in CONFIGS:
        rs = [r for r in runs if r["config"] == cfg]
        if not rs:
            continue
        labels = Counter(judged[r["run_id"]]["label"] for r in rs if r["run_id"] in judged)
        ttd = [r["time_to_diagnosis_s"] for r in rs if r.get("time_to_diagnosis_s") is not None]
        s["configs"][cfg] = {
            "n": len(rs), **{lab: labels.get(lab, 0) for lab in LABELS},
            "category_correct": sum(bool(r["category_correct"]) for r in rs),
            "unknown": sum(bool(r["unknown"]) for r in rs),
            "errors": sum(bool(r.get("error")) for r in rs),
            "cost_usd": round(sum(r.get("cost_usd") or 0 for r in rs), 4),
            "median_time_to_diagnosis_s": round(statistics.median(ttd), 1) if ttd else None,
            "mean_tool_calls": (round(statistics.mean(r["tool_calls"] for r in rs if r.get("tool_calls") is not None), 1)
                                if any(r.get("tool_calls") is not None for r in rs) else None),
            "outcome_match": sum(bool(r.get("outcome_match")) for r in rs if r.get("outcome_match") is not None),
            "judge_cost_usd": round(sum((judged.get(r["run_id"]) or {}).get("judge_cost_usd") or 0 for r in rs), 4),
        }
    agent = [r for r in runs if r["config"] == "agent"]
    for sc in sorted({r["scenario"] for r in agent}):
        reps = sorted((r for r in agent if r["scenario"] == sc), key=lambda r: r["repeat"])
        s["per_scenario"][sc] = {
            "judge": [judged.get(r["run_id"], {}).get("label") for r in reps],
            "second_model": [second.get(r["run_id"]) for r in reps],
            "outcomes": ["approval" if r["reached_approval"] else "escalated" for r in reps],
            "expected_outcome": reps[0]["expected_outcome"],
        }
    for who in ("judge", "second_model"):
        buckets = Counter(sum(lab == "correct" for lab in v[who]) for v in s["per_scenario"].values())
        s["consistency"][who] = {f"{k}/3": buckets.get(k, 0) for k in (3, 2, 1, 0)}
    s["second_model_agent"] = Counter(second.get(r["run_id"]) for r in agent)
    return s


def table(header: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)] + \
           ["| " + " | ".join("" if c is None else str(c) for c in row) + " |" for row in rows]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, required=True)
    out = p.parse_args().out.resolve()

    runs = read_jsonl(out / "runs.jsonl")
    judged = {j["run_id"]: j for j in read_jsonl(out / "judgments.jsonl")}
    second = {**review_labels(out, "borderline"), **review_labels(out, "agent")}
    s = summarise(runs, judged, second)

    with (out / "results.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction="ignore")
        w.writeheader()
        for r in runs:
            j = judged.get(r["run_id"], {})
            w.writerow({**r, "judge_label": j.get("label"), "second_model_label": second.get(r["run_id"]),
                        "judge_cost_usd": j.get("judge_cost_usd")})

    c = s["configs"]
    md = ["# Phase 7 results", "",
          f"Judge: gpt-4.1, blind, rubric frozen before the first run (pre-registered). Check labels: {LABELLER}.",
          "", "## 1. Headline (judge, pre-registered)", ""]
    md += table(["config", "runs", "correct", "partly_correct", "wrong", "category right", "unknown",
                 "median time to diagnosis (s)", "mean tool calls", "model cost ($)", "judge cost ($)"],
                [[k, v["n"], v["correct"], v["partly_correct"], v["wrong"], v["category_correct"], v["unknown"],
                  v["median_time_to_diagnosis_s"], v["mean_tool_calls"], v["cost_usd"], v["judge_cost_usd"]]
                 for k, v in c.items()])
    a = c.get("agent", {})
    md += ["", f"Agent outcome (reached approval vs expected_outcome): {a.get('outcome_match')}/{a.get('n')} as expected. "
           f"Run errors: " + ", ".join(f"{k} {v['errors']}" for k, v in c.items()) + ".", "",
           "## 2. Agent per-scenario consistency (correct out of 3)", ""]
    md += table(["who", "3/3", "2/3", "1/3", "0/3"],
                [[("judge" if who == "judge" else "second-model review"), *v.values()]
                 for who, v in s["consistency"].items()])
    md += ["", "## 3. Agent per scenario", ""]
    md += table(["scenario", "judge r1-r3", "second-model review r1-r3", "outcomes r1-r3", "expected"],
                [[sc, ", ".join(map(str, v["judge"])), ", ".join(map(str, v["second_model"])),
                  ", ".join(v["outcomes"]), v["expected_outcome"]] for sc, v in s["per_scenario"].items()])
    sm = s["second_model_agent"]
    md += ["", "## 4. Second-model review", "",
           f"Agent accuracy (second-model review, all 36): correct {sm.get('correct', 0)}, "
           f"partly_correct {sm.get('partly_correct', 0)}, wrong {sm.get('wrong', 0)}.", ""]
    agreement_rows = []
    for name, set_name in (("10 borderline runs", "borderline"), ("all 36 agent runs", "agent")):
        res_path = out / f"{SETS[set_name][0]}-result.json"
        if res_path.exists():
            res = json.loads(res_path.read_text())
            agreement_rows.append([name, f"{res['exact']}/{res['n']}", f"{res['binary']}/{res['n']}"])
    md += table(["judge vs second-model review", "exact (3 labels)", "binary (correct vs not)"], agreement_rows)
    total = sum(v["cost_usd"] + v["judge_cost_usd"] for v in c.values())
    md += ["", f"Total spend of this run (models + judge): ${total:.2f}", ""]
    (out / "results.md").write_text("\n".join(md))
    print("\n".join(md))
    print(f"\nwrote {out.name}/results.md and {out.name}/results.csv ({len(runs)} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
