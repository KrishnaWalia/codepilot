"""Approval requests and approvers."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

YES, NO, ALWAYS = "yes", "no", "always"


@dataclass
class ApprovalRequest:
    category: str
    summary: str
    detail: str = ""        # diff or full command text shown to the user
    dangerous: bool = False
    warnings: tuple[str, ...] = ()
    allow_always: bool = True


Approver = Callable[[ApprovalRequest], str]


def deny_all(_: ApprovalRequest) -> str:
    """Default approver: fail closed when no interactive user is present."""
    return NO


class ScriptedApprover:
    """Deterministic approver for tests/automation: answers in order, then ``default``."""

    def __init__(self, answers: list[str] | None = None, default: str = NO):
        self.answers = list(answers or [])
        self.default = default
        self.requests: list[ApprovalRequest] = []

    def __call__(self, request: ApprovalRequest) -> str:
        self.requests.append(request)
        return self.answers.pop(0) if self.answers else self.default
