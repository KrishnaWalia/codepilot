"""Unit tests for the zero-dependency OpenAI-compatible remote provider."""
from __future__ import annotations

import io
import json
import urllib.error

import pytest

from codepilot.providers.openai_compat import OpenAICompatibleProvider, validate_remote_base_url
from codepilot.providers.registry import create_provider
from codepilot.utils.errors import ProviderError, ToolCallingUnsupported


class _Resp:
    def __init__(self, body: bytes | list[bytes], status: int = 200):
        self._body = body
        self.status = status
        self._idx = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return b"".join(self._body) if isinstance(self._body, list) else self._body

    def __iter__(self):
        lines = self._body if isinstance(self._body, list) else self._body.splitlines(keepends=True)
        return iter(lines)


def _http_err(status: int, body: str, headers: dict | None = None):
    return urllib.error.HTTPError("https://api.example.com/v1/chat/completions", status, body, headers or {}, io.BytesIO(body.encode()))


@pytest.mark.parametrize("bad_url", [
    "",
    "http://api.groq.com/openai/v1",
    "https://localhost:8000/v1",
    "https://127.0.0.1:11434/v1",
    "https://[::1]/v1",
    "https://sub.localhost/v1",
    "ftp://example.com/v1",
])
def test_rejects_non_https_and_local_urls(bad_url):
    with pytest.raises(ValueError):
        validate_remote_base_url(bad_url)
    with pytest.raises(ProviderError):
        OpenAICompatibleProvider("gsk_abcdefghijklmnopqrstuvwxyz0123", "m", base_url=bad_url)


def test_streaming_sse_text_and_tool_calls():
    chunks = [
        b'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n',
        b'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n',
        b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"tc1","function":{"name":"read_file","arguments":"{\\"pa"}}]}}]}\n\n',
        b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"th\\":\\"a.py\\"}"}}]},"finish_reason":"tool_calls"}],"usage":{"prompt_tokens":12,"completion_tokens":6}}\n\n',
        b"data: [DONE]\n\n",
    ]
    seen_req = []

    def opener(req, timeout):
        seen_req.append((req.full_url, json.loads(req.data.decode()), dict(req.header_items())))
        return _Resp(chunks)

    p = OpenAICompatibleProvider(
        "gsk_abcdefghijklmnopqrstuvwxyz0123",
        "llama-3.3-70b-versatile",
        base_url="https://api.groq.com/openai/v1/",
        name="groq",
        opener=opener,
    )
    streamed = []
    r = p.chat([{"role": "user", "content": "hi"}], tools=[{"type": "function"}], on_text=streamed.append)
    assert r.content == "Hello" and streamed == ["Hel", "lo"]
    assert r.tool_calls[0].name == "read_file" and json.loads(r.tool_calls[0].arguments) == {"path": "a.py"}
    assert r.usage.total == 18 and r.finish_reason == "tool_calls"
    assert seen_req[0][0] == "https://api.groq.com/openai/v1/chat/completions"
    assert "stream_options" not in seen_req[0][1]


def test_non_streaming_and_message_redaction():
    body = json.dumps({
        "choices": [{"message": {"content": "ok", "tool_calls": [{"id": "c1", "function": {"name": "list_directory", "arguments": "{}"}}]}, "finish_reason": "tool_calls"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 3},
    }).encode()
    sent = []

    def opener(req, timeout):
        sent.append(json.loads(req.data.decode()))
        return _Resp(body)

    p = OpenAICompatibleProvider("gsk_abcdefghijklmnopqrstuvwxyz0123", "m", base_url="https://api.groq.com/openai/v1", opener=opener)
    r = p.chat([{"role": "user", "content": "secret is gsk_abcdefghijklmnopqrstuvwxyz0123"}], stream=False)
    assert r.content == "ok" and r.tool_calls[0].name == "list_directory"
    assert "gsk_abcdef" not in sent[0]["messages"][0]["content"] and "[REDACTED]" in sent[0]["messages"][0]["content"]


def test_retry_and_error_classification():
    ok = json.dumps({"choices": [{"message": {"content": "recovered"}, "finish_reason": "stop"}]}).encode()
    outcomes = [_http_err(429, "rate limit", {"Retry-After": "2"}), _http_err(503, "busy"), _Resp(ok)]
    sleeps = []
    p = OpenAICompatibleProvider(
        "gsk_abcdefghijklmnopqrstuvwxyz0123",
        "m",
        base_url="https://api.groq.com/openai/v1",
        opener=lambda r, t: (_ for _ in ()).throw(outcomes.pop(0)) if isinstance(outcomes[0], Exception) else outcomes.pop(0),
        sleep=sleeps.append,
    )
    assert p.chat([{"role": "user", "content": "hi"}], stream=False).content == "recovered"
    assert sleeps == [2.0, sleeps[1]]

    p_tool = OpenAICompatibleProvider(
        "gsk_abcdefghijklmnopqrstuvwxyz0123", "m", base_url="https://api.groq.com/openai/v1",
        opener=lambda r, t: (_ for _ in ()).throw(_http_err(400, "tools are not supported")),
    )
    with pytest.raises(ToolCallingUnsupported):
        p_tool.chat([{"role": "user", "content": "hi"}], tools=[{"type": "function"}], stream=False)

    p_auth = OpenAICompatibleProvider(
        "gsk_abcdefghijklmnopqrstuvwxyz0123", "m", base_url="https://api.groq.com/openai/v1",
        opener=lambda r, t: (_ for _ in ()).throw(_http_err(401, "invalid api key gsk_abcdefghijklmnopqrstuvwxyz0123")),
    )
    with pytest.raises(ProviderError) as ei:
        p_auth.chat([{"role": "user", "content": "hi"}], stream=False)
    assert ei.value.kind == "auth" and "gsk_abcdef" not in str(ei.value)

    p_quota = OpenAICompatibleProvider(
        "gsk_abcdefghijklmnopqrstuvwxyz0123", "m", base_url="https://api.groq.com/openai/v1",
        opener=lambda r, t: (_ for _ in ()).throw(_http_err(402, "insufficient credits")),
    )
    with pytest.raises(ProviderError) as eq:
        p_quota.chat([{"role": "user", "content": "hi"}], stream=False)
    assert eq.value.kind == "quota"


def test_list_models_check_connection_check_model_and_factory():
    models_json = json.dumps({
        "data": [
            {"id": "anthropic/claude-3.5-sonnet"},
            {"id": "qwen/qwen-2.5-coder-32b-instruct:free"},
            {"id": "meta-llama/llama-3.3-70b-instruct:free"},
        ]
    }).encode()
    p = create_provider(
        "openrouter",
        token="sk-or-v1-abcdefghijklmnopqrstuvwxyz0123",
        model="openrouter/free",
        opener=lambda r, t: _Resp(models_json),
    )
    assert p.name == "openrouter" and p.base_url == "https://openrouter.ai/api/v1"
    listed = p.list_models(limit=10)
    assert listed[0].id == "openrouter/free"
    assert listed[1].id.endswith(":free")
    assert [m.id for m in p.list_models(limit=10, search="qwen")] == ["qwen/qwen-2.5-coder-32b-instruct:free"]
    assert p.check_connection()[0] is True
    assert p.check_model("openrouter/free")[0] is True
    assert p.check_model("missing/model")[0] is False

    groq = create_provider("groq", token="gsk_abcdefghijklmnopqrstuvwxyz0123", model="llama-3.3-70b-versatile")
    gemini = create_provider("gemini", token="AIzaSyABCDEFGHIJKLMNOPQRSTUVWXYZ123456", model="gemini-2.5-flash")
    custom = create_provider("openai-compatible", token="sk-abcdefghijklmnopqrstuvwxyz0123", model="custom", base_url="https://api.example.com/v1")
    assert groq.base_url == "https://api.groq.com/openai/v1"
    assert gemini.base_url == "https://generativelanguage.googleapis.com/v1beta/openai"
    assert custom.base_url == "https://api.example.com/v1"
