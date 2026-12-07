"""Structured outputs of the agent. The graph stores them as plain dicts (model_dump())
so the state stays JSON-friendly for the Postgres checkpointer and the API."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Category = Literal[
    "oom", "crashloop", "config", "probe", "image_pull", "scheduling", "other", "unknown"
]

ActionKind = Literal[
    "increase_memory_limit",
    "fix_env_var",
    "fix_configmap",
    "fix_probe",
    "fix_image",
    "rollback",
    "restart",
    "scale",
    "none",
]


class Evidence(BaseModel):
    """One piece of evidence: which tool showed it, and the exact text it showed."""

    source: str = Field(description="Tool that returned it, e.g. describe_pod or get_pod_events")
    quote: str = Field(description="Exact text copied from that tool's output, with no label added")


class Diagnosis(BaseModel):
    """Root-cause diagnosis of a Kubernetes alert, backed by quoted evidence."""

    root_cause: str = Field(description="1-2 sentences naming the underlying cause, not the symptom")
    category: Category = Field(description="Root-cause category")
    namespace: str = Field(description="Namespace of the affected workload")
    deployment: str | None = Field(default=None, description="Affected Deployment, if known")
    evidence: list[Evidence] = Field(
        description="2-5 pieces of evidence from the tool output that prove the cause"
    )
    # No ge/le bounds: some providers reject them in tool schemas. The graph clamps it.
    confidence: float = Field(description="0.0 to 1.0")


class ProposedAction(BaseModel):
    """One fix for a human to review and apply. The agent never applies it."""

    kind: ActionKind = Field(description="The single action that removes the root cause")
    namespace: str | None = Field(default=None, description="Namespace of the workload to change")
    deployment: str | None = Field(default=None, description="Deployment to change")
    summary: str = Field(description="What to change and why, in 1-3 plain sentences")
    commands: list[str] = Field(
        default_factory=list,
        description="1-3 kubectl commands a human would run, each with -n <namespace>",
    )
    risk: Literal["low", "medium", "high"] = Field(default="medium")