"""The triage agent as a LangGraph StateGraph.

triage -> gather <-> tools (max MAX_TOOL_CALLS) -> diagnose -> propose
       -> approval (interrupt) -> approved | escalate

The agent is read-only. "approved" only records the human's decision; a human applies
the proposed kubectl commands by hand. Reject, low confidence, ungrounded evidence or
no safe fix all go to escalate.
"""
from __future__ import annotations

import json
import logging

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import interrupt

from agent import llm as settings  # loads .env before agent.tools reads its settings
from agent.guards import escalation_reason, grounding_score, sanitize_action, should_run_tools
from agent.prompts import (
    DIAGNOSE_SYSTEM, DIAGNOSE_USER, GATHER_SYSTEM, GATHER_USER,
    PROPOSE_SYSTEM, PROPOSE_USER, TRIAGE_SYSTEM, TRIAGE_USER,
)
from agent.schemas import Diagnosis, ProposedAction
from agent.tools import READ_TOOLS

log = logging.getLogger("triage")
TOOLS_BY_NAME = {t.name: t for t in READ_TOOLS}
DIGEST_LIMIT = 32_000  # 8 tool outputs x 4,000 characters


class State(MessagesState):
    alert: dict                    # one alert from the Alertmanager payload
    plan: str
    tool_calls_used: int
    diagnosis: dict | None         # Diagnosis.model_dump()
    grounding: float | None        # share of evidence quotes found in tool output
    action: dict | None            # ProposedAction.model_dump(), after sanitize_action()
    decision: dict | None          # {"approved": bool, "by": str, "comment": str}
    outcome: str | None            # "approved" or "escalated"
    escalation_reason: str | None


# ---------- helpers ----------

def text_of(msg) -> str:
    """Message text whether the provider returns a string or a list of content blocks."""
    content = msg.content
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)


def alert_summary(alert: dict) -> dict:
    labels, ann = alert.get("labels", {}), alert.get("annotations", {})
    fields = {
        "alertname": labels.get("alertname"),
        "namespace": labels.get("namespace"),
        "deployment": labels.get("deployment"),
        "pod": labels.get("pod"),
        "container": labels.get("container"),
        "summary": ann.get("summary") or ann.get("description"),
        "startsAt": alert.get("startsAt"),
    }
    return {k: v for k, v in fields.items() if v}


def thread_id_for(alert: dict) -> str:
    """One thread per incident: Alertmanager repeats keep the same fingerprint and startsAt."""
    return f"{alert.get('fingerprint', 'nofp')}-{alert.get('startsAt', '')}"


def initial_state(alert: dict) -> dict:
    return {"alert": alert, "messages": [], "tool_calls_used": 0}


def evidence_digest(messages: list) -> tuple[str, list[str], str]:
    """Tool results as '### tool(args)' blocks, the raw outputs, and gather's last notes.
    Built from scratch so diagnose never sends unanswered tool calls to the provider."""
    calls = {}
    notes = ""
    for m in messages:
        if isinstance(m, AIMessage):
            for c in m.tool_calls:
                calls[c["id"]] = c
            notes = text_of(m) or notes
    blocks, outputs = [], []
    for m in messages:
        if isinstance(m, ToolMessage):
            call = calls.get(m.tool_call_id, {})
            out = text_of(m)
            outputs.append(out)
            args = json.dumps(call.get("args", {}), ensure_ascii=False)
            blocks.append(f"### {call.get('name', m.name)}({args})\n{out}")
    digest = "\n\n".join(blocks) or "(no tool output was gathered)"
    return digest[:DIGEST_LIMIT], outputs, notes or "(none)"


# ---------- nodes ----------

def triage(state: State) -> dict:
    alert = alert_summary(state["alert"])
    ns = alert.get("namespace")
    if ns not in settings.ALLOWED_NAMESPACES:
        return {"escalation_reason": f"namespace {ns!r} is outside ALLOWED_NAMESPACES", "plan": ""}
    alert_json = json.dumps(alert, indent=2)
    plan = text_of(settings.get_llm().invoke([
        SystemMessage(TRIAGE_SYSTEM),
        HumanMessage(TRIAGE_USER.format(alert=alert_json)),
    ]))
    first = HumanMessage(GATHER_USER.format(alert=alert_json, plan=plan))
    return {"plan": plan, "messages": [first], "tool_calls_used": 0}


def gather(state: State) -> dict:
    used = state.get("tool_calls_used", 0)
    system = SystemMessage(GATHER_SYSTEM.format(
        max_calls=settings.MAX_TOOL_CALLS, remaining=settings.MAX_TOOL_CALLS - used))
    llm = settings.get_llm().bind_tools(READ_TOOLS)
    return {"messages": [llm.invoke([system, *state["messages"]])]}


def tools(state: State, config: RunnableConfig) -> dict:
    """Runs the requested read-only tools. A custom node instead of ToolNode so it can
    count calls and turn every failure into text the model can read."""
    calls = state["messages"][-1].tool_calls
    results = []
    for call in calls:
        tool = TOOLS_BY_NAME.get(call["name"])
        if tool is None:
            content = f"error: unknown tool {call['name']!r}"
        else:
            try:
                content = str(tool.invoke(call["args"], config=config))
            except Exception as e:  # bad arguments, API errors
                content = f"error: {type(e).__name__}: {e}"
        results.append(ToolMessage(content=content, tool_call_id=call["id"], name=call["name"]))
    return {"messages": results, "tool_calls_used": state.get("tool_calls_used", 0) + len(calls)}


def diagnose(state: State) -> dict:
    digest, outputs, notes = evidence_digest(state["messages"])
    prompt = DIAGNOSE_USER.format(
        alert=json.dumps(alert_summary(state["alert"]), indent=2), notes=notes, digest=digest)
    llm = settings.get_llm().with_structured_output(Diagnosis, method="function_calling")
    try:
        d = llm.invoke([SystemMessage(DIAGNOSE_SYSTEM), HumanMessage(prompt)])
    except Exception as e:
        log.exception("diagnose failed")
        return {"diagnosis": None, "escalation_reason": f"diagnosis failed: {type(e).__name__}"}
    if d is None:
        return {"diagnosis": None, "escalation_reason": "model returned no diagnosis"}
    d.confidence = min(max(float(d.confidence), 0.0), 1.0)
    quotes = [e.quote for e in d.evidence]
    return {"diagnosis": d.model_dump(), "grounding": grounding_score(quotes, outputs)}


def propose(state: State) -> dict:
    d = state["diagnosis"]
    deployment = d.get("deployment") or alert_summary(state["alert"]).get("deployment")
    if d["category"] == "unknown":
        action = ProposedAction(kind="none", namespace=d["namespace"], deployment=deployment,
                                summary="Root cause unknown; a human should investigate.")
    else:
        llm = settings.get_llm().with_structured_output(ProposedAction, method="function_calling")
        action = llm.invoke([
            SystemMessage(PROPOSE_SYSTEM),
            HumanMessage(PROPOSE_USER.format(diagnosis=json.dumps(d, indent=2),
                                             namespace=d["namespace"], deployment=deployment)),
        ]) or ProposedAction(kind="none", summary="Model returned no proposal.")
    return {"action": sanitize_action(action.model_dump(), settings.ALLOWED_NAMESPACES)}


def approval(state: State) -> dict:
    """Pauses the run. LangGraph re-runs this node from the top on resume, so nothing
    before interrupt() may have side effects."""
    decision = interrupt({
        "question": "Approve this fix? A human applies it; the agent never changes the cluster.",
        "alert": alert_summary(state["alert"]),
        "diagnosis": state["diagnosis"],
        "grounding": state.get("grounding"),
        "action": state["action"],
    })
    if isinstance(decision, bool):
        decision = {"approved": decision}
    return {"decision": {
        "approved": bool(decision.get("approved")),
        "by": decision.get("by", "unknown"),
        "comment": decision.get("comment", ""),
    }}


def approved(state: State) -> dict:
    a = state["action"]
    log.info("APPROVED %s %s/%s by %s; apply by hand: %s", a["kind"], a.get("namespace"),
             a.get("deployment"), state["decision"]["by"], a.get("commands"))
    return {"outcome": "approved"}


def escalate(state: State) -> dict:
    reason = escalation_reason(state, settings.MIN_CONFIDENCE, settings.MIN_GROUNDING) or "unspecified"
    alert = alert_summary(state["alert"])
    d = state.get("diagnosis") or {}
    log.warning("ESCALATE %s %s/%s: %s | diagnosis: %s", alert.get("alertname"),
                alert.get("namespace"), alert.get("deployment") or alert.get("pod"),
                reason, d.get("root_cause", "none"))
    return {"outcome": "escalated", "escalation_reason": reason}


# ---------- routing ----------

def route_triage(state: State) -> str:
    return "escalate" if state.get("escalation_reason") else "gather"


def route_gather(state: State) -> str:
    calls = getattr(state["messages"][-1], "tool_calls", None) or []
    if should_run_tools(len(calls), state.get("tool_calls_used", 0), settings.MAX_TOOL_CALLS):
        return "tools"
    return "diagnose"


def route_diagnose(state: State) -> str:
    return "propose" if state.get("diagnosis") else "escalate"


def route_propose(state: State) -> str:
    reason = escalation_reason(state, settings.MIN_CONFIDENCE, settings.MIN_GROUNDING)
    return "escalate" if reason else "approval"


def route_approval(state: State) -> str:
    return "approved" if state["decision"]["approved"] else "escalate"


def build_graph(checkpointer=None):
    g = StateGraph(State)
    for name, fn in [("triage", triage), ("gather", gather), ("tools", tools),
                     ("diagnose", diagnose), ("propose", propose), ("approval", approval),
                     ("approved", approved), ("escalate", escalate)]:
        g.add_node(name, fn)
    g.add_edge(START, "triage")
    g.add_conditional_edges("triage", route_triage, ["gather", "escalate"])
    g.add_conditional_edges("gather", route_gather, ["tools", "diagnose"])
    g.add_edge("tools", "gather")
    g.add_conditional_edges("diagnose", route_diagnose, ["propose", "escalate"])
    g.add_conditional_edges("propose", route_propose, ["approval", "escalate"])
    g.add_conditional_edges("approval", route_approval, ["approved", "escalate"])
    g.add_edge("approved", END)
    g.add_edge("escalate", END)
    return g.compile(checkpointer=checkpointer or InMemorySaver())