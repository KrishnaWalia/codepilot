"""Provider factory and a small persistent record of *observed* model capabilities."""
from __future__ import annotations

import json
from pathlib import Path

from ..utils.errors import ProviderError
from .base import ModelInfo, Provider

PROVIDERS = ("huggingface",)


def create_provider(name: str, *, token: str, model: str, **kwargs) -> Provider:
    """Instantiate a provider. Add new providers here; nothing else needs to change."""
    if name == "huggingface":
        from .huggingface import HuggingFaceProvider
        return HuggingFaceProvider(token, model, **kwargs)
    raise ProviderError(f"Unknown provider '{name}'. Available: {', '.join(PROVIDERS)}", "bad_request")


class ModelRegistry:
    """Remembers capabilities only after they were actually observed (never guessed)."""

    def __init__(self, path: Path | None):
        self.path = path
        self._data: dict[str, dict[str, str]] = {}
        if path and path.exists():
            try:
                self._data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._data = {}

    def get(self, provider: str, model: str) -> ModelInfo:
        rec = self._data.get(f"{provider}:{model}", {})
        return ModelInfo(model, provider, rec.get("tool_calling", "unknown"), rec.get("streaming", "unknown"))

    def observe(self, provider: str, model: str, **facts: str) -> None:
        self._data.setdefault(f"{provider}:{model}", {}).update(facts)
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            except OSError:
                pass

    def merge(self, discovered: list[ModelInfo]) -> list[ModelInfo]:
        out = []
        for m in discovered:
            known = self.get(m.provider, m.id)
            m.tool_calling, m.streaming = known.tool_calling, known.streaming
            out.append(m)
        return out
