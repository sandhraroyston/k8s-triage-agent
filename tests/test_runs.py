"""RunService against a tiny real LangGraph graph with InMemorySaver: real interrupts and
state snapshots, but no model calls, no cluster tools and no Postgres."""
from __future__ import annotations

import threading
import time
from typing import TypedDict

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from agent.runs import STOPPED_DETAIL, RunConflict, RunNotFound, RunService

GATE = threading.Event()  # holds a "slow" run inside its first node
T1, T2 = "2026-12-07T10:00:00Z", "2026-12-07T10:05:00Z"   # first firing, re-fire after a flap


class S(TypedDict, total=False):
    alert: dict
    messages: list
    tool_calls_used: int
    diagnosis: dict
    decision: dict
    outcome: str
    escalation_reason: str


def work(state: S) -> dict:
    mode = state["alert"]["labels"].get("mode")
    if mode == "boom":
        raise RuntimeError("model timeout")
    if mode == "slow":
        GATE.wait(timeout=5)
    return {"diagnosis": {"category": "crashloop"}}


def approval(state: S) -> dict:
    return {"decision": interrupt({"question": "approve?"})}


def build():
    g = StateGraph(S)
    g.add_node("work", work)
    g.add_node("approval", approval)
    g.add_node("approved", lambda s: {"outcome": "approved"})
    g.add_node("escalate", lambda s: {"outcome": "escalated", "escalation_reason": "rejected"})
    g.add_edge(START, "work")
    g.add_edge("work", "approval")
    g.add_conditional_edges(
        "approval", lambda s: "approved" if s["decision"]["approved"] else "escalate",
        ["approved", "escalate"])
    g.add_edge("approved", END)
    g.add_edge("escalate", END)
    return g.compile(checkpointer=InMemorySaver())


def memory_threads(graph):
    """find_threads for InMemorySaver: the same job threads_for_fingerprint does in Postgres."""
    def find(fingerprint: str) -> list[str]:
        ids = {c.config["configurable"]["thread_id"] for c in graph.checkpointer.list(None)}
        return sorted(t for t in ids if t.startswith(f"{fingerprint}-"))
    return find


def service(graph) -> RunService:
    return RunService(graph, trace=False, find_threads=memory_threads(graph))


def alert(fp: str, mode: str = "", starts: str = T1) -> dict:
    return {"status": "firing", "fingerprint": fp, "startsAt": starts,
            "labels": {"alertname": "PodCrashLooping", "namespace": "scenarios", "mode": mode}}


def settle(svc: RunService, thread_id: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        s = svc.status(thread_id)
        if s["status"] != "running":
            return s
        time.sleep(0.01)
    raise AssertionError(f"{thread_id} still running")


@pytest.fixture
def svc():
    GATE.clear()
    yield service(build())
    GATE.set()  # never leave a slow run blocked


def test_pauses_at_approval_then_approve_finishes(svc):
    tid, started, reason = svc.start(alert("a1"))
    assert started and reason is None and tid == f"a1-{T1}"
    s = settle(svc, tid)
    assert s["status"] == "awaiting_approval"
    assert s["current_node"] == "approval"
    assert s["pending_interrupt"] == {"question": "approve?"}
    done = svc.resume(tid, {"approved": True, "by": "test", "comment": ""})
    assert done["status"] == "approved" and done["pending_interrupt"] is None


def test_reject_escalates(svc):
    tid, _, _ = svc.start(alert("a2"))
    settle(svc, tid)
    done = svc.resume(tid, {"approved": False, "by": "test", "comment": "no"})
    assert done["status"] == "escalated"
    assert done["decision"] == {"approved": False, "by": "test", "comment": "no"}


def test_duplicate_start_skipped_while_running_and_after(svc):
    tid, started, _ = svc.start(alert("a3", mode="slow"))
    assert started
    assert svc.start(alert("a3", mode="slow")) == (tid, False, "already running")
    GATE.set()
    settle(svc, tid)
    assert svc.start(alert("a3", mode="slow")) == (tid, False, "already stored")


def test_resume_conflicts_and_not_found(svc):
    with pytest.raises(RunNotFound):
        svc.resume("nope", {"approved": True})
    tid, _, _ = svc.start(alert("a4"))
    settle(svc, tid)
    svc._claim(tid)                                   # simulate a resume already in progress
    with pytest.raises(RunConflict, match="busy"):
        svc.resume(tid, {"approved": True})
    svc._release(tid)
    svc.resume(tid, {"approved": True})
    with pytest.raises(RunConflict, match="not waiting"):
        svc.resume(tid, {"approved": True})           # already finished


def test_failed_then_stopped_after_restart(svc):
    tid, _, _ = svc.start(alert("a5", mode="boom"))
    s = settle(svc, tid)
    assert s["status"] == "failed"
    assert s["error"] == "RuntimeError: model timeout"
    restarted = service(svc.graph)                    # new process: in-memory errors gone
    s = restarted.status(tid)
    assert s["status"] == "stopped" and s["error"] == STOPPED_DETAIL
    assert s["current_node"] == "work"


def test_status_not_found(svc):
    with pytest.raises(RunNotFound):
        svc.status("nope")


# ---------- flapping alerts: same fingerprint, new startsAt ----------

def test_flap_while_awaiting_approval_is_skipped(svc):
    first, _, _ = svc.start(alert("a6"))
    assert settle(svc, first)["status"] == "awaiting_approval"
    second, started, reason = svc.start(alert("a6", starts=T2))
    assert second == f"a6-{T2}" and not started
    assert reason == f"open run {first}"


def test_flap_while_first_run_is_running_is_skipped(svc):
    first, _, _ = svc.start(alert("a7", mode="slow"))
    second, started, reason = svc.start(alert("a7", starts=T2))
    assert not started and reason == f"open run {first}"
    GATE.set()
    settle(svc, first)


def test_flap_after_first_run_finished_starts(svc):
    first, _, _ = svc.start(alert("a8"))
    settle(svc, first)
    svc.resume(first, {"approved": True, "by": "test", "comment": ""})
    second, started, reason = svc.start(alert("a8", starts=T2))
    assert second == f"a8-{T2}" and started and reason is None
    assert settle(svc, second)["status"] == "awaiting_approval"


def test_flap_after_failed_or_stopped_starts(svc):
    first, _, _ = svc.start(alert("a9", mode="boom"))
    assert settle(svc, first)["status"] == "failed"
    _, started, _ = svc.start(alert("a9", starts=T2))            # failed does not block
    assert started
    settle(svc, f"a9-{T2}")

    gone, _, _ = svc.start(alert("b1", mode="boom"))
    settle(svc, gone)
    restarted = service(svc.graph)
    assert restarted.status(gone)["status"] == "stopped"
    _, started, _ = restarted.start(alert("b1", starts=T2))      # stopped does not block
    assert started
    settle(restarted, f"b1-{T2}")
