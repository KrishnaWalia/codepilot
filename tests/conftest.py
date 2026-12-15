"""Shared fixtures: isolated home, scripted fake provider, runtime factory."""
from __future__ import annotations

import json
import sys
from typing import Any

import pytest

from codepilot.agent.orchestrator import build_runtime
from codepilot.config import load_settings
from codepilot.permissions.approvals import ScriptedApprover
from codepilot.providers.base import ChatResponse, ModelInfo, Provider, ToolCall, Usage
from codepilot.storage.sessions import SessionStore


@pytest.fixture(autouse=True)
def isolate_home(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEPILOT_HOME", str(tmp_path / "home"))
    for var in (
        "HF_TOKEN", "HF_MODEL", "HF_PROVIDER", "CODEPILOT_MODE",
        "CODEPILOT_PROVIDER", "CODEPILOT_BASE_URL", "CODEPILOT_MODEL",
        "GROQ_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "CODEPILOT_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def ws(tmp_path):
    d = tmp_path / "project"
    d.mkdir()
    return d


def tc(name: str, call_id: str | None = None, **args: Any) -> ToolCall:
    return ToolCall(call_id or f"c_{name}_{abs(hash(json.dumps(args, sort_keys=True))) % 10**6}", name, json.dumps(args))


def reply(content: str = "", calls: list[ToolCall] | None = None, usage: bool = True) -> ChatResponse:
    return ChatResponse(content, calls or [], Usage(10, 5) if usage else None, "tool_calls" if calls else "stop")


class FakeProvider(Provider):
    """Replays a script. Items may be ChatResponse, or an Exception instance to raise."""
    name = "fake"

    def __init__(self, script: list[Any], model: str = "fake-model"):
        self.script = list(script)
        self.model = model
        self.calls: list[dict[str, Any]] = []

    def chat(self, messages, tools=None, on_text=None, stream=True):
        self.calls.append({"messages": json.loads(json.dumps(messages)), "tools": tools})
        if not self.script:
            raise AssertionError("FakeProvider script exhausted")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        if on_text and item.content and tools is not None:
            on_text(item.content)
        return item

    def list_models(self, limit: int = 25):
        return [ModelInfo("fake-model", "fake", availability="live")]

    def check_connection(self):
        return True, "fake ok"


def pycmd(code: str) -> str:
    """Shell command that runs Python code with the current interpreter (PowerShell- and sh-safe)."""
    exe = sys.executable
    if sys.platform.startswith("win"):
        return f'& "{exe}" -c "{code}"'
    return f'"{exe}" -c "{code}"'


@pytest.fixture
def make_runtime(ws):
    def factory(script, answers=None, mode="developer", default_answer="no", persistence=False, **over):
        settings = load_settings(ws, mode=mode, persistence=persistence, **over)
        settings.token = "hf_test_token_value_1234567890"
        approver = ScriptedApprover(answers or [], default_answer)
        provider = FakeProvider(script)
        store = SessionStore(":memory:", enabled=persistence) if persistence else SessionStore(":memory:", enabled=False)
        rt = build_runtime(settings, approver=approver, provider=provider, store=store)
        return rt, provider, approver
    return factory
