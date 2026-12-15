"""Provider factory, presets, and a persistent record of *observed* model capabilities."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..utils.errors import ProviderError
from .base import ModelInfo, Provider

PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "groq": {
        "env_var": "GROQ_API_KEY",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "signup_url": "https://console.groq.com/keys",
        "note": "free developer tier (rate-limited)",
    },
    "openrouter": {
        "env_var": "OPENROUTER_API_KEY",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "openrouter/free",
        "signup_url": "https://openrouter.ai/keys",
        "extra_headers": {
            "HTTP-Referer": "https://github.com/KrishnaWalia/codepilot",
            "X-Title": "CodePilot",
        },
        "note": "free :free models (daily request limit)",
    },
    "gemini": {
        "env_var": "GEMINI_API_KEY",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-2.5-flash",
        "signup_url": "https://aistudio.google.com/apikey",
        "note": "free Google AI Studio tier (rate-limited)",
    },
    "huggingface": {
        "env_var": "HF_TOKEN",
        "base_url": "",
        "default_model": "Qwen/Qwen2.5-Coder-32B-Instruct",
        "signup_url": "https://huggingface.co/settings/tokens/new?preset=inference",
        "note": "requires HF PRO or pre-paid credits",
    },
    "openai-compatible": {
        "env_var": "OPENAI_API_KEY",
        "base_url": "",
        "default_model": "",
        "signup_url": "",
        "note": "any remote HTTPS OpenAI-compatible API",
    },
}

PROVIDERS = tuple(PROVIDER_PRESETS.keys())


def create_provider(name: str, *, token: str, model: str, base_url: str = "", **kwargs: Any) -> Provider:
    """Instantiate a provider. Add new providers here; nothing else needs to change."""
    if name == "huggingface":
        from .huggingface import HuggingFaceProvider
        return HuggingFaceProvider(token, model, **kwargs)
    if name in ("groq", "openrouter", "gemini", "openai-compatible"):
        from .openai_compat import OpenAICompatibleProvider
        preset = PROVIDER_PRESETS[name]
        kwargs.pop("hf_provider", None)
        resolved_url = base_url.strip() or preset["base_url"]
        extra_headers = dict(preset.get("extra_headers") or {})
        if kwargs.get("extra_headers"):
            extra_headers.update(kwargs.pop("extra_headers"))
        return OpenAICompatibleProvider(
            token,
            model,
            base_url=resolved_url,
            name=name,
            extra_headers=extra_headers,
            **kwargs,
        )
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
