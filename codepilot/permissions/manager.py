"""PermissionManager: single choke point that every side effect passes through."""
from __future__ import annotations

from ..security.audit import AuditLog
from ..utils.errors import PermissionDenied, UserDeclined
from .approvals import ALWAYS, YES, ApprovalRequest, Approver, deny_all
from .policy import Policy, classify_command


class PermissionManager:
    def __init__(self, policy: Policy, approver: Approver = deny_all, audit: AuditLog | None = None):
        self.policy = policy
        self.approver = approver
        self.audit = audit or AuditLog(None)
        self._session_grants: set[str] = set()

    @property
    def mode(self) -> str:
        return self.policy.mode

    def set_mode(self, mode: str) -> None:
        """Only callable from user-driven code (CLI), never exposed as a tool."""
        self.policy = Policy(mode, self.policy.custom, self.policy.trusted_commands)
        self._session_grants.clear()

    def decision(self, category: str) -> str:
        return self.policy.decide(category)

    def authorize(self, category: str, summary: str, detail: str = "", *, dangerous: bool = False,
                  warnings: tuple[str, ...] = (), trusted: bool = False) -> None:
        """Raise PermissionDenied/UserDeclined unless the action is allowed."""
        decision = self.policy.decide(category)
        if decision == "deny":
            self.audit.record("permission_denied", category=category, summary=summary, mode=self.mode)
            raise PermissionDenied(f"Denied by {self.mode} mode: '{category}' actions are not permitted.")
        if decision == "allow" and not dangerous:
            self.audit.record("auto_allowed", category=category, summary=summary)
            return
        if not dangerous and (category in self._session_grants or trusted):
            self.audit.record("session_allowed", category=category, summary=summary)
            return
        destructive = dangerous or category == "delete"
        answer = self.approver(ApprovalRequest(category, summary, detail, dangerous, warnings,
                                               allow_always=not destructive))
        if answer == ALWAYS and not destructive:
            self._session_grants.add(category)
            answer = YES
        if answer != YES:
            self.audit.record("user_declined", category=category, summary=summary)
            raise UserDeclined(f"User declined: {summary}")
        self.audit.record("user_approved", category=category, summary=summary, dangerous=dangerous)

    def authorize_command(self, command: str) -> str:
        """Classify + authorize a shell command. Returns its category."""
        cc = classify_command(command)
        trusted = (not cc.dangerous) and self.policy.is_trusted_command(command)
        warnings = tuple(f"DANGEROUS: {r}" for r in cc.reasons)
        self.authorize(cc.category, f"run command: {command}", command, dangerous=cc.dangerous,
                       warnings=warnings, trusted=trusted)
        return cc.category
