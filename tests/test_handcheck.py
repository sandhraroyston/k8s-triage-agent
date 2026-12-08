"""Judge-check agreement math (no files, no model). Labels come from a second-model review, not a human."""
import pytest

from eval.handcheck import LABELLER, agreement

KEY = {"H01": {"run_id": "agent:a:r1", "judge_label": "correct", "judge_reason": "r"},
       "H02": {"run_id": "baseline:b:r1", "judge_label": "wrong", "judge_reason": "r"},
       "H03": {"run_id": "agent:c:r2", "judge_label": "partly_correct", "judge_reason": "r"}}


def test_agreement_exact_and_binary():
    reviewer = {"labeller": LABELLER, "H01": {"label": "correct"}, "H02": {"label": "partly_correct"},
                "H03": {"label": "correct"}}
    res = agreement(reviewer, KEY)
    assert res["labeller"] == "second-model review (Claude)"
    assert res["n"] == 3 and res["exact"] == 1
    assert res["binary"] == 2          # H02: both "not correct"; H03: reviewer correct, judge not
    assert [d["case"] for d in res["disagreements"]] == ["H02", "H03"]
    assert res["reviewer_counts"] == {"correct": 2, "partly_correct": 1, "wrong": 0}
    assert res["judge_counts"] == {"correct": 1, "partly_correct": 1, "wrong": 1}


def test_agreement_rejects_missing_label():
    with pytest.raises(ValueError):
        agreement({"H01": {"label": "correct"}, "H02": {"label": None}, "H03": {"label": "wrong"}}, KEY)
