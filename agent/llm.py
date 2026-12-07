"""Model and agent settings.

Everything is read from the environment: .env on the laptop, a Kubernetes Secret in
the cluster. load_dotenv() never overrides variables that are already set, so in the
cluster (no .env file) it does nothing.
"""
from __future__ import annotations

import os
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()

MAX_TOOL_CALLS = int(os.getenv("MAX_TOOL_CALLS", "8"))
MIN_CONFIDENCE = float(os.getenv("MIN_CONFIDENCE", "0.6"))
MIN_GROUNDING = float(os.getenv("MIN_GROUNDING", "0.5"))
ALLOWED_NAMESPACES = {
    ns.strip() for ns in os.getenv("ALLOWED_NAMESPACES", "scenarios").split(",") if ns.strip()
}


@lru_cache(maxsize=None)
def get_llm(model: str | None = None):
    """One chat model for every node. LLM_MODEL is '<provider>:<model id>', for example
    openai:gpt-4.1-mini (needs langchain-openai and OPENAI_API_KEY)."""
    from langchain.chat_models import init_chat_model

    model = model or os.getenv("LLM_MODEL", "openai:gpt-4.1-mini")

    kwargs: dict = {
        "max_tokens": int(os.getenv("LLM_MAX_TOKENS", "2048")),
        "max_retries": 3,
        "timeout": 120,
    }
    temperature = os.getenv("LLM_TEMPERATURE", "0").strip().lower()
    if temperature not in ("", "none"):  # some reasoning models reject a temperature
        kwargs["temperature"] = float(temperature)
    return init_chat_model(model, **kwargs)