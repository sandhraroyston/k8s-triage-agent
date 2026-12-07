"""No-tools baselines for Phase 7.

baseline:   the agent's own diagnose step with no evidence. Same model (get_llm), same DIAGNOSE_SYSTEM and
            DIAGNOSE_USER from agent/prompts.py (unchanged), same Diagnosis schema, same alert summary; the
            evidence part is exactly what the graph sends when no tool ran (evidence_digest([])).
            The only difference from the agent: no tools. Headline comparison.
best_guess: side check only. Same input and schema, but a system prompt (below, not in agent/prompts.py)
            that asks for the single most likely specific cause from the alert alone.
No grounding check and no escalation for either: the judge scores the diagnosis only.
"""
from __future__ import annotations

import json

from langchain_core.messages import HumanMessage, SystemMessage

from agent import llm as settings
from agent.graph import alert_summary, evidence_digest
from agent.prompts import DIAGNOSE_SYSTEM, DIAGNOSE_USER
from agent.schemas import Diagnosis

BEST_GUESS_SYSTEM = """You diagnose a firing Kubernetes alert WITHOUT any access to the cluster: the alert is all you have.
Give your single best guess of the specific root cause, the way an experienced SRE would from the alert alone.
Commit to the most likely concrete cause (for example which kind of setting is missing or wrong, or why memory runs out), even though you cannot check it.

- root_cause: 1-2 sentences, your most likely specific cause, not the symptom.
- category: oom, crashloop, config, probe, image_pull, scheduling or other; unknown only if the alert gives no hint at all.
- namespace: from the alert. deployment: from the alert, or the pod name without its last two dash-separated parts.
- evidence: 1-3 items quoting only what the alert itself shows, with source "alert". Do not invent tool output.
- confidence: how likely your guess is right, 0.0 to 1.0."""


def baseline_messages(alert: dict, best_guess: bool = False) -> list:
    digest, _, notes = evidence_digest([])   # identical to the graph's "no tool ran" input
    user = DIAGNOSE_USER.format(alert=json.dumps(alert_summary(alert), indent=2), notes=notes, digest=digest)
    return [SystemMessage(BEST_GUESS_SYSTEM if best_guess else DIAGNOSE_SYSTEM), HumanMessage(user)]


def baseline_diagnose(alert: dict, best_guess: bool = False, llm=None, callbacks=None) -> dict | None:
    """One diagnosis from the alert alone; None if the model returns nothing."""
    model = (llm or settings.get_llm()).with_structured_output(Diagnosis, method="function_calling")
    d = model.invoke(baseline_messages(alert, best_guess), config={"callbacks": callbacks or []})
    if d is None:
        return None
    d.confidence = min(max(float(d.confidence), 0.0), 1.0)
    return d.model_dump()
