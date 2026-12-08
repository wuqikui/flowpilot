"""Agent state and plan structures for the LangGraph orchestration."""

from dataclasses import dataclass, field
from typing import Annotated, TypedDict


class RunStatus:
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    NEEDS_HUMAN = "needs_human"


@dataclass
class Step:
    """One planned action: a tool call (args may reference earlier outputs)."""

    tool: str
    args: dict = field(default_factory=dict)
    purpose: str = ""

    def as_dict(self) -> dict:
        return {"tool": self.tool, "args": self.args, "purpose": self.purpose}


@dataclass
class StepResult:
    tool: str
    ok: bool
    data: dict = field(default_factory=dict)
    error: str | None = None
    attempts: int = 1

    def as_dict(self) -> dict:
        return {
            "tool": self.tool,
            "ok": self.ok,
            "data": self.data,
            "error": self.error,
            "attempts": self.attempts,
        }


@dataclass
class Plan:
    intent: str
    steps: list[Step] = field(default_factory=list)
    rationale: str = ""

    def as_dict(self) -> dict:
        return {
            "intent": self.intent,
            "rationale": self.rationale,
            "steps": [s.as_dict() for s in self.steps],
        }


class AgentState(TypedDict, total=False):
    """Graph state. Fields without a reducer use last-value-wins semantics,
    which is what plan/intent/review/status need; only ``trace`` accumulates."""

    # inputs
    query: str
    thread_id: str
    # planning
    intent: dict  # IntentResult.as_dict()
    plan: dict  # Plan.as_dict()
    # execution (executor appends one entry per super-step)
    trace: Annotated[list[dict], lambda old, new: (old or []) + (new or [])]
    step_index: int
    # review & output
    review: dict
    status: str
    final_answer: str
    # extra context from planners (e.g. resolved entities)
    extras: dict
