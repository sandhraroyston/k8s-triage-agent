"""Phase 7 runner and baselines, without cluster, Postgres, Langfuse or model calls."""
import contextlib
import json

from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

import agent.tracing
from agent.graph import State, alert_summary, evidence_digest
from agent.prompts import DIAGNOSE_SYSTEM, DIAGNOSE_USER
from agent.schemas import Diagnosis
from eval import alerts as ev_alerts
from eval import run_eval
from eval.baseline import BEST_GUESS_SYSTEM, baseline_diagnose, baseline_messages

ALERT = {"labels": {"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "billing-api-5bd7c555f5-hbvl8",
                    "container": "api", "reason": "CrashLoopBackOff", "uid": "x"},
         "annotations": {}, "startsAt": "2026-12-07T18:17:14.425Z", "fingerprint": "6861ac7a1e21f955"}
EXPECTED = {"alert": "PodCrashLooping", "root_cause": "PORT is 'eighty'", "key_evidence": ["PORT", "eighty"],
            "expected_outcome": "approval"}
DIAG = {"root_cause": "PORT=eighty is not an int", "category": "crashloop", "namespace": "scenarios",
        "deployment": "billing-api", "evidence": [{"source": "logs", "quote": "ValueError"}], "confidence": 0.9}


def test_started_since_drops_alerts_from_an_earlier_break():
    old = {"startsAt": "2026-12-07T18:00:00.000Z"}
    new = {"startsAt": "2026-12-07T18:17:14.425Z"}
    assert ev_alerts.started_since([old, new], "2026-12-07T18:10:00.000Z") == [new]
    assert ev_alerts.started_since([old, new], None) == [old, new]


def test_wait_for_alert_polls_until_the_alert_appears():
    replies = iter([[], [], [ALERT]])
    found = ev_alerts.wait_for_alert("crashloop-03", timeout=5, poll=0, fetch=lambda: next(replies))
    assert found == [ALERT]


def test_baseline_input_is_the_agent_diagnose_input_with_no_evidence():
    system, user = baseline_messages(ALERT)
    digest, _, notes = evidence_digest([])
    assert system.content == DIAGNOSE_SYSTEM                       # prompt unchanged
    assert user.content == DIAGNOSE_USER.format(alert=json.dumps(alert_summary(ALERT), indent=2),
                                                notes=notes, digest=digest)
    assert "CrashLoopBackOff" not in user.content and '"uid"' not in user.content   # raw labels never sent
    assert baseline_messages(ALERT, best_guess=True)[0].content == BEST_GUESS_SYSTEM
    assert baseline_messages(ALERT, best_guess=True)[1].content == user.content


class FakeLLM:
    def __init__(self, result):
        self.result, self.seen = result, None

    def with_structured_output(self, schema, method=None):
        assert schema is Diagnosis
        return self

    def invoke(self, messages, config=None):
        self.seen = messages
        return self.result


def test_baseline_diagnose_returns_a_dict_and_clamps_confidence():
    fake = FakeLLM(Diagnosis(**{**DIAG, "confidence": 1.7}))
    d = baseline_diagnose(ALERT, llm=fake)
    assert d["category"] == "crashloop" and d["confidence"] == 1.0
    assert isinstance(fake.seen[1], HumanMessage)
    assert baseline_diagnose(ALERT, llm=FakeLLM(None)) is None


def tiny_graph(escalate: bool):
    """diagnose -> approval (interrupt) like the real graph; or diagnose -> END for an escalation."""
    def diagnose(state):
        return {"diagnosis": DIAG, "grounding": 0.8, "tool_calls_used": 3}

    def approval(state):
        decision = interrupt({"question": "approve?"})
        return {"decision": decision, "outcome": "escalated", "escalation_reason": "rejected by eval-runner"}

    def escalate_node(state):
        return {"outcome": "escalated", "escalation_reason": "no safe fix"}

    g = StateGraph(State)
    g.add_node("diagnose", diagnose)
    g.add_node("approval", approval)
    g.add_node("escalate", escalate_node)
    g.add_edge(START, "diagnose")
    g.add_edge("diagnose", "escalate" if escalate else "approval")
    g.add_edge("approval", END)
    g.add_edge("escalate", END)
    return g.compile(checkpointer=InMemorySaver())


def test_run_agent_once_auto_rejects_and_records(monkeypatch):
    monkeypatch.setattr(agent.tracing, "trace_attributes", lambda *a, **k: contextlib.nullcontext())
    row = run_eval.run_agent_once(tiny_graph(escalate=False), ALERT, "crashloop-03", 2, EXPECTED, trace=False)
    assert row["run_id"] == "agent:crashloop-03:r2" and row["repeat"] == 2
    assert row["reached_approval"] is True and row["outcome_match"] is True
    assert row["category_correct"] is True and row["tool_calls"] == 3 and row["error"] is None
    assert row["alert_seen"] == alert_summary(ALERT) and row["time_to_diagnosis_s"] is not None


def test_every_record_carries_the_code_version(monkeypatch):
    monkeypatch.setattr(run_eval, "git_commit", lambda: "abc1234")
    monkeypatch.setattr(run_eval, "git_dirty", lambda: ["agent/guards.py"])
    row = run_eval.make_record(config="baseline", scenario="crashloop-03", repeat=1, expected=EXPECTED,
                               alert=ALERT, thread_id="", diagnosis=DIAG)
    assert row["git"] == "abc1234" and row["git_dirty"] == ["agent/guards.py"]


def test_run_agent_once_escalation_matches_expected_escalated(monkeypatch):
    monkeypatch.setattr(agent.tracing, "trace_attributes", lambda *a, **k: contextlib.nullcontext())
    expected = {**EXPECTED, "expected_outcome": "escalated"}          # config-03 style
    row = run_eval.run_agent_once(tiny_graph(escalate=True), ALERT, "config-03", 1, expected, trace=False)
    assert row["reached_approval"] is False and row["outcome_match"] is True
    assert row["escalation_reason"] == "no safe fix"


def test_judge_stage_is_blind_and_resumable(tmp_path, monkeypatch):
    rows = [run_eval.make_record(config=c, scenario="crashloop-03", repeat=1, expected=EXPECTED, alert=ALERT,
                                 thread_id="", diagnosis=DIAG) for c in ("agent", "baseline")]
    for r in rows:
        run_eval.append_jsonl(tmp_path / "runs.jsonl", r)
    calls = []

    def fake_judge(expected, alert, diagnosis, callbacks=None):
        calls.append((expected, alert, diagnosis))
        return {"label": "correct", "reason": "ok", "key_evidence": [], "judge_problems": [], "judged_by": "llm"}

    monkeypatch.setattr(run_eval, "judge", fake_judge)
    monkeypatch.setattr(run_eval, "load_expected", lambda: {"crashloop-03": EXPECTED})
    run_eval.stage_judge(tmp_path, seed=1)
    run_eval.stage_judge(tmp_path, seed=2)                            # second pass: nothing left to judge
    assert len(calls) == 2
    for expected, alert, diagnosis in calls:                          # judge never sees the config
        assert "agent" not in json.dumps([expected, alert, diagnosis])
        assert "baseline" not in json.dumps([expected, alert, diagnosis])
    assert len(run_eval.read_jsonl(tmp_path / "judgments.jsonl")) == 2
