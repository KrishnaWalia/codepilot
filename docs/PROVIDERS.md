# AI Providers & Hugging Face Guide

CodePilot performs **zero local AI inference**. All LLM requests are sent over HTTPS to remote inference APIs. No model weights, CUDA libraries, PyTorch, Ollama, or `llama.cpp` runtimes are installed or used.

## Hugging Face Inference Providers

[Hugging Face Inference Providers](https://huggingface.co/docs/inference-providers) is the primary provider backend (`codepilot/providers/huggingface.py`) using the official `huggingface_hub` SDK (`InferenceClient` and `HfApi`).

### Account & Token Setup
1. Sign up or log in at https://huggingface.co.
2. Create a **Fine-grained** access token with **"Make calls to Inference Providers"** (`inference.*`) via `https://huggingface.co/settings/tokens/new?preset=inference` (add repository Read access if using gated models you have been approved for).
3. Run `codepilot setup` (or `python -m codepilot setup`) to store the token in your OS user config directory, or export `HF_TOKEN` in your shell.
4. Run `codepilot doctor` to verify both token permissions (`check_connection()`) and zero-credit model availability (`check_model()`).

### Free Allowance Reality Check
- Hugging Face accounts include a limited monthly allowance of Inference Provider credits (larger on PRO plans), and specific third-party providers may expose limited free tiers.
- **Usage is not unlimited.** Autonomous coding agents perform multiple round-trips per task (reading files, proposing edits, running verification).
- When credits or rate limits are reached, CodePilot surfaces a structured `quota` or `rate_limit` error instead of retrying indefinitely or pretending the task succeeded.
- Smaller coder models (or switching `hf_provider`) consume allowance more slowly than very large models.

### Model Discovery & Capabilities
- Run `codepilot models [--search QUERY] [--include-gated]` (or `/models [search] [--all]` inside the interactive REPL) to query text-generation models served via Hugging Face Inference Providers. Open (non-gated) models are shown by default; pass `--include-gated` / `--all` to include gated models requiring license acceptance.
- CodePilot does **not** guess or fabricate model capabilities (`tool_calling`, `streaming`, `context_window`).
- `ModelRegistry` (`codepilot/providers/registry.py`) records `tool_calling` as `"yes"` or `"no"` **only after observing real behavior** in `data_dir()/model_capabilities.json`. Until observed, capability status is shown as `"unknown"`.

### Native Tool Calling vs. Structured Fallback
- CodePilot attempts native function calling (`tools=...`, `tool_choice="auto"`) by default unless the model was previously observed to reject tools.
- If the provider returns a `400`/`422` indicating tool/function calling is unsupported (`ToolCallingUnsupported`), CodePilot switches to a **validated structured-JSON protocol** (`codepilot/agent/planner.py::parse_structured`):
  - The model is instructed to output a single JSON object (`{"tool_calls": [...]}` or `{"final": "..."}`).
  - Only valid JSON matching registered tools is accepted, and every call passes through the exact same `ToolRegistry` schema validation and `PermissionManager` checks.
  - Arbitrary prose or shell snippets in model text are never executed.

### Error Handling & Retries
- Transient errors (`rate_limit` 429, `server` 5xx, `timeout`, `network`) are retried up to `max_retries` (default 3) with exponential backoff + jitter (respecting `Retry-After` headers when present), provided no streamed text has already been emitted.
- Non-retryable errors (`auth` 401/403, `quota` 402, `not_found` 404, `bad_request` 400/422) fail immediately with clear actionable guidance.
- Outgoing messages and incoming error texts are passed through `redact()` so credentials never leak.

## Adding Future Providers

The agent engine (`codepilot/agent/`) only depends on the abstract interface in `codepilot/providers/base.py`:
- `Provider.chat(messages, tools=None, on_text=None, stream=True) -> ChatResponse`
- `Provider.list_models(limit=25) -> list[ModelInfo]`
- `Provider.check_connection() -> tuple[bool, str]`
- `Provider.check_model(model=None) -> tuple[bool, str]` (optional metadata check)

To add OpenAI-compatible, Anthropic, Groq, or another remote API later:
1. Subclass `Provider` in `codepilot/providers/<name>.py`.
2. Register the backend in `codepilot/providers/registry.py::create_provider()`.
3. No changes are required in the agent loop, tool registry, editing engine, or CLI.
