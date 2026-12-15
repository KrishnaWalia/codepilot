"""Hugging Face Inference Providers backend (remote inference only)."""
from __future__ import annotations

import json
import random
import time
import uuid
from typing import Any, Callable

from ..security.secrets import redact, register_secret
from ..utils.errors import ProviderError, ToolCallingUnsupported
from .base import ChatResponse, ModelInfo, Provider, ToolCall, Usage


def _status_of(exc: BaseException) -> int | None:
    resp = getattr(exc, "response", None)
    code = getattr(resp, "status_code", None)
    return code if isinstance(code, int) else None


def classify_error(exc: BaseException, had_tools: bool = False) -> ProviderError:
    """Translate SDK/network exceptions into ProviderError. Messages are redacted."""
    if isinstance(exc, ProviderError):
        return exc
    status = _status_of(exc)
    text = redact(str(exc))[:500]
    low = text.lower()
    retry_after = None
    resp = getattr(exc, "response", None)
    if resp is not None:
        try:
            retry_after = float(resp.headers.get("retry-after"))
        except (TypeError, ValueError, AttributeError):
            retry_after = None
    name = type(exc).__name__.lower()
    if "gated" in name or "gated" in low or "access to model" in low or "accept the license" in low:
        return ProviderError(
            "Access to this gated model was denied (403). Request access on its Hugging Face page or "
            f"switch to an open model with `/model <id>` (see `codepilot models`). Details: {text}",
            "auth",
        )
    if status == 403:
        return ProviderError(
            "Access denied (403). Your Hugging Face token may be missing the 'Make calls to Inference Providers' "
            "permission (create one at https://huggingface.co/settings/tokens/new?preset=inference), or the "
            f"selected model may be gated. Details: {text}",
            "auth",
        )
    if status == 401 or "invalid token" in low or "unauthorized" in low:
        return ProviderError(
            "Authentication failed (401). Check your Hugging Face token (create a fine-grained token at "
            f"https://huggingface.co/settings/tokens/new?preset=inference). Details: {text}",
            "auth",
        )
    if status == 402 or "credit" in low or "exceeded your monthly" in low or "payment required" in low:
        return ProviderError(
            "Hugging Face Inference Providers returned 402 (credits required). Free Hugging Face "
            "accounts do not include monthly Inference Provider credits; add credits or Hugging Face PRO, "
            "or run `codepilot setup` to use a free-tier provider (Groq, OpenRouter, or Gemini). "
            f"Details: {text}",
            "quota",
        )
    if status == 429 or "rate limit" in low or "too many requests" in low:
        return ProviderError("Rate limit reached.", "rate_limit", retry_after)
    if status == 404 or "not found" in low or "not supported for provider" in low:
        return ProviderError("Model or provider not found. Run `codepilot models` to see options. "
                             f"Details: {text}", "not_found")
    if status in (400, 422):
        if had_tools and ("tool" in low or "function" in low):
            return ToolCallingUnsupported()
        return ProviderError(f"The provider rejected the request: {text}", "bad_request")
    if status and status >= 500 or "overloaded" in name or "overloaded" in low:
        return ProviderError(f"Provider server error ({status}). {text}", "server", retry_after)
    if "timeout" in name or "timed out" in low:
        return ProviderError("The request timed out.", "timeout")
    if isinstance(exc, (ConnectionError, OSError)) or "connect" in name or "connect" in low:
        return ProviderError(f"Network error: {text}", "network")
    return ProviderError(f"Hugging Face request failed: {text}", "unknown")


_RETRYABLE = {"rate_limit", "server", "timeout", "network"}


class HuggingFaceProvider(Provider):
    name = "huggingface"

    def __init__(self, token: str, model: str, *, timeout: float = 90.0, max_retries: int = 3,
                 max_tokens: int = 4096, temperature: float = 0.2, hf_provider: str | None = None,
                 client: Any = None, sleep: Callable[[float], None] = time.sleep):
        if not token and client is None:
            raise ProviderError("Hugging Face token is missing. Run `codepilot setup`.", "auth")
        register_secret(token)
        self.model = model
        self.max_retries = max_retries
        self.max_tokens = max_tokens
        self.temperature = temperature
        self._sleep = sleep
        self._token = token
        self.hf_provider = hf_provider if hf_provider and hf_provider != "auto" else None
        if client is not None:
            self.client = client
        else:
            from huggingface_hub import InferenceClient
            kwargs: dict[str, Any] = {"token": token, "timeout": timeout}
            if self.hf_provider:
                kwargs["provider"] = self.hf_provider
            self.client = InferenceClient(**kwargs)

    # ---- chat -------------------------------------------------------------------------------
    def chat(self, messages, tools=None, on_text=None, stream=True) -> ChatResponse:
        safe_messages = [self._scrub(m) for m in messages]
        kwargs: dict[str, Any] = {"messages": safe_messages, "model": self.model,
                                  "max_tokens": self.max_tokens, "temperature": self.temperature}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        attempt = 0
        while True:
            emitted = False

            def relay(chunk: str) -> None:
                nonlocal emitted
                emitted = True
                if on_text:
                    on_text(chunk)

            try:
                if stream:
                    return self._collect_stream(self.client.chat_completion(stream=True, **kwargs), relay)
                return self._collect_full(self.client.chat_completion(stream=False, **kwargs))
            except Exception as exc:  # noqa: BLE001 - classified below
                err = classify_error(exc, had_tools=bool(tools))
                if err.kind not in _RETRYABLE or attempt >= self.max_retries or emitted:
                    raise err from None
                delay = err.retry_after or min(30.0, (2 ** attempt) + random.random())
                attempt += 1
                self._sleep(delay)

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

    def _collect_stream(self, stream, on_text) -> ChatResponse:
        text: list[str] = []
        calls: dict[int, dict[str, str]] = {}
        usage = None
        finish = None
        for chunk in stream:
            u = getattr(chunk, "usage", None)
            if u:
                usage = Usage(getattr(u, "prompt_tokens", 0) or 0, getattr(u, "completion_tokens", 0) or 0)
            for choice in getattr(chunk, "choices", None) or []:
                delta = getattr(choice, "delta", None)
                if getattr(choice, "finish_reason", None):
                    finish = choice.finish_reason
                if delta is None:
                    continue
                if getattr(delta, "content", None):
                    text.append(delta.content)
                    on_text(delta.content)
                for tc in getattr(delta, "tool_calls", None) or []:
                    idx = getattr(tc, "index", None)
                    idx = idx if isinstance(idx, int) else len(calls)
                    slot = calls.setdefault(idx, {"id": "", "name": "", "args": ""})
                    if getattr(tc, "id", None):
                        slot["id"] = tc.id
                    fn = getattr(tc, "function", None)
                    if fn is not None:
                        if getattr(fn, "name", None):
                            slot["name"] = fn.name
                        slot["args"] += self._args_to_text(getattr(fn, "arguments", None))
        tool_calls = [ToolCall(s["id"] or f"call_{uuid.uuid4().hex[:8]}", s["name"], s["args"] or "{}")
                      for _, s in sorted(calls.items()) if s["name"]]
        return ChatResponse("".join(text), tool_calls, usage, finish)

    def _collect_full(self, resp) -> ChatResponse:
        choice = resp.choices[0]
        msg = choice.message
        calls = []
        for tc in getattr(msg, "tool_calls", None) or []:
            calls.append(ToolCall(getattr(tc, "id", None) or f"call_{uuid.uuid4().hex[:8]}",
                                  tc.function.name, self._args_to_text(tc.function.arguments) or "{}"))
        u = getattr(resp, "usage", None)
        usage = Usage(getattr(u, "prompt_tokens", 0) or 0, getattr(u, "completion_tokens", 0) or 0) if u else None
        return ChatResponse(getattr(msg, "content", None) or "", calls, usage, getattr(choice, "finish_reason", None))

    # ---- discovery / health -----------------------------------------------------------------
    def list_models(
        self,
        limit: int = 25,
        *,
        include_gated: bool = False,
        search: str | None = None,
    ) -> list[ModelInfo]:
        try:
            from huggingface_hub import HfApi
            api = HfApi(token=self._token)
            kwargs: dict[str, Any] = {
                "inference_provider": "all",
                "pipeline_tag": "text-generation",
                "sort": "trending_score",
                "limit": limit,
            }
            if not include_gated:
                kwargs["gated"] = False
            if search and search.strip():
                kwargs["search"] = search.strip()
            models = api.list_models(**kwargs)
            return [ModelInfo(m.id, "huggingface", availability="live") for m in models]
        except Exception as exc:  # noqa: BLE001
            raise classify_error(exc) from None

    def check_connection(self) -> tuple[bool, str]:
        try:
            from huggingface_hub import HfApi
            info = HfApi(token=self._token).whoami()
            name = info.get("name", "unknown user")
            token_info = (info.get("auth") or {}).get("accessToken") or {}
            if token_info.get("role") == "fineGrained":
                fg = token_info.get("fineGrained") or {}
                perms = fg.get("global") if isinstance(fg, dict) else None
                if perms is None:
                    perms = token_info.get("global")
                if isinstance(perms, list) and not any(
                    isinstance(p, str) and p.startswith("inference.") for p in perms
                ):
                    return (
                        False,
                        f"Authenticated as {name}, but this fine-grained token is missing "
                        "'Make calls to Inference Providers' permission. Create one at "
                        "https://huggingface.co/settings/tokens/new?preset=inference",
                    )
            return True, f"Authenticated as {name}"
        except Exception as exc:  # noqa: BLE001
            err = classify_error(exc)
            return False, str(err)

    def check_model(self, model: str | None = None) -> tuple[bool, str]:
        target = model or self.model
        try:
            from huggingface_hub import HfApi
            info = HfApi(token=self._token).model_info(
                target, expand=["inferenceProviderMapping", "gated"]
            )
            mapping = getattr(info, "inference_provider_mapping", None)
            live_providers: list[str] = []
            if isinstance(mapping, dict):
                for prov, details in mapping.items():
                    status = details.get("status") if isinstance(details, dict) else getattr(details, "status", None)
                    if status == "live":
                        live_providers.append(str(prov))
            elif isinstance(mapping, list):
                for item in mapping:
                    if getattr(item, "status", None) == "live" and getattr(item, "provider", None):
                        live_providers.append(str(item.provider))
            gated = bool(getattr(info, "gated", False))
            if not live_providers:
                suffix = " (and is a gated model)" if gated else ""
                return False, f"{target} has no live Inference Providers listed on Hugging Face{suffix}"
            suffix = " (gated model - ensure access is granted)" if gated else ""
            return True, f"live via {', '.join(live_providers[:5])}{suffix}"
        except Exception as exc:  # noqa: BLE001
            return False, str(classify_error(exc))
