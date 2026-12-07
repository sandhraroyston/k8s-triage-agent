"""Judge plumbing without any model call: the prompt comes from the rubric, the input is blind,
no diagnosis is scored in code, and the judge's key_evidence answer is aligned to the key."""
import json

import pytest

from eval.judge import (EvidenceCheck, Verdict, build_judge_input, category_correct, judge,
                        judge_instructions, rubric_sections, shuffled)

EXPECTED = {"alert": "PodCrashLooping", "root_cause": "App crashes on start because env var X is missing",
            "key_evidence": ["KeyError", "X"], "expected_outcome": "approval"}
ALERT = {"alertname": "PodCrashLooping", "namespace": "scenarios", "pod": "orders-api-1",
         "container": "api", "startsAt": "2026-12-07T10:00:00Z", "fingerprint": "abc"}
DIAGNOSIS = {"root_cause": "X is not set", "category": "crashloop", "namespace": "scenarios",
             "deployment": "orders-api", "confidence": 0.95,
             "evidence": [{"source": "get_pod_logs", "quote": "KeyError: 'X'"}]}


class FakeLLM:
    """Stands in for the chat model: returns a fixed Verdict and records what it was sent."""

    def __init__(self, verdict: Verdict | None = None):
        self.verdict, self.sent = verdict, None

    def with_structured_output(self, schema, method=None):
        assert schema is Verdict
        return self

    def invoke(self, messages, config=None):
        if self.verdict is None:
            raise AssertionError("the judge model must not be called")
        self.sent = messages
        return self.verdict


def test_prompt_is_the_rubric_sections_word_for_word():
    prompt = judge_instructions()
    assert prompt.startswith("## Judge instructions")
    assert "## Worked examples" in prompt
    assert "Example of correct:" in prompt and "Example of wrong:" in prompt
    assert "What the judge sees" not in prompt          # notes for humans stay out
    assert "Metrics computed" not in prompt
    with pytest.raises(ValueError):
        rubric_sections("## Other\ntext")


def test_judge_input_is_blind():
    sent = json.loads(build_judge_input(EXPECTED, ALERT, DIAGNOSIS))
    assert sent["answer_key"] == {"root_cause": EXPECTED["root_cause"], "key_evidence": ["KeyError", "X"]}
    assert sent["alert"] == {"alertname": "PodCrashLooping", "namespace": "scenarios",
                             "pod": "orders-api-1", "container": "api"}
    assert sent["diagnosis"] == {"root_cause": "X is not set", "evidence_quotes": ["KeyError: 'X'"]}
    text = json.dumps(sent)
    for leak in ("get_pod_logs", "source", "category", "confidence", "approval", "expected_outcome",
                 "fingerprint", "startsAt", "agent", "baseline"):
        assert leak not in text


def test_no_diagnosis_is_wrong_without_a_model_call():
    out = judge(EXPECTED, ALERT, None, llm=FakeLLM())   # FakeLLM() fails if called
    assert out["label"] == "wrong" and out["reason"] == "no diagnosis"
    assert out["key_evidence"] == [{"item": "KeyError", "cited": False}, {"item": "X", "cited": False}]
    assert out["judged_by"] == "code"


def test_key_evidence_aligned_to_the_key_order():
    verdict = Verdict(label="correct", reason="Names X.",
                      key_evidence=[EvidenceCheck(item="x", cited=True),            # other order, case
                                    EvidenceCheck(item="invented", cited=True)])   # ignored
    fake = FakeLLM(verdict)
    out = judge(EXPECTED, ALERT, DIAGNOSIS, llm=fake)
    assert out["label"] == "correct" and out["judged_by"] == "llm"
    assert out["key_evidence"] == [{"item": "KeyError", "cited": False}, {"item": "X", "cited": True}]
    assert out["judge_problems"] == ["judge skipped key_evidence item 'KeyError'"]
    assert fake.sent[0].content == judge_instructions()   # system prompt = rubric


def test_category_and_shuffle_helpers():
    assert category_correct("readiness-02", "probe")
    assert not category_correct("readiness-02", "config")
    assert category_correct("oom-03", "oom")
    assert not category_correct("oom-03", None)
    items = list(range(20))
    assert shuffled(items, 7) == shuffled(items, 7) != items   # random but reproducible
    assert sorted(shuffled(items, 7)) == items
