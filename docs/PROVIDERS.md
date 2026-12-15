# AI Providers Guide

CodePilot performs **zero local AI inference**. All LLM requests are sent over HTTPS to remote inference APIs. No model weights, CUDA libraries, PyTorch, Ollama, or `llama.cpp` runtimes are installed or used.

## Supported Providers (`codepilot/providers/registry.py`)

| Provider | Transport | Env Variable | Default Model | Signup / Keys | Tier & Notes |
|---|---|---|---|---|---|
| `groq` | `OpenAICompatibleProvider` (`https://api.groq.com/openai/v1`) | `GROQ_API_KEY` | `llama-3.3-70b-versatile` | https://console.groq.com/keys | Free developer tier (rate-limited RPM/RPD/TPM) |
| `openrouter` | `OpenAICompatibleProvider` (`https://openrouter.ai/api/v1`) | `OPENROUTER_API_KEY` | `openrouter/free` | https://openrouter.ai/keys | Free `:free` models (daily request limit); `:free` models sorted first in `list_models()` |
| `gemini` | `OpenAICompatibleProvider` (`https://generativelanguage.googleapis.com/v1beta/openai`) | `GEMINI_API_KEY` | `gemini-2.5-flash` | https://aistudio.google.com/apikey | Free Google AI Studio tier (rate-limited) |
| `huggingface` | `HuggingFaceProvider` (`huggingface_hub`) | `HF_TOKEN` | `Qwen/Qwen2.5-Coder-32B-Instruct` | https://huggingface.co/settings/tokens/new?preset=inference | Requires Hugging Face PRO (`$2.00`/mo included credits) or pre-paid credits; Free accounts receive `$0` monthly credits |
| `openai-compatible` | `OpenAICompatibleProvider` (custom `base_url`) | `OPENAI_API_KEY` or `CODEPILOT_API_KEY` | *(user-supplied)* | *(provider-specific)* | Any remote `https://` OpenAI-compatible Chat Completions endpoint |

## Free Tiers & Hugging Face Billing Reality

- **Free remote options (`groq`, `openrouter`, `gemini`)**: Groq, OpenRouter (`openrouter/free` and `:free` endpoints), and Google AI Studio (`gemini`) offer free rate-limited developer tiers suitable for interactive coding tasks.
- **Hugging Face Free vs. PRO / Pre-Paid**: Hugging Face Free accounts no longer include monthly Inference Provider credits (`$0` free balance), so calling Hugging Face Inference Providers without PRO (`$2.00`/mo included credits) or pre-paid credits returns HTTP `402` (`quota`).
- **Usage is never unlimited**: Autonomous coding agents send multiple requests per task (reading context, proposing tool calls, running verification). When a provider hits quota or rate limits, CodePilot surfaces a structured `quota` or `rate_limit` error immediately instead of hanging or faking completion.
- **Privacy on free tiers**: Review your provider's data-retention and prompt-logging policy before sending proprietary code (some free developer tiers log requests for abuse monitoring or model improvement).

## Zero-Dependency OpenAI-Compatible Backend (`codepilot/providers/openai_compat.py`)

`OpenAICompatibleProvider` talks directly to OpenAI-compatible `/chat/completions` and `/models` endpoints using Python's standard-library `urllib.request` (no `openai` package or extra dependencies):

- **Remote-only HTTPS enforcement**: `validate_remote_base_url()` requires `https://` with a valid host and rejects `localhost`, `127.0.0.1`, `::1`, `0.0.0.0`, `*.localhost`, and loopback IPs so custom endpoints cannot target local model servers.
- **SSE streaming & usage**: Parses `text/event-stream` (`data: ...` / `data: [DONE]`), streaming text deltas and tool-call argument chunks while extracting token usage when returned by the endpoint.
- **Model discovery**: Calls `GET /models` cleanly (`list_models()`), putting OpenRouter `:free` models first when querying `openrouter.ai`.

## Hugging Face Inference Providers (`codepilot/providers/huggingface.py`)

1. Sign up or log in at https://huggingface.co (PRO plan or pre-paid Inference Provider credits required for live inference).
2. Create a **Fine-grained** access token with **"Make calls to Inference Providers"** (`inference.*`) via `https://huggingface.co/settings/tokens/new?preset=inference` (add repository Read access if using gated models you have been approved for).
3. Run `codepilot setup` and select `huggingface` (or set `CODEPILOT_PROVIDER=huggingface` and `HF_TOKEN`).
4. Run `codepilot doctor` to verify both token permissions (`check_connection()`) and zero-credit model metadata (`check_model()`).
5. Use `codepilot models [--search QUERY] [--include-gated]` (or `/models [search] [--all]`) to discover text-generation models served via Hugging Face Inference Providers (open, non-gated models shown by default).

## Model Capabilities & Structured Tool-Call Fallback

- CodePilot does **not** guess or fabricate model capabilities (`tool_calling`, `streaming`, `context_window`).
- `ModelRegistry` (`codepilot/providers/registry.py`) records `tool_calling` as `"yes"` or `"no"` **only after observing real behavior** in `data_dir()/model_capabilities.json`. Until observed, capability status is `"unknown"`.
- CodePilot attempts native function calling (`tools=...`, `tool_choice="auto"`) by default unless the model was previously observed to reject tools.
- If a provider returns `400`/`422` indicating tool/function calling is unsupported (`ToolCallingUnsupported`), CodePilot switches to its **validated structured-JSON protocol** (`codepilot/agent/planner.py::parse_structured`):
  - The model is instructed to output a single JSON object (`{"tool_calls": [...]}` or `{"final": "..."}`).
  - Only valid JSON matching registered tools is accepted, and every call passes through `ToolRegistry` schema validation and `PermissionManager` checks.
  - Arbitrary prose or shell snippets in model text are never executed.

## Error Handling & Retries

- Transient errors (`rate_limit` 429, `server` 5xx, `timeout`, `network`) are retried up to `max_retries` (default 3) with exponential backoff + jitter (respecting `Retry-After` headers when present), provided no streamed text has already been emitted.
- Non-retryable errors (`auth` 401/403, `quota` 402, `not_found` 404, `bad_request` 400/422) fail immediately with actionable provider-specific guidance.
- Outgoing messages and incoming error texts are passed through `redact()` so API keys never leak.

## Adding Future Providers

The agent engine (`codepilot/agent/`) only depends on the abstract interface in `codepilot/providers/base.py`:
- `Provider.chat(messages, tools=None, on_text=None, stream=True) -> ChatResponse`
- `Provider.list_models(limit=25) -> list[ModelInfo]`
- `Provider.check_connection() -> tuple[bool, str]`
- `Provider.check_model(model=None) -> tuple[bool, str]`

To add another remote backend (such as Anthropic):
1. Subclass `Provider` in `codepilot/providers/<name>.py`.
2. Register it in `codepilot/providers/registry.py::PROVIDER_PRESETS` and `create_provider()`.
3. No changes are required in the agent loop, tool registry, editing engine, or CLI.
