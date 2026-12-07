"""Run the triage agent on a recorded Alertmanager payload, against the live cluster.

The matching scenario must be running and its alert firing, because the tools read the
cluster as it is now, not the recording.

Usage:
  uv run python scripts/run_agent.py recordings/crashloop-01.json
  uv run python scripts/run_agent.py recordings/oom-01.json --decision approve
  uv run python scripts/run_agent.py recordings/config-01.json --decision reject --save
  uv run python scripts/run_agent.py recordings/readiness-01.json --no-trace
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # make 'agent' importable when run as a script

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from langgraph.types import Command  # noqa: E402

from agent.graph import alert_summary, build_graph, initial_state, thread_id_for  # noqa: E402
from agent.tracing import UsageCounter, flush, langfuse_enabled, run_config, trace_attributes  # noqa: E402


def short(text: str, n: int = 160) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 3] + "..."


class Printer:
    def __init__(self, t0: float):
        self.t0 = t0
        self.t_diagnosis: float | None = None

    def stamp(self) -> str:
        return f"[{time.monotonic() - self.t0:5.1f}s]"

    def show(self, node: str, delta: dict | None) -> None:
        delta = delta or {}
        s = self.stamp()
        if node == "triage":
            if delta.get("escalation_reason"):
                print(f"{s} triage: {delta['escalation_reason']}")
            else:
                print(f"{s} triage plan:\n    " + delta.get("plan", "").replace("\n", "\n    "))
        elif node == "gather":
            msg = delta["messages"][-1]
            if msg.tool_calls:
                for c in msg.tool_calls:
                    print(f"{s} gather -> {c['name']}({json.dumps(c['args'])})")
            else:
                print(f"{s} gather done: {short(msg.content, 400)}")
        elif node == "tools":
            for m in delta["messages"]:
                print(f"{s}   <- {m.name}: {len(m.content)} chars | {short(m.content, 120)}")
            print(f"{s}   tool calls used: {delta['tool_calls_used']}")
        elif node == "diagnose":
            self.t_diagnosis = time.monotonic() - self.t0
            print(f"{s} diagnosis (grounding {delta.get('grounding')}):")
            print(json.dumps(delta.get("diagnosis"), indent=2))
        elif node == "propose":
            print(f"{s} proposed fix:")
            print(json.dumps(delta.get("action"), indent=2))
        elif node == "approval":
            print(f"{s} decision: {delta.get('decision')}")
        elif node in ("approved", "escalate"):
            print(f"{s} {node.upper()}: {delta.get('escalation_reason') or 'human applies the fix'}")


def stream(graph, graph_input, config, printer: Printer) -> bool:
    """Run until the graph ends or pauses; return True if it paused at approval."""
    paused = False
    for update in graph.stream(graph_input, config, stream_mode="updates"):
        for node, delta in update.items():
            if node == "__interrupt__":
                paused = True
            else:
                printer.show(node, delta)
    return paused


def ask_decision(mode: str) -> dict:
    if mode == "approve":
        return {"approved": True, "by": "run_agent.py"}
    if mode == "reject":
        return {"approved": False, "by": "run_agent.py", "comment": "rejected by flag"}
    if not sys.stdin.isatty():
        return {"approved": False, "by": "run_agent.py", "comment": "no terminal to ask"}
    answer = input("\nApprove this fix? [y/N] ").strip().lower()
    return {"approved": answer in ("y", "yes"), "by": "cli"}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("recording", type=Path)
    p.add_argument("--index", type=int, default=0, help="which firing alert in the payload")
    p.add_argument("--decision", choices=["ask", "approve", "reject"], default="ask")
    p.add_argument("--tag", default="dev", help="Langfuse tag, e.g. dev or eval")
    p.add_argument("--no-trace", action="store_true", help="skip Langfuse")
    p.add_argument("--save", action="store_true", help="write the final state to runs/")
    args = p.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    payload = json.loads(args.recording.read_text())
    firing = [a for a in payload.get("alerts", []) if a.get("status") == "firing"]
    if not firing:
        print(f"{args.recording.name}: no firing alerts (resolved notification); nothing to triage.")
        return 0
    alert = firing[args.index]

    # Suffix keeps repeated dev runs of one recording in separate Langfuse sessions.
    thread_id = f"{thread_id_for(alert)}-dev{int(time.time())}"
    tags = [args.tag, args.recording.stem]
    trace = not args.no_trace
    config = run_config(thread_id, tags, trace=trace)
    usage = UsageCounter()  # counts model calls, tokens and cost locally
    config["callbacks"] = config.get("callbacks", []) + [usage]
    graph = build_graph()

    print(f"alert: {json.dumps(alert_summary(alert))}")
    print(f"thread/session: {thread_id}  tracing: {'on' if trace and langfuse_enabled() else 'off'}\n")

    t0 = time.monotonic()
    printer = Printer(t0)
    with trace_attributes(thread_id, tags):
        paused = stream(graph, initial_state(alert), config, printer)
    if paused:
        decision = ask_decision(args.decision)
        with trace_attributes(thread_id, tags):
            stream(graph, Command(resume=decision), config, printer)

    final = graph.get_state(config).values
    total = time.monotonic() - t0
    print("\n--- result ---")
    print(f"outcome:          {final.get('outcome')}")
    if final.get("escalation_reason"):
        print(f"reason:           {final['escalation_reason']}")
    d = final.get("diagnosis") or {}
    print(f"category:         {d.get('category')}  confidence: {d.get('confidence')}  grounding: {final.get('grounding')}")
    print(f"root cause:       {d.get('root_cause')}")
    print(f"tool calls used:  {final.get('tool_calls_used', 0)}")
    t_diag = f"{printer.t_diagnosis:.1f}s" if printer.t_diagnosis else "n/a"
    print(f"time to diagnosis {t_diag}  (total {total:.1f}s, includes waiting for you)")
    u = usage.as_dict()
    print(f"model calls:      {u['model_calls']}  tokens: {u['input_tokens']} in / {u['output_tokens']} out"
          f"  cost: ${u['cost_usd']:.4f}")

    if args.save:
        out_dir = ROOT / "runs"
        out_dir.mkdir(exist_ok=True)
        out = out_dir / f"{args.recording.stem}-{int(time.time())}.json"
        keep = {k: v for k, v in final.items() if k != "messages"}
        keep.update(thread_id=thread_id, recording=args.recording.stem,
                    time_to_diagnosis_s=printer.t_diagnosis, **usage.as_dict())
        out.write_text(json.dumps(keep, indent=2, default=str))
        print(f"saved:            {out.relative_to(ROOT)}")

    flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
    