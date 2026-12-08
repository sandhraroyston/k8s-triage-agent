"""Deterministic checks around the model: the tool-call cap, evidence grounding,
command sanitizing and the escalation rules. No LLM or cluster access, so they are
unit-tested in tests/test_guards.py."""
from __future__ import annotations

import re

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_ELLIPSIS = re.compile(r"\.\.\.|\u2026")
_SHELL = re.compile(r"[|;&`]|\$\(")  # pipes, chaining, command substitution
_NS_FLAG = re.compile(r"(?:\s-n|\s--namespace)[ =](\S+)")
_BLOCKED = re.compile(
    r"\b(delete|drain|cordon|exec|cp|port-forward|proxy|secrets?)\b|--all-namespaces|\s-A\b",
    re.IGNORECASE,
)
# Why a fix the model proposed was turned into "none" (stored in guard_notes, shown in the escalation reason)
ALL_BLOCKED = "all proposed commands blocked by the sanitizer"
NONE_PROPOSED = "no runnable command proposed"


def should_run_tools(requested: int, used: int, max_calls: int) -> bool:
    """Run the requested tool calls only if all of them fit in the budget."""
    return requested > 0 and used + requested <= max_calls


def _norm(text: str) -> str:
    """Lowercase words and numbers only. Punctuation and spacing are ignored, so a quote
    still matches when the model writes exit_code: 1 for the JSON "exit_code": 1."""
    return _NON_ALNUM.sub(" ", text.lower()).strip()


def grounding_score(quotes: list[str], outputs: list[str]) -> float:
    """Share of evidence quotes that really appear in the tool output (0.0 to 1.0).
    The words of each quote must appear in the same order, with nothing in between.
    A quote may skip text with '...'; every piece of 6+ characters must be found."""
    if not quotes:
        return 0.0
    haystack = f" {_norm(' '.join(outputs))} "
    found = 0
    for quote in quotes:
        pieces = [p for p in (_norm(x) for x in _ELLIPSIS.split(quote)) if len(p) >= 6]
        if pieces and all(f" {p} " in haystack for p in pieces):
            found += 1
    return round(found / len(quotes), 2)


def sanitize_action(action: dict, allowed_namespaces: set[str]) -> dict:
    """Keep only safe, namespaced kubectl commands; turn an out-of-scope action into 'none'.
    The commands are text for a human, never executed, but they should still be safe to copy."""
    action = dict(action)
    ns = action.get("namespace")
    notes: list[str] = []

    if action.get("kind") != "none":
        if ns not in allowed_namespaces:
            notes.append(f"namespace {ns!r} is not allowed")
            action["kind"] = "none"
        elif not action.get("deployment"):
            notes.append("no deployment named")
            action["kind"] = "none"

    kept, dropped = [], []
    for cmd in action.get("commands") or []:
        cmd = cmd.strip()
        m = _NS_FLAG.search(" " + cmd)
        if (ns not in allowed_namespaces or not cmd.startswith("kubectl ")
                or _BLOCKED.search(cmd) or _SHELL.search(cmd) or not m or m.group(1) != ns):
            dropped.append(cmd)
        else:
            kept.append(cmd)
    action["commands"] = kept
    if dropped:
        action["dropped_commands"] = dropped
    # A fix with no command left leaves nothing for a human to run: treat it as no fix, so the
    # run escalates instead of asking for approval of an empty command list. Two causes, kept
    # apart: every proposed command was unsafe, or the model proposed none at all.
    if action.get("kind") != "none" and not kept:
        notes.append(ALL_BLOCKED if dropped else NONE_PROPOSED)
        action["kind"] = "none"
    if notes:
        action["guard_notes"] = notes
    return action


def escalation_reason(
    state: dict, min_confidence: float, min_grounding: float
) -> str | None:
    """Why this run must go to a human instead of approval, or None if it may proceed."""
    if state.get("escalation_reason"):
        return state["escalation_reason"]
    decision = state.get("decision")
    if decision is not None and not decision.get("approved"):
        comment = f": {decision['comment']}" if decision.get("comment") else ""
        return f"fix rejected by {decision.get('by', 'reviewer')}{comment}"
    diagnosis, action = state.get("diagnosis"), state.get("action")
    if not diagnosis:
        return "no diagnosis was produced"
    if diagnosis.get("category") == "unknown":
        return "root cause unknown"
    if not action or action.get("kind") == "none":
        notes = action.get("guard_notes") if action else None
        # The model choosing kind "none" itself keeps the plain reason (as in the Phase 7 runs)
        return "no safe fix to propose" + (f": {'; '.join(notes)}" if notes else "")
    if diagnosis.get("confidence", 0) < min_confidence:
        return f"confidence {diagnosis.get('confidence')} is below {min_confidence}"
    grounding = state.get("grounding") or 0.0
    if grounding < min_grounding:
        return f"only {grounding:.0%} of the evidence quotes were found in tool output"
    return None