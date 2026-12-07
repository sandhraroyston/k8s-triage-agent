"""Run service: start, inspect and resume agent runs. No HTTP here; api/main.py calls it.

- start(alert): runs the graph for one alert in a background thread, until it ends or
  pauses at approval. Skipped when the same thread_id is running or already stored (an
  Alertmanager repeat), or when another run for the same fingerprint is still running or
  awaiting approval (a flapping alert: it resolved and fired again with a new startsAt).
- status(thread_id): status, current node, diagnosis, proposed action, pending interrupt.
- resume(thread_id, decision): runs the rest of the graph in the caller's thread. Only
  approved or escalate run after approval; neither calls the model, so this is fast.

The running set is process-local, so the API must run as one uvicorn worker. Errors are
kept in memory only: after a restart, a run that stopped mid-way shows as "stopped".
"""
from __future__ import annotations

import contextlib
import logging
import threading
from typing import Any, Callable

from langgraph.types import Command

from agent.graph import alert_summary, initial_state, thread_id_for
from agent.tracing import UsageCounter, run_config, trace_attributes

log = logging.getLogger("triage.runs")

STOPPED_DETAIL = "stopped mid-run (error or process restart)"
OPEN_STATUSES = {"running", "awaiting_approval"}  # block a new run for the same fingerprint


class RunNotFound(Exception):
    """No stored state and nothing running for this thread_id."""


class RunConflict(Exception):
    """The run is busy, or there is no pending approval to resume."""


def _pending_interrupts(snapshot) -> list:
    """Values of the interrupts waiting for a human (empty if none)."""
    interrupts = getattr(snapshot, "interrupts", None)
    if interrupts is None:  # older LangGraph: interrupts live on the tasks
        interrupts = [i for t in snapshot.tasks for i in getattr(t, "interrupts", ())]
    return [getattr(i, "value", i) for i in interrupts]


class RunService:
    def __init__(self, graph, trace: bool = True, tag: str = "live",
                 find_threads: Callable[[str], list[str]] | None = None) -> None:
        """find_threads(fingerprint) lists stored thread_ids for that fingerprint
        (agent.store.threads_for_fingerprint in the API). Without it, only runs started
        in this process are checked for the same fingerprint."""
        self.graph = graph
        self.trace = trace
        self.tag = tag
        self.find_threads = find_threads or (lambda fingerprint: [])
        self._start_lock = threading.Lock()   # one start decision at a time
        self._lock = threading.Lock()
        self._running: set[str] = set()
        self._errors: dict[str, str] = {}        # thread_id -> "ErrorType: message"
        self._usage: dict[str, UsageCounter] = {}

    # ---------- helpers ----------

    def _claim(self, thread_id: str) -> bool:
        """Mark a thread as running. False if it already is (atomic, under the lock)."""
        with self._lock:
            if thread_id in self._running:
                return False
            self._running.add(thread_id)
            self._errors.pop(thread_id, None)
            return True

    def _release(self, thread_id: str) -> None:
        with self._lock:
            self._running.discard(thread_id)

    def _snapshot(self, thread_id: str):
        return self.graph.get_state({"configurable": {"thread_id": thread_id}})

    def _tags(self, alert: dict) -> list[str]:
        name = (alert.get("labels") or {}).get("alertname") or "unknown"
        return [self.tag, name]

    def _execute(self, thread_id: str, graph_input: Any, alert: dict) -> None:
        """Run the graph until it ends or pauses. Never raises: an error is logged with
        its traceback and kept for status(). Releases the thread when done."""
        tags = self._tags(alert)
        config = run_config(thread_id, tags, trace=self.trace)
        with self._lock:
            usage = self._usage.setdefault(thread_id, UsageCounter())
        config["callbacks"] = config.get("callbacks", []) + [usage]
        traced = trace_attributes(thread_id, tags) if self.trace else contextlib.nullcontext()
        try:
            with traced:
                self.graph.invoke(graph_input, config)
            log.info("run %s paused or finished", thread_id)
        except Exception as e:
            log.exception("run %s failed", thread_id)
            with self._lock:
                self._errors[thread_id] = f"{type(e).__name__}: {e}"
        finally:
            self._release(thread_id)

    # ---------- public ----------

    def _open_run(self, fingerprint: str, thread_id: str) -> str | None:
        """Another run for the same fingerprint that is still running or awaiting approval.
        Stopped, failed, approved and escalated runs do not block a new one."""
        prefix = f"{fingerprint}-"
        with self._lock:
            candidates = {t for t in self._running if t.startswith(prefix)}
        candidates.update(self.find_threads(fingerprint))
        candidates.discard(thread_id)
        for other in sorted(candidates):
            try:
                if self.status(other)["status"] in OPEN_STATUSES:
                    return other
            except RunNotFound:
                continue
        return None

    def start(self, alert: dict) -> tuple[str, bool, str | None]:
        """Start a run for one firing alert. Returns (thread_id, started, skip_reason).
        Start decisions are serialized by _start_lock: two alerts for one fingerprint
        arriving together cannot both see "no open run" and both start."""
        thread_id = thread_id_for(alert)
        fingerprint = alert.get("fingerprint", "nofp")   # same default as thread_id_for
        with self._start_lock:
            with self._lock:
                if thread_id in self._running:
                    return thread_id, False, "already running"
            if self._snapshot(thread_id).values:
                return thread_id, False, "already stored"      # Alertmanager repeat
            other = self._open_run(fingerprint, thread_id)
            if other:
                return thread_id, False, f"open run {other}"   # flapping alert
            if not self._claim(thread_id):
                return thread_id, False, "already running"
        log.info("run %s starting: %s", thread_id, alert_summary(alert))
        threading.Thread(
            target=self._execute, args=(thread_id, initial_state(alert), alert),
            name=f"run-{thread_id[:12]}", daemon=True,
        ).start()
        return thread_id, True, None

    def resume(self, thread_id: str, decision: dict) -> dict:
        """Resume a run paused at approval with {"approved", "by", "comment"}.
        Raises RunNotFound, or RunConflict if busy or not waiting for approval."""
        if not self._claim(thread_id):
            raise RunConflict("run is busy (running or being resumed)")
        try:
            snapshot = self._snapshot(thread_id)
            if not snapshot.values:
                raise RunNotFound(thread_id)
            if not _pending_interrupts(snapshot):
                raise RunConflict("run is not waiting for approval")
        except Exception:
            self._release(thread_id)
            raise
        log.info("run %s resumed: %s", thread_id, decision)
        self._execute(thread_id, Command(resume=decision), snapshot.values.get("alert") or {})
        return self.status(thread_id)

    def status(self, thread_id: str) -> dict:
        with self._lock:
            running = thread_id in self._running
            error = self._errors.get(thread_id)
            usage = self._usage.get(thread_id)
        snapshot = self._snapshot(thread_id)
        values = snapshot.values or {}
        if not values and not running and not error:
            raise RunNotFound(thread_id)

        interrupts = _pending_interrupts(snapshot) if values else []
        if running:
            status = "running"
        elif values.get("outcome"):
            status = values["outcome"]                # "approved" or "escalated"
        elif error:
            status = "failed"
        elif interrupts:
            status = "awaiting_approval"
        else:
            status = "stopped"                        # left over, no known error

        return {
            "thread_id": thread_id,
            "status": status,
            "current_node": snapshot.next[0] if snapshot.next else None,
            "alert": alert_summary(values["alert"]) if values.get("alert") else None,
            "diagnosis": values.get("diagnosis"),
            "grounding": values.get("grounding"),
            "action": values.get("action"),
            "pending_interrupt": interrupts[0] if interrupts else None,
            "decision": values.get("decision"),
            "outcome": values.get("outcome"),
            "escalation_reason": values.get("escalation_reason"),
            "tool_calls_used": values.get("tool_calls_used", 0),
            "error": error or (STOPPED_DETAIL if status == "stopped" else None),
            "usage": usage.as_dict() if usage else None,  # this process only
        }
