"""End-to-end agent integration tests wired through OpenAICompatibleProvider."""
from __future__ import annotations

import io
import json
import urllib.error

from codepilot.agent.orchestrator import build_runtime
from codepilot.agent.state import Outcome
from codepilot.config import load_settings
from codepilot.permissions.approvals import ScriptedApprover
from codepilot.providers.openai_compat import OpenAICompatibleProvider
from codepilot.storage.sessions import SessionStore

from conftest import pycmd


class _FakeHttpResp:
    def __init__(self, body: bytes | list[bytes]):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self) -> bytes:
        return b"".join(self._body) if isinstance(self._body, list) else self._body

    def __iter__(self):
        return iter(self._body if isinstance(self._body, list) else self._body.splitlines(keepends=True))


def _sse_tool(call_id: str, name: str, arguments: dict, pt: int = 10, ct: int = 5) -> list[bytes]:
    args_str = json.dumps(arguments)
    half = max(1, len(args_str) // 2)
    c1 = {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": call_id, "function": {"name": name, "arguments": args_str[:half]}}]}}]}
    c2 = {
        "choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": args_str[half:]}}]}, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": pt, "completion_tokens": ct},
    }
    return [
        f"data: {json.dumps(c1)}\n\n".encode(),
        f"data: {json.dumps(c2)}\n\n".encode(),
        b"data: [DONE]\n\n",
    ]


def _sse_text(text: str, pt: int = 12, ct: int = 6) -> list[bytes]:
    c1 = {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}], "usage": {"prompt_tokens": pt, "completion_tokens": ct}}
    return [f"data: {json.dumps(c1)}\n\n".encode(), b"data: [DONE]\n\n"]


def test_openai_compat_agent_streaming_multi_turn(ws):
    (ws / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    verify_cmd = pycmd("import app; assert app.VALUE == 2; print('ok-v2')")
    responses = [
        _FakeHttpResp(_sse_tool("c1", "read_file", {"path": "app.py"})),
        _FakeHttpResp(_sse_tool("c2", "edit_file", {"path": "app.py", "old_string": "VALUE = 1", "new_string": "VALUE = 2"})),
        _FakeHttpResp(_sse_tool("c3", "run_command", {"command": verify_cmd})),
        _FakeHttpResp(_sse_text("Updated VALUE to 2 and verified.")),
    ]
    requests = []

    def opener(req, timeout):
        requests.append(json.loads(req.data.decode()))
        return responses.pop(0)

    provider = OpenAICompatibleProvider(
        "gsk_test_token_value_1234567890",
        "llama-3.3-70b-versatile",
        base_url="https://api.groq.com/openai/v1",
        name="groq",
        opener=opener,
    )
    settings = load_settings(ws, provider="groq", model="llama-3.3-70b-versatile", persistence=False)
    settings.token = "gsk_test_token_value_1234567890"
    rt = build_runtime(
        settings,
        approver=ScriptedApprover(default="yes"),
        provider=provider,
        store=SessionStore(":memory:", enabled=False),
    )

    state = rt.run("change VALUE to 2 and verify")
    assert state.outcome == Outcome.COMPLETED, state.reason
    assert (ws / "app.py").read_text(encoding="utf-8") == "VALUE = 2\n"
    assert rt.total_tool_calls == 3 and rt.total_prompt_tokens == 42 and rt.total_completion_tokens == 21
    assert any("ok-v2" in m.get("content", "") for m in requests[-1]["messages"] if m.get("role") == "tool")


def test_openai_compat_agent_structured_fallback(ws):
    (ws / "note.txt").write_text("fallback-ok\n", encoding="utf-8")
    err_body = b'{"error":{"message":"tool calling is not supported for this model"}}'
    err_400 = urllib.error.HTTPError("https://api.example.com/v1/chat/completions", 400, "Bad Request", {}, io.BytesIO(err_body))
    step2 = json.dumps({"choices": [{"message": {"content": json.dumps({"tool_calls": [{"name": "read_file", "arguments": {"path": "note.txt"}}]})}, "finish_reason": "stop"}]}).encode()
    step3 = json.dumps({"choices": [{"message": {"content": json.dumps({"final": "The note contains fallback-ok."})}, "finish_reason": "stop"}]}).encode()

    outcomes = [err_400, _FakeHttpResp(step2), _FakeHttpResp(step3)]
    requests = []

    def opener(req, timeout):
        requests.append(json.loads(req.data.decode()))
        item = outcomes.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    provider = OpenAICompatibleProvider(
        "sk-custom_token_value_1234567890",
        "custom-no-tools-model",
        base_url="https://api.example.com/v1",
        name="openai-compatible",
        opener=opener,
    )
    settings = load_settings(ws, provider="openai-compatible", base_url="https://api.example.com/v1", model="custom-no-tools-model", persistence=False)
    settings.token = "sk-custom_token_value_1234567890"
    rt = build_runtime(
        settings,
        approver=ScriptedApprover(default="yes"),
        provider=provider,
        store=SessionStore(":memory:", enabled=False),
    )

    state = rt.run("read note.txt")
    assert rt.native_tools is False
    assert state.outcome == Outcome.COMPLETED
    assert "fallback-ok" in state.final_text
    assert "tools" in requests[0] and "tools" not in requests[1] and requests[1]["stream"] is False
