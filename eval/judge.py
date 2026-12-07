"""LLM judge for Phase 7: grades one diagnosis against its expected.yaml entry.

The rules live in eval/rubric.md; the system prompt is its "Judge instructions" and "Worked examples"
sections, word for word. The judge is blind: build_judge_input() passes only the answer key, the alert
(as the agent and baseline saw it) and the diagnosis's root cause and evidence quote texts. It never
passes the configuration, scenario name, run id, evidence sources, category, confidence, grounding,
action or outcome.

Model: JUDGE_MODEL (default openai:gpt-4.1), temperature 0, structured output.
Cost: JUDGE_PRICE_INPUT_PER_M / JUDGE_PRICE_OUTPUT_PER_M (defaults 2.00 / 8.00, gpt-4.1 list prices).
"""
from __future__ import annotations

import json
import os
import random
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

RUBRIC = Path(__file__).resolve().parent / "rubric.md"
PROMPT_SECTIONS = ("Judge instructions", "Worked examples")
ALERT_FIELDS = ("alertname", "namespace", "deployment", "pod", "container")

Label = Literal["correct", "partly_correct", "wrong"]


class EvidenceCheck(BaseModel):
    item: str = Field(description="The key_evidence text, exactly as given in the answer key")
    cited: bool = Field(description="True if the diagnosis states this fact")


class Verdict(BaseModel):
    """The judge's grade for one diagnosis."""

    label: Label
    reason: str = Field(description="One sentence naming the essential element found, missing or wrong")
    key_evidence: list[EvidenceCheck] = Field(description="One entry per key_evidence item, same order")


def rubric_sections(text: str, names: tuple[str, ...] = PROMPT_SECTIONS) -> str:
    """The named '## ' sections of the rubric, word for word, in file order."""
    parts = re.split(r"(?m)^## ", text)
    keep = [f"## {p.rstrip()}" for p in parts[1:] if p.split("\n", 1)[0].strip() in names]
    missing = set(names) - {k.split("\n", 1)[0][3:].strip() for k in keep}
    if missing:
        raise ValueError(f"rubric is missing section(s): {sorted(missing)}")
    return "\n\n".join(keep)


@lru_cache(maxsize=1)
def judge_instructions() -> str:
    return rubric_sections(RUBRIC.read_text())


def build_judge_input(expected: dict, alert: dict, diagnosis: dict) -> str:
    """The only data the judge sees for one run (blind: nothing that reveals the configuration)."""
    payload = {
        "answer_key": {
            "root_cause": expected["root_cause"],
            "key_evidence": [str(k) for k in expected["key_evidence"]],
        },
        "alert": {k: alert[k] for k in ALERT_FIELDS if alert.get(k)},
        "diagnosis": {
            "root_cause": diagnosis.get("root_cause") or "",
            "evidence_quotes": [e.get("quote", "") for e in diagnosis.get("evidence") or []],
        },
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def align_evidence(verdict: Verdict, key_evidence: list) -> tuple[list[dict], list[str]]:
    """Return the checks in answer-key order. Items the judge skipped count as not cited and are
    reported as problems; items it invented are ignored."""
    by_item = {c.item.strip().lower(): c.cited for c in verdict.key_evidence}
    checks, problems = [], []
    for item in (str(k) for k in key_evidence):
        cited = by_item.get(item.strip().lower())
        if cited is None:
            problems.append(f"judge skipped key_evidence item {item!r}")
            cited = False
        checks.append({"item": item, "cited": cited})
    return checks, problems


@lru_cache(maxsize=None)
def get_judge_llm():
    from langchain.chat_models import init_chat_model

    return init_chat_model(os.getenv("JUDGE_MODEL", "openai:gpt-4.1"), temperature=0,
                           max_tokens=512, max_retries=3, timeout=120)


def judge(expected: dict, alert: dict, diagnosis: dict | None, llm=None, callbacks=None) -> dict:
    """Grade one diagnosis. No diagnosis -> 'wrong' without a model call (rubric: scored in code)."""
    key_evidence = [str(k) for k in expected["key_evidence"]]
    if not diagnosis:
        return {"label": "wrong", "reason": "no diagnosis",
                "key_evidence": [{"item": k, "cited": False} for k in key_evidence],
                "judge_problems": [], "judged_by": "code"}

    from langchain_core.messages import HumanMessage, SystemMessage

    model = (llm or get_judge_llm()).with_structured_output(Verdict, method="function_calling")
    verdict = model.invoke(
        [SystemMessage(judge_instructions()), HumanMessage(build_judge_input(expected, alert, diagnosis))],
        config={"callbacks": callbacks or []},
    )
    checks, problems = align_evidence(verdict, key_evidence)
    return {"label": verdict.label, "reason": verdict.reason, "key_evidence": checks,
            "judge_problems": problems, "judged_by": "llm"}


def judge_cost_usd(input_tokens: int, output_tokens: int) -> float:
    price_in = float(os.getenv("JUDGE_PRICE_INPUT_PER_M", "2.00"))
    price_out = float(os.getenv("JUDGE_PRICE_OUTPUT_PER_M", "8.00"))
    return round((input_tokens * price_in + output_tokens * price_out) / 1_000_000, 5)


def shuffled(items: list, seed: int) -> list:
    """Judging order: shuffled with a recorded seed, so the order is random but reproducible."""
    out = list(items)
    random.Random(seed).shuffle(out)
    return out


CATEGORY_FOR_TYPE = {"oom": "oom", "crashloop": "crashloop", "config": "config", "readiness": "probe"}


def category_correct(scenario: str, category: str | None) -> bool:
    """Deterministic category check: scenario 'readiness-02' expects category 'probe'."""
    return CATEGORY_FOR_TYPE.get(scenario.split("-")[0]) == category
