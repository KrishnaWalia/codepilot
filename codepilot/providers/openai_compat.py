"""Zero-dependency OpenAI-compatible remote HTTPS provider (Groq, OpenRouter, Gemini, custom).

All inference remains remote over HTTPS; local/loopback server URLs are explicitly rejected.
"""
from __future__ import annotations

import ipaddress
import json
import random
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable

from ..security.secrets import redact, register_secret
from ..utils.errors import ProviderError, ToolCallingUnsupported
from .base import ChatResponse, ModelInfo, Provider, ToolCall, Usage

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
_RETRYABLE = {"rate_limit", "server", "timeout", "network"}


def validate_remote_base_url(url: str) -> str:
    """Validate that ``url`` is a remote https:// endpoint (rejects http:// and loopback hosts)."""
    raw = (url or "").strip().rstrip("/")
    if not raw:
        raise ValueError("Base URL is required for openai-compatible provider.")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        raise ValueError(f"Base URL must be a remote https:// URL: {raw}")
    host = parsed.hostname.lower()
    if host in _LOCAL_HOSTS or host.endswith(".localhost") or host.startswith("127."):
        raise ValueError(f"Local or loopback base URLs are not permitted (remote inference only): {raw}")
    try:
        if ipaddress.ip_address(host).is_loopback:
            raise ValueError(f"Loopback IP base URLs are not permitted (remote inference only): {raw}")
    except ValueError as exc:
        if "Loopback IP" in str(exc):
            raise
    return raw


_validate_base_url = validate_remote_base_url


def _parse_retry_after(headers: Any) -> float | None:
    if headers is None:
        return None
    try:
        raw = headers.get("retry-after") or headers.get("Retry-After")
        return float(raw) if raw is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


def classify_http_error(
    status: int | None,
    body: str,
    headers: Any = None,
    had_tools: bool = False,
    provider_name: str = "provider",
) -> ProviderError:
    text = redact(body)[:500]
    low = text.lower()
    retry_after = _parse_retry_after(headers)
    if status in (401, 403) or "invalid api key" in low or "unauthorized" in low:
        return ProviderError(
            f"{provider_name} authentication failed ({status or 'auth'}). Check your API key. Details: {text}",
            "auth",
        )
    if status == 402 or "insufficient_quota" in low or "credit" in low or "payment required" in low:
        return ProviderError(
            f"{provider_name} quota or credits exhausted ({status or 402}). Details: {text}",
            "quota",
        )
    if status == 429 or "rate limit" in low or "rate_limit" in low or "too many requests" in low:
        return ProviderError(f"{provider_name} rate limit reached. Details: {text}", "rate_limit", retry_after)
    if status == 404 or "not found" in low:
        return ProviderError(
            f"Model or endpoint not found on {provider_name}. Run `codepilot models` to see options. Details: {text}",
            "not_found",
        )
    if status in (400, 422):
        if had_tools and ("tool" in low or "function" in low):
            return ToolCallingUnsupported()
        return ProviderError(f"{provider_name} rejected the request: {text}", "bad_request")
    if status and status >= 500:
        return ProviderError(f"{provider_name} server error ({status}). {text}", "server", retry_after)
    return ProviderError(f"{provider_name} request failed ({status}). {text}", "unknown")


class OpenAICompatibleProvider(Provider):
    """Remote OpenAI-compatible chat-completions backend implemented with stdlib ``urllib.request``."""

    def __init__(
        self,
        token: str,
        model: str,
        *,
        base_url: str,
        name: str = "openai-compatible",
        timeout: float = 90.0,
        max_retries: int = 3,
        max_tokens: int = 4096,
        temperature: float = 0.2,
        extra_headers: dict[str, str] | None = None,
        opener: Callable[[urllib.request.Request, float], Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not token:
            raise ProviderError(f"API key for '{name}' is missing. Run `codepilot setup`.", "auth")
        try:
            self.base_url = validate_remote_base_url(base_url)
        except ValueError as exc:
            raise ProviderError(str(exc), "bad_request") from None
        register_secret(token)
        self.name = name
        self.model = model
        self._token = token
        self.timeout = timeout
        self.max_retries = max_retries
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.extra_headers = dict(extra_headers or {})
        self._opener = opener
        self._sleep = sleep

    # ---- HTTP transport -------------------------------------------------------------------
    def _open(self, method: str, path: str, payload: dict[str, Any] | None = None):
        url = f"{self.base_url}{path}"
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
            "User-Agent": "CodePilot/0.1",
            **self.extra_headers,
        }
        data: bytes | None = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        open_fn = self._opener or (lambda r, t: urllib.request.urlopen(r, timeout=t))
        try:
            return open_fn(req, self.timeout)
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                body = str(exc)
            err_headers = getattr(exc, "headers", None)
            try:
                exc.close()
            except Exception:  # noqa: BLE001
                pass
            raise classify_http_error(
                exc.code,
                body,
                err_headers,
                had_tools=bool(payload and payload.get("tools")),
                provider_name=self.name,
            ) from None
        except (TimeoutError, socket.timeout):
            raise ProviderError("The request timed out.", "timeout") from None
        except urllib.error.URLError as exc:
            reason = redact(str(exc.reason))[:300]
            if isinstance(exc.reason, (TimeoutError, socket.timeout)) or "timed out" in reason.lower():
                raise ProviderError("The request timed out.", "timeout") from None
            raise ProviderError(f"Network error: {reason}", "network") from None
        except (ConnectionError, OSError) as exc:
            raise ProviderError(f"Network error: {redact(str(exc))[:300]}", "network") from None

    @staticmethod
    def _scrub(message: dict[str, Any]) -> dict[str, Any]:
        out = dict(message)
        if isinstance(out.get("content"), str):
            out["content"] = redact(out["content"])
        if out.get("tool_calls"):
            out["tool_calls"] = [
                {**tc, "function": {**tc["function"], "arguments": redact(tc["function"]["arguments"])}}
                for tc in out["tool_calls"]
            ]
        return out

    @staticmethod
    def _args_to_text(args: Any) -> str:
        if args is None:
            return ""
        return args if isinstance(args, str) else json.dumps(args)

    @staticmethod
    def _content_to_text(content: Any) -> str:
        if content is None:
            return ""
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts = [p.get("text", "") for p in content if isinstance(p, dict) and isinstance(p.get("text"), str)]
            return "".join(parts)
        return str(content)

    # ---- chat -----------------------------------------------------------------------------
    def chat(self, messages, tools=None, on_text=None, stream=True) -> ChatResponse:
        safe_messages = [self._scrub(m) for m in messages]
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": safe_messages,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "stream": stream,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        attempt = 0
        while True:
            emitted = False

            def relay(chunk: str) -> None:
                nonlocal emitted
                emitted = True
                if on_text:
                    on_text(chunk)

            try:
                with self._open("POST", "/chat/completions", payload) as resp:
                    if stream:
                        return self._collect_stream(resp, relay)
                    return self._collect_full(resp)
            except ProviderError as err:
                if err.kind not in _RETRYABLE or attempt >= self.max_retries or emitted:
                    raise
                delay = err.retry_after or min(30.0, (2 ** attempt) + random.random())
                attempt += 1
                self._sleep(delay)

    def _collect_stream(self, resp, on_text: Callable[[str], None]) -> ChatResponse:
        text: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        usage: Usage | None = None
        finish: str | None = None
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip() if isinstance(raw_line, (bytes, bytearray)) else str(raw_line).strip()
            if not line or line.startswith(":") or not line.startswith("data:"):
                continue
            body = line[5:].strip()
            if body == "[DONE]":
                break
            try:
                chunk = json.loads(body)
            except ValueError:
                continue
            if not isinstance(chunk, dict):
                continue
            u = chunk.get("usage")
            if isinstance(u, dict):
                usage = Usage(int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0))
            for choice in chunk.get("choices") or []:
                if not isinstance(choice, dict):
                    continue
                if choice.get("finish_reason"):
                    finish = choice["finish_reason"]
                delta = choice.get("delta")
                if not isinstance(delta, dict):
                    continue
                piece = self._content_to_text(delta.get("content"))
                if piece:
                    text.append(piece)
                    on_text(piece)
                for tc in delta.get("tool_calls") or []:
                    if not isinstance(tc, dict):
                        continue
                    idx = tc.get("index")
                    idx = idx if isinstance(idx, int) else len(calls)
                    slot = calls.setdefault(idx, {"id": "", "name": "", "args": ""})
                    if tc.get("id"):
                        slot["id"] = str(tc["id"])
                    fn = tc.get("function")
                    if isinstance(fn, dict):
                        if fn.get("name"):
                            slot["name"] = str(fn["name"])
                        slot["args"] += self._args_to_text(fn.get("arguments"))
        tool_calls = [
            ToolCall(s["id"] or f"call_{uuid.uuid4().hex[:8]}", s["name"], s["args"] or "{}")
            for _, s in sorted(calls.items()) if s["name"]
        ]
        return ChatResponse("".join(text), tool_calls, usage, finish)

    def _collect_full(self, resp) -> ChatResponse:
        raw = resp.read()
        body = json.loads(raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw))
        choices = body.get("choices") or []
        if not choices:
            raise ProviderError(f"{self.name} returned an empty choices list.", "unknown")
        choice = choices[0]
        msg = choice.get("message") or {}
        calls: list[ToolCall] = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            if fn.get("name"):
                calls.append(ToolCall(
                    str(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                    str(fn["name"]),
                    self._args_to_text(fn.get("arguments")) or "{}",
                ))
        u = body.get("usage")
        usage = Usage(int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)) if isinstance(u, dict) else None
        return ChatResponse(self._content_to_text(msg.get("content")), calls, usage, choice.get("finish_reason"))

    # ---- discovery / health ---------------------------------------------------------------
    def _fetch_model_ids(self) -> list[str]:
        with self._open("GET", "/models") as resp:
            raw = resp.read()
        data = json.loads(raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw))
        items = data.get("data") if isinstance(data, dict) else data
        if not isinstance(items, list):
            return []
        return [str(m["id"]) for m in items if isinstance(m, dict) and m.get("id")]

    def list_models(
        self,
        limit: int = 25,
        *,
        include_gated: bool = False,
        search: str | None = None,
    ) -> list[ModelInfo]:
        ids = self._fetch_model_ids()
        q = (search or "").strip().lower()
        if self.name == "openrouter" and not include_gated:
            if "openrouter/free" not in ids and (not q or q in "openrouter/free"):
                ids = ["openrouter/free", *ids]
            ids = sorted(ids, key=lambda m: (0 if (m == "openrouter/free" or m.endswith(":free")) else 1))
        if q:
            ids = [m for m in ids if q in m.lower()]
        return [ModelInfo(mid, self.name, availability="live") for mid in ids[:limit]]

    def check_connection(self) -> tuple[bool, str]:
        try:
            ids = self._fetch_model_ids()
            return True, f"Connected to {self.name} ({len(ids)} models available)"
        except ProviderError as exc:
            return False, str(exc)

    def check_model(self, model: str | None = None) -> tuple[bool, str]:
        target = model or self.model
        try:
            ids = self._fetch_model_ids()
        except ProviderError as exc:
            return False, str(exc)
        if target in ids or (self.name == "openrouter" and target == "openrouter/free"):
            return True, f"available on {self.name}"
        return False, f"Model '{target}' not found on {self.name}. Run `codepilot models` to see options."
