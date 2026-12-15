"""Provider-independent interface. The agent only depends on these types."""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text, validated later by the tool registry


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class ChatResponse:
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: Usage | None = None
    finish_reason: str | None = None

    def assistant_message(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            msg["tool_calls"] = [
                {"id": t.id, "type": "function", "function": {"name": t.name, "arguments": t.arguments}}
                for t in self.tool_calls
            ]
        return msg


@dataclass
class ModelInfo:
    id: str
    provider: str
    tool_calling: str = "unknown"      # "yes" | "no" | "unknown" (only verified facts are "yes"/"no")
    streaming: str = "unknown"
    context_window: int | None = None  # only when verified
    availability: str = "unknown"      # "live" when discovered through the hub listing


class Provider(ABC):
    """Abstract chat provider. Implementations must never log credentials."""

    name: str = "base"
    model: str

    @abstractmethod
    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
             on_text: Callable[[str], None] | None = None, stream: bool = True) -> ChatResponse:
        """Send a conversation, optionally streaming text via ``on_text``."""

    @abstractmethod
    def list_models(self, limit: int = 25) -> list[ModelInfo]:
        """Discover available models (may raise ProviderError)."""

    @abstractmethod
    def check_connection(self) -> tuple[bool, str]:
        """Validate credentials without sending project data."""

    def check_model(self, model: str | None = None) -> tuple[bool, str]:
        """Check whether a model is accessible/served without consuming inference credits."""
        return True, "not checked by provider"

    def set_model(self, model: str) -> None:
        self.model = model


def parse_arguments(raw: str | dict | None) -> dict[str, Any]:
    """Decode tool-call arguments; raises ValueError for anything not a JSON object."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("Tool arguments must be a JSON object.")
    return value
