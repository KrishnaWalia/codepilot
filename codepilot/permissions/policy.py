"""Permission policy: modes, categories and command classification.

The policy lives in code and user-owned config. The model can never change it,
and repository-level config is not allowed to loosen it.
"""
from __future__ import annotations

import re
import shlex
from dataclasses import dataclass, field

CATEGORIES = ("read", "write", "delete", "command", "install", "git_write", "network")
DECISIONS = ("allow", "ask", "deny")
MODES = ("safe", "developer", "custom")

_DEFAULTS = {
    "safe": {"read": "allow", "write": "deny", "delete": "deny", "command": "deny",
             "install": "deny", "git_write": "deny", "network": "deny"},
    "developer": {"read": "allow", "write": "ask", "delete": "ask", "command": "ask",
                  "install": "ask", "git_write": "ask", "network": "ask"},
}

_DANGEROUS = [
    (r"\brm\s+(-[a-z]*r[a-z]*f|-[a-z]*f[a-z]*r|-rf|-fr)\b", "recursive forced delete"),
    (r"\brm\s+-[a-z]*r", "recursive delete"),
    (r"\b(del|erase)\s+.*(/s|/q)", "bulk delete"),
    (r"\bremove-item\b.*-recurse", "recursive delete"),
    (r"\brmdir\s+.*(/s)", "recursive delete"),
    (r"\bformat\s+[a-z]:", "disk format"),
    (r"\bmkfs\b|\bdd\s+if=", "disk write"),
    (r"\bgit\s+reset\s+--hard", "discards uncommitted work"),
    (r"\bgit\s+clean\b", "deletes untracked files"),
    (r"\bgit\s+push\b.*(--force|-f\b)", "force push"),
    (r"\bgit\s+checkout\s+(--\s+)?\.", "discards uncommitted work"),
    (r"\bgit\s+(rebase|filter-branch)\b", "history rewrite"),
    (r"(curl|wget|iwr|invoke-webrequest|irm)\b.*\|\s*(sh|bash|iex|invoke-expression|powershell|pwsh)", "pipes download into a shell"),
    (r"\b(sudo|runas)\b", "privilege elevation"),
    (r"\bchmod\s+-R\s+777|\bchown\s+-R", "recursive permission change"),
    (r":\(\)\s*\{", "fork bomb"),
    (r"\b(shutdown|reboot|halt)\b", "system power"),
    (r"\bset-executionpolicy\b", "changes execution policy"),
    (r">\s*/dev/sd|\breg\s+(delete|add)\b", "system modification"),
]
_INSTALL = re.compile(
    r"\b(npm|pnpm|yarn|bun)\s+(install|i|add|ci)\b|\bpip3?\s+install\b|\bpython[\d.]*\s+-m\s+pip\s+install\b|"
    r"\buv\s+(add|pip\s+install|sync)\b|\bpoetry\s+(add|install)\b|\bcargo\s+(add|install)\b|"
    r"\bgo\s+(get|install)\b|\bcomposer\s+(require|install)\b|\bgem\s+install\b|\bapt(-get)?\s+install\b|"
    r"\bbrew\s+install\b|\bwinget\s+install\b|\bchoco\s+install\b"
)
_NETWORK = re.compile(r"\b(curl|wget|ssh|scp|sftp|ftp|nc|ncat|telnet|invoke-webrequest|iwr|irm|invoke-restmethod|git\s+(clone|fetch|pull|push))\b", re.I)
_GIT_WRITE = re.compile(r"\bgit\s+(commit|push|merge|rebase|reset|checkout|switch|stash|tag|add|rm|mv|cherry-pick|revert|pull|branch\s+-[dDmM])\b")
_CHAIN = re.compile(r"[;&|`]|\$\(|\r|\n")


@dataclass
class CommandClass:
    category: str
    dangerous: bool = False
    reasons: list[str] = field(default_factory=list)


def classify_command(command: str) -> CommandClass:
    """Classify a shell command. Dangerous commands can never be auto-approved."""
    low = command.lower()
    reasons = [why for pat, why in _DANGEROUS if re.search(pat, low)]
    category = "command"
    if _INSTALL.search(low):
        category = "install"
    elif _GIT_WRITE.search(low):
        category = "git_write"
    elif _NETWORK.search(low):
        category = "network"
    return CommandClass(category, bool(reasons), reasons)


def is_simple_command(command: str) -> bool:
    """True if the command has no chaining/substitution (required for trusted-command matching)."""
    return not _CHAIN.search(command)


@dataclass
class Policy:
    mode: str = "developer"
    custom: dict[str, str] = field(default_factory=dict)
    trusted_commands: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"Unknown permission mode: {self.mode}")

    def decide(self, category: str) -> str:
        """Return allow/ask/deny. Unknown categories fail closed (deny)."""
        if category not in CATEGORIES:
            return "deny"
        if self.mode == "custom":
            value = self.custom.get(category, "ask" if category != "read" else "allow")
            return value if value in DECISIONS else "deny"
        return _DEFAULTS[self.mode][category]

    def is_trusted_command(self, command: str) -> bool:
        if not is_simple_command(command):
            return False
        try:
            norm = " ".join(shlex.split(command, posix=False))
        except ValueError:
            return False
        return any(norm == " ".join(t.split()) for t in self.trusted_commands)

    def describe(self) -> dict[str, str]:
        return {c: self.decide(c) for c in CATEGORIES}
