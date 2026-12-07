"""Langfuse tracing. Every graph run gets the Langfuse LangChain callback, and all runs
of one incident share a session (the thread_id), so the first run and the resume after
approval appear together. If the Langfuse keys are missing, tracing is skipped."""
from __future__ import annotations

import contextlib
import os


def langfuse_enabled() -> bool:
    return bool(os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY"))


def run_config(thread_id: str, tags: list[str], trace: bool = True) -> dict:
    config: dict = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": 40,  # 8 tool rounds = 16 steps, plus 7 other nodes
        # Older SDKs read trace attributes from these metadata keys.
        "metadata": {"langfuse_session_id": thread_id, "langfuse_tags": tags},
    }
    if trace and langfuse_enabled():
        from langfuse.langchain import CallbackHandler

        config["callbacks"] = [CallbackHandler()]
    return config


@contextlib.contextmanager
def trace_attributes(session_id: str, tags: list[str], name: str = "triage-run"):
    """Newer SDKs set session, tags and trace name with propagate_attributes()."""
    if not langfuse_enabled():
        yield
        return
    try:
        from langfuse import propagate_attributes
    except ImportError:
        yield
        return
    try:
        ctx = propagate_attributes(trace_name=name, session_id=session_id, tags=tags)
    except TypeError:
        ctx = propagate_attributes(session_id=session_id)
    with ctx:
        yield


def flush() -> None:
    """Send buffered traces before a short-lived script exits."""
    if langfuse_enabled():
        from langfuse import get_client

        get_client().flush()




# ---------- local usage counter (works with or without Langfuse) ----------

from langchain_core.callbacks import BaseCallbackHandler  # noqa: E402


class UsageCounter(BaseCallbackHandler):
    """Counts model calls and tokens for one run, so every saved run has its own numbers.
    Add it to config["callbacks"]; LangGraph passes it to every model call in the graph."""

    def __init__(self) -> None:
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    def on_llm_end(self, response, **kwargs) -> None:
        self.calls += 1
        for generations in response.generations:
            for g in generations:
                usage = getattr(getattr(g, "message", None), "usage_metadata", None) or {}
                self.input_tokens += usage.get("input_tokens", 0)
                self.output_tokens += usage.get("output_tokens", 0)

    def cost_usd(self) -> float:
        """Cost from the per-million-token prices in .env (defaults: gpt-4.1-mini)."""
        price_in = float(os.getenv("LLM_PRICE_INPUT_PER_M", "0.40"))
        price_out = float(os.getenv("LLM_PRICE_OUTPUT_PER_M", "1.60"))
        return round((self.input_tokens * price_in + self.output_tokens * price_out) / 1_000_000, 5)

    def as_dict(self) -> dict:
        return {"model_calls": self.calls, "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens, "cost_usd": self.cost_usd()}