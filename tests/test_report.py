"""Report numbers from tiny fake results (no files, no model)."""
from eval.report import summarise


def run(cfg, sc, rep, cat_ok=True, unknown=False, approval=True, ttd=10.0, tools=3):
    return {"run_id": f"{cfg}:{sc}:r{rep}", "config": cfg, "scenario": sc, "repeat": rep, "category_correct": cat_ok,
            "unknown": unknown, "reached_approval": approval if cfg == "agent" else None,
            "expected_outcome": "approval", "outcome_match": (approval if cfg == "agent" else None),
            "time_to_diagnosis_s": ttd, "tool_calls": tools if cfg == "agent" else None, "cost_usd": 0.005}


def test_summarise_counts_consistency_and_second_model():
    runs = [run("agent", "oom-01", r) for r in (1, 2, 3)] + [run("agent", "crashloop-02", r) for r in (1, 2, 3)] + \
           [run("baseline", "oom-01", 1, cat_ok=False, unknown=True)]
    judged = {r["run_id"]: {"label": "correct", "judge_cost_usd": 0.003} for r in runs}
    judged["agent:crashloop-02:r3"]["label"] = "partly_correct"
    judged["baseline:oom-01:r1"]["label"] = "wrong"
    second = {"agent:crashloop-02:r3": "correct", "agent:oom-01:r1": "partly_correct"}
    s = summarise(runs, judged, second)
    assert s["configs"]["agent"]["correct"] == 5 and s["configs"]["agent"]["partly_correct"] == 1
    assert s["configs"]["baseline"]["unknown"] == 1 and s["configs"]["baseline"]["category_correct"] == 0
    assert s["configs"]["agent"]["outcome_match"] == 6
    assert s["consistency"]["judge"] == {"3/3": 1, "2/3": 1, "1/3": 0, "0/3": 0}
    assert s["per_scenario"]["crashloop-02"]["judge"] == ["correct", "correct", "partly_correct"]
    assert s["per_scenario"]["oom-01"]["second_model"] == ["partly_correct", None, None]
