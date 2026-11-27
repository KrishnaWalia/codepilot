"""Agent state tracking and truthful outcome reporting."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from enum import Enum


class Outcome(str, Enum):
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    BLOCKED_APPROVAL = "blocked_by_approval"
    BLOCKED_PROVIDER = "blocked_by_provider"
    CANCELLED = "cancelled"


@dataclass
class AgentState:
    task: str = ""
    task_type: str = "general"
    iterations: int = 0
    tool_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    outcome: Outcome | None = None
    reason: str = ""
    final_text: str = ""
    declined: list[str] = field(default_factory=list)
    denied: list[str] = field(default_factory=list)
    errors: int = 0
    consecutive_failures: int = 0
    seen: Counter = field(default_factory=Counter)
    nudged_verification: bool = False
    empty_replies: int = 0
    started: float = 0.0
    tools_used: Counter = field(default_factory=Counter)

    def finish(self, outcome: Outcome, reason: str = "") -> None:
        self.outcome = outcome
        if reason:
            self.reason = reason


def build_report(state: AgentState, files_changed: list[str], commands: list[tuple[str, int | None]],
                 verifications: list[tuple[str, bool]]) -> str:
    """Facts only: everything here comes from recorded tool executions, never from model claims."""
    lines = [f"Status: {state.outcome.value if state.outcome else 'unknown'}"
             + (f" - {state.reason}" if state.reason else "")]
    lines.append(f"Iterations: {state.iterations}, tool calls: {state.tool_calls}"
                 + (f", tokens: {state.prompt_tokens + state.completion_tokens}" if state.prompt_tokens or state.completion_tokens else ""))
    lines.append("Files changed: " + (", ".join(files_changed) if files_changed else "none"))
    if commands:
        lines.append("Commands run: " + "; ".join(f"{c} (exit {code if code is not None else 'background'})"
                                                  for c, code in commands[-8:]))
    else:
        lines.append("Commands run: none")
    if verifications:
        lines.append("Verification: " + ", ".join(f"{k}={'passed' if ok else 'FAILED'}" for k, ok in verifications[-6:]))
    elif files_changed:
        lines.append("Verification: NOT run")
    if state.declined:
        lines.append("Declined by you: " + "; ".join(state.declined[:6]))
    if state.denied:
        lines.append("Blocked by policy: " + "; ".join(state.denied[:6]))
    return "\n".join(lines)
