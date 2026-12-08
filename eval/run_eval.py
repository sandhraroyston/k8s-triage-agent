"""Phase 7 eval runner. Stages, each resumable (a finished (config, scenario, repeat) is skipped):

  agent     break each scenario once, wait for its REAL alert in Alertmanager (silenced, so the in-cluster
            agent gets nothing), run the agent in-process N times back to back on that alert (separate
            thread ids), auto-reject at approval, clean up. Saves the alert for the baselines.
            Needs: the silence, port-forwards Prometheus 9090 + Postgres 5432, an empty `scenarios`.
            CHANGES THE CLUSTER (applies and deletes scenarios). Model calls: ~7-9 per run.
  baseline  the no-tools baseline on the SAME saved alerts, N times per scenario. No cluster. 1 call per run.
  bestguess the best-guess side check, once per scenario. No cluster. 1 call per run.
  judge     grade every run not yet judged, in a shuffled order (seed recorded). gpt-4.1, 1 call per run.

  uv run python -m eval.run_eval agent    --out eval/results/<name> [--scenarios a b] [--repeats 3]
  uv run python -m eval.run_eval baseline --out eval/results/<name> [--repeats 3]
  uv run python -m eval.run_eval bestguess --out eval/results/<name>
  uv run python -m eval.run_eval judge    --out eval/results/<name> [--seed N]

Files in --out: runs.jsonl (one line per run), judgments.jsonl, alerts/<scenario>.json, meta.jsonl.
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")

from eval.alerts import load_expected, scenario_deployment, silence_ids, wait_for_alert  # noqa: E402
from eval.judge import category_correct, judge, judge_cost_usd, shuffled  # noqa: E402

log = logging.getLogger("eval")
REJECT = {"approved": False, "by": "eval-runner", "comment": "auto-reject during evaluation"}
NAMESPACE = "scenarios"


# ---------- files ----------

def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(row, default=str) + "\n")


def done_keys(out: Path) -> set[tuple]:
    return {(r["config"], r["scenario"], r["repeat"]) for r in read_jsonl(out / "runs.jsonl")}


def git_commit() -> str:
    r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT)
    return r.stdout.strip() or "unknown"


# Code that decides a run's result; eval/results is output, not code
CODE_PATHS = ["agent", "api", "eval", "scenarios", "pyproject.toml", "uv.lock", ":(exclude)eval/results"]


def git_dirty() -> list[str]:
    """Uncommitted changes in the code paths: a commit id alone does not say what ran if this is not empty."""
    r = subprocess.run(["git", "status", "--porcelain", "--", *CODE_PATHS], capture_output=True, text=True, cwd=ROOT)
    return [line[3:] for line in r.stdout.splitlines() if line.strip()]


def code_version() -> dict:
    """Recorded with every run and every stage, so each result can be tied to the exact code."""
    return {"git": git_commit(), "git_dirty": git_dirty()}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"   # Alertmanager's startsAt format


# ---------- records ----------

def outcome_matches(expected_outcome: str, reached_approval: bool) -> bool:
    return (expected_outcome == "approval") == reached_approval


def make_record(*, config: str, scenario: str, repeat: int, expected: dict, alert: dict, thread_id: str,
                diagnosis: dict | None, final: dict | None = None, reached_approval: bool | None = None,
                time_to_diagnosis_s: float | None = None, total_s: float | None = None,
                usage: dict | None = None, error: str | None = None, extra: dict | None = None) -> dict:
    """One CSV-ready row. final/reached_approval only exist for the agent (baselines don't escalate)."""
    from agent.graph import alert_summary

    final = final or {}
    usage = usage or {}
    row = {
        "run_id": f"{config}:{scenario}:r{repeat}",
        "config": config, "scenario": scenario, "repeat": repeat, "thread_id": thread_id,
        "alertname": expected["alert"], "alert_seen": alert_summary(alert), "alert_startsAt": alert.get("startsAt"),
        "diagnosis": diagnosis,
        "category": (diagnosis or {}).get("category"),
        "category_correct": category_correct(scenario, (diagnosis or {}).get("category")),
        "unknown": (diagnosis or {}).get("category") == "unknown",
        "confidence": (diagnosis or {}).get("confidence"),
        "grounding": final.get("grounding"),
        "tool_calls": final.get("tool_calls_used"),
        "action": final.get("action"),
        "reached_approval": reached_approval,
        "expected_outcome": expected["expected_outcome"],
        "outcome_match": None if reached_approval is None else outcome_matches(expected["expected_outcome"],
                                                                             reached_approval),
        "final_outcome": final.get("outcome"),
        "escalation_reason": final.get("escalation_reason"),
        "time_to_diagnosis_s": None if time_to_diagnosis_s is None else round(time_to_diagnosis_s, 2),
        "total_s": None if total_s is None else round(total_s, 2),
        "model_calls": usage.get("model_calls"), "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"), "cost_usd": usage.get("cost_usd"),
        "error": error, "finished_at": iso(utc_now()),
        **code_version(),
    }
    row.update(extra or {})
    return row


# ---------- agent ----------

def run_agent_once(graph, alert: dict, scenario: str, repeat: int, expected: dict, trace: bool = True) -> dict:
    """Run the graph on one alert; auto-reject at approval; return the record (errors are recorded)."""
    from langgraph.types import Command

    from agent.graph import initial_state, thread_id_for
    from agent.tracing import UsageCounter, run_config, trace_attributes

    thread_id = f"{thread_id_for(alert)}-eval-{scenario}-r{repeat}-{int(time.time())}"
    tags = ["eval", "agent", scenario]
    config = run_config(thread_id, tags, trace=trace)
    usage = UsageCounter()
    config["callbacks"] = config.get("callbacks", []) + [usage]
    t0, t_diag, paused, error = time.monotonic(), None, False, None
    try:
        with trace_attributes(thread_id, tags, name="eval-agent"):
            for update in graph.stream(initial_state(alert), config, stream_mode="updates"):
                for node in update:
                    if node == "__interrupt__":
                        paused = True
                    elif node == "diagnose":
                        t_diag = time.monotonic() - t0
            if paused:
                for _ in graph.stream(Command(resume=REJECT), config, stream_mode="updates"):
                    pass
    except Exception as e:  # recorded, the eval goes on
        log.exception("agent run failed: %s r%d", scenario, repeat)
        error = f"{type(e).__name__}: {e}"
    final = graph.get_state(config).values or {}
    return make_record(config="agent", scenario=scenario, repeat=repeat, expected=expected, alert=alert,
                       thread_id=thread_id, diagnosis=final.get("diagnosis"), final=final,
                       reached_approval=paused, time_to_diagnosis_s=t_diag, total_s=time.monotonic() - t0,
                       usage=usage.as_dict(), error=error)


def kubectl(*args: str, check: bool = True) -> str:
    r = subprocess.run(["kubectl", *args], capture_output=True, text=True, timeout=180)
    if check and r.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def preflight() -> list[str]:
    """Reasons not to start the agent stage (empty list = go)."""
    import httpx
    import psycopg

    from agent.config import DATABASE_URL, PROM_URL

    problems = []
    if not silence_ids():
        problems.append('no active silence for namespace="scenarios": alerts would start paid runs in the pod')
    try:
        httpx.get(f"{PROM_URL}/-/ready", timeout=5).raise_for_status()
    except Exception as e:
        problems.append(f"Prometheus not reachable at {PROM_URL} (port-forward 9090?): {type(e).__name__}")
    try:
        psycopg.connect(DATABASE_URL, connect_timeout=5).close()
    except Exception as e:
        problems.append(f"Postgres not reachable (port-forward 5432?): {type(e).__name__}")
    try:
        left = kubectl("-n", NAMESPACE, "get", "deploy,pods", "-o", "name").split()   # raises if kubectl fails
    except Exception as e:
        left = [f"(could not check: {e})"]
    if left:
        problems.append(f"`scenarios` is not empty: {left}")
    return problems


def stage_agent(out: Path, scenarios: list[str], repeats: int, alert_wait: int, trace: bool) -> None:
    from agent.graph import build_graph
    from agent.tracing import flush

    expected_all = load_expected()
    problems = preflight()
    if problems:
        sys.exit("ABORT:\n  " + "\n  ".join(problems))
    graph = build_graph()                       # InMemorySaver: eval runs never touch the API's Postgres threads
    append_jsonl(out / "meta.jsonl", {"stage": "agent", "started": iso(utc_now()), **code_version(),
                                      "scenarios": scenarios, "repeats": repeats, "silence": silence_ids()})
    for scenario in scenarios:
        todo = [r for r in range(1, repeats + 1) if ("agent", scenario, r) not in done_keys(out)]
        if not todo:
            print(f"{scenario}: done already, skipped")
            continue
        expected = expected_all[scenario]
        manifest, dep = f"scenarios/{scenario}.yaml", scenario_deployment(scenario)
        applied = utc_now()        # same host clock as Prometheus; any margin could pick up an aborted attempt's alert
        print(f"\n### {scenario}: apply, wait up to {alert_wait}s for {expected['alert']}")
        kubectl("apply", "-f", str(ROOT / manifest))
        t_wait = time.monotonic()
        try:
            found = wait_for_alert(scenario, alert_wait, since_utc=iso(applied))
            if not found:
                print(f"{scenario}: NO ALERT after {alert_wait}s; recorded as errors")
                for r in todo:
                    append_jsonl(out / "runs.jsonl", make_record(
                        config="agent", scenario=scenario, repeat=r, expected=expected, alert={}, thread_id="",
                        diagnosis=None, error="no alert"))
                continue
            alert = found[0]
            alert_wait_s = round(time.monotonic() - t_wait, 1)
            (out / "alerts").mkdir(parents=True, exist_ok=True)
            (out / "alerts" / f"{scenario}.json").write_text(json.dumps(alert, indent=2))
            print(f"{scenario}: alert after {alert_wait_s}s (fingerprint {alert.get('fingerprint')})")
            for r in todo:
                row = run_agent_once(graph, alert, scenario, r, expected, trace=trace)
                row["alert_wait_s"] = alert_wait_s
                append_jsonl(out / "runs.jsonl", row)
                d = row["diagnosis"] or {}
                print(f"  r{r}: {d.get('category')} | approval={row['reached_approval']} "
                      f"(expected {expected['expected_outcome']}) | tools {row['tool_calls']} | "
                      f"${row['cost_usd']} | {row['error'] or (d.get('root_cause') or '')[:90]}")
        finally:
            kubectl("delete", "-f", str(ROOT / manifest), "--ignore-not-found", "--wait=true", check=False)
            kubectl("-n", NAMESPACE, "wait", "--for=delete", "pod", "-l", f"app={dep}", "--timeout=120s",
                    check=False)
    flush()


# ---------- baselines ----------

def stage_baseline(out: Path, best_guess: bool, repeats: int) -> None:
    from agent.tracing import UsageCounter
    from eval.baseline import baseline_diagnose

    config_name = "bestguess" if best_guess else "baseline"
    expected_all = load_expected()
    alerts = sorted((out / "alerts").glob("*.json"))
    if not alerts:
        sys.exit("ABORT: no saved alerts; run the agent stage first (the baselines use the same alerts)")
    append_jsonl(out / "meta.jsonl", {"stage": config_name, "started": iso(utc_now()), **code_version(),
                                      "repeats": repeats})
    for path in alerts:
        scenario, alert = path.stem, json.loads(path.read_text())
        for r in range(1, repeats + 1):
            if (config_name, scenario, r) in done_keys(out):
                continue
            usage, error, d = UsageCounter(), None, None
            t0 = time.monotonic()
            try:
                d = baseline_diagnose(alert, best_guess=best_guess, callbacks=[usage])
            except Exception as e:
                error = f"{type(e).__name__}: {e}"
            took = time.monotonic() - t0
            row = make_record(config=config_name, scenario=scenario, repeat=r, expected=expected_all[scenario],
                              alert=alert, thread_id="", diagnosis=d, time_to_diagnosis_s=took, total_s=took,
                              usage=usage.as_dict(), error=error)
            append_jsonl(out / "runs.jsonl", row)
            print(f"{config_name} {scenario} r{r}: {(d or {}).get('category')} | "
                  f"{error or ((d or {}).get('root_cause') or '')[:100]}")


# ---------- judge ----------

def stage_judge(out: Path, seed: int | None) -> None:
    from agent.tracing import UsageCounter

    expected_all = load_expected()
    runs = read_jsonl(out / "runs.jsonl")
    judged = {j["run_id"] for j in read_jsonl(out / "judgments.jsonl")}
    todo = [r for r in runs if r["run_id"] not in judged]
    seed = seed if seed is not None else random.randrange(1_000_000)
    append_jsonl(out / "meta.jsonl", {"stage": "judge", "started": iso(utc_now()), **code_version(),
                                      "seed": seed, "todo": len(todo)})
    for r in shuffled(todo, seed):
        usage = UsageCounter()
        try:
            res = judge(expected_all[r["scenario"]], r["alert_seen"], r["diagnosis"], callbacks=[usage])
        except Exception as e:
            print(f"judge failed for {r['run_id']}: {type(e).__name__}: {e}")
            continue                          # not written: retried on the next judge run
        row = {"run_id": r["run_id"], **res, "judge_input_tokens": usage.input_tokens,
               "judge_output_tokens": usage.output_tokens,
               "judge_cost_usd": judge_cost_usd(usage.input_tokens, usage.output_tokens)}
        append_jsonl(out / "judgments.jsonl", row)
        print(f"{r['run_id']}: {res['label']} | {res['reason'][:110]}")


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("stage", choices=["agent", "baseline", "bestguess", "judge"])
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--scenarios", nargs="*", help="default: all 12, in expected.yaml order")
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--alert-wait", type=int, default=600, help="seconds to wait for each scenario's alert")
    p.add_argument("--seed", type=int, help="judge order seed (default: random, recorded in meta.jsonl)")
    p.add_argument("--no-trace", action="store_true", help="skip Langfuse for agent runs")
    args = p.parse_args()
    sys.stdout.reconfigure(line_buffering=True)   # progress shows live, also through `| tee`
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    out = args.out if args.out.is_absolute() else ROOT / args.out

    if args.stage == "agent":
        stage_agent(out, args.scenarios or list(load_expected()), args.repeats, args.alert_wait,
                    trace=not args.no_trace)
    elif args.stage == "baseline":
        stage_baseline(out, best_guess=False, repeats=args.repeats)
    elif args.stage == "bestguess":
        stage_baseline(out, best_guess=True, repeats=1)
    else:
        stage_judge(out, args.seed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
