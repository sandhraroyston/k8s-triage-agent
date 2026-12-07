"""Summarize every saved run in runs/*.json as one table, and write runs/summary.csv.

Usage:
  uv run python scripts/summarize_runs.py
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "runs"
COLUMNS = ["run", "category", "confidence", "grounding", "outcome", "tool_calls",
           "diag_s", "model_calls", "tokens", "cost_usd", "root_cause"]


def row(path: Path) -> dict:
    r = json.loads(path.read_text())
    d = r.get("diagnosis") or {}
    tokens = (r.get("input_tokens") or 0) + (r.get("output_tokens") or 0)
    diag = r.get("time_to_diagnosis_s")
    return {
        "run": path.stem,
        "category": d.get("category", "-"),
        "confidence": d.get("confidence", "-"),
        "grounding": r.get("grounding", "-"),
        "outcome": r.get("outcome", "-"),
        "tool_calls": r.get("tool_calls_used", "-"),
        "diag_s": f"{diag:.1f}" if isinstance(diag, (int, float)) else "-",
        "model_calls": r.get("model_calls", "-"),
        "tokens": tokens or "-",
        "cost_usd": f"{r['cost_usd']:.4f}" if "cost_usd" in r else "-",
        "root_cause": (d.get("root_cause") or r.get("escalation_reason") or "-")[:90],
    }


def main() -> None:
    files = sorted(RUNS.glob("*.json"))
    if not files:
        print("No saved runs yet. Run scripts/run_agent.py with --save first.")
        return
    rows = [row(f) for f in files]

    print("| " + " | ".join(COLUMNS) + " |")
    print("|" + "---|" * len(COLUMNS))
    for r in rows:
        print("| " + " | ".join(str(r[c]) for c in COLUMNS) + " |")

    costs = [float(r["cost_usd"]) for r in rows if r["cost_usd"] != "-"]
    calls = [r["tool_calls"] for r in rows if isinstance(r["tool_calls"], int)]
    print(f"\n{len(rows)} runs | mean tool calls {sum(calls) / len(calls):.1f}" if calls else "")
    if costs:
        print(f"total cost ${sum(costs):.4f} | mean cost per run ${sum(costs) / len(costs):.4f}")

    out = RUNS / "summary.csv"
    with out.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    print(f"saved {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()