"""Token estimation and context budgeting (no tokenizer download required)."""
from __future__ import annotations


def estimate_tokens(text: str) -> int:
    """Cheap heuristic (~4 chars/token). Good enough for budgeting, not billing."""
    return len(text) // 4 + 1


def messages_tokens(messages: list[dict]) -> int:
    total = 0
    for m in messages:
        total += estimate_tokens(str(m.get("content") or "")) + 4
        for tc in m.get("tool_calls") or []:
            total += estimate_tokens(tc["function"]["arguments"]) + estimate_tokens(tc["function"]["name"])
    return total


class ContextBudget:
    """Tracks how many tokens of retrieved context have been spent and what was left out."""

    def __init__(self, limit_tokens: int):
        self.limit = limit_tokens
        self.used = 0
        self.omitted: list[str] = []

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    def take(self, label: str, text: str) -> str | None:
        """Return ``text`` (possibly truncated) if budget allows, else None and record omission."""
        cost = estimate_tokens(text)
        if cost <= self.remaining:
            self.used += cost
            return text
        if self.remaining > 200:
            keep = self.remaining * 4
            self.used = self.limit
            self.omitted.append(f"{label} (truncated)")
            return text[:keep] + "\n... [truncated to fit context budget]"
        self.omitted.append(label)
        return None

    def warning(self) -> str:
        if not self.omitted:
            return ""
        return "Context budget reached; omitted: " + ", ".join(self.omitted[:10])
