# Changelog

## 0.1.1 (2026-12-15)
- Added zero-dependency OpenAI-compatible remote provider (`codepilot/providers/openai_compat.py`) via Python stdlib `urllib.request`, with presets for **Groq**, **OpenRouter** (prioritizing `:free` models), **Google Gemini**, and custom remote `https://` endpoints (`codepilot/providers/registry.py`).
- Updated Hugging Face HTTP `402` diagnostics and documentation to reflect that Hugging Face free accounts receive `$0` monthly Inference Provider credits (PRO gives `$2.00`/mo or pre-paid credits).
- Added multi-provider API key redaction (`gsk_...`, `sk-or-v1-...`, `AIza...`, `hf_...`), multi-key `.env` preservation (`save_secret` / `read_saved_secret`), `validate_remote_base_url()` blocking `http://` and localhost/loopback URLs, and protection keeping `provider` and `base_url` out of untrusted `.codepilot/config.json`.
- Updated CLI (`setup`, `models`, `config`, `config-set`, `doctor`, `--provider`) and `AgentOrchestrator` for seamless multi-provider switching (`CODEPILOT_PROVIDER`, `CODEPILOT_BASE_URL`, `CODEPILOT_MODEL`, per-provider API keys).
- Added `python -m codepilot` module entrypoint (`codepilot/__main__.py`) and `scripts/setup_profile.ps1` PowerShell profile helper.
- Improved Hugging Face auth diagnostics (distinct 401, 403 permission, and gated-model messages with redacted Hub details), fine-grained `inference.*` token scope validation in `check_connection()`, non-gated default model discovery, `--search` / `--include-gated` flags on `models` and `/models`, and zero-credit `check_model()` Hub verification in `doctor`.
- Added `config-set` and `config-reset` CLI commands, `history --delete`, and interactive `/resume`, `/checkpoint` (`/cp`), `/restore`, and `/export` slash commands.
- Added `tomllib`-based dependency parsing for `pyproject.toml`, `Cargo.toml`, `requirements.txt`, and `go.mod`, SQL/script detection, near-match line hints on `edit_file` misses, and cumulative session usage counters in `/context`.
- Added `scripts/install_hooks.py` pre-commit secret-scan hook installer and mocked unit/agent/CLI end-to-end integration tests (`tests/unit/test_openai_compat.py`, `tests/integration/test_openai_compat_agent.py`, `tests/integration/test_cli_e2e.py`).

## 0.1.0 (2026-11-27)
- Initial release of CodePilot CLI (`codepilot`).
- Remote Hugging Face Inference Providers backend with streaming, exponential-backoff retries, error classification, and observed model capability tracking (`codepilot/providers/`).
- Autonomous observe-plan-act-verify agent runtime with iteration/tool/timeout/loop guardrails, structured JSON fallback when native tool calling is unsupported, context compaction, and truthful outcome reporting (`codepilot/agent/`).
- 40+ strict schema-validated tools across file editing, search (`ripgrep` + Python fallback), cross-platform terminal commands, background dev servers, Git inspection/checkpoints, project intelligence, and verification (`codepilot/tools/`, `codepilot/context/`, `codepilot/git/`).
- Defense-in-depth security layer (`WorkspaceGuard`, symlink protection, sensitive-file exclusion, secret redaction, `RedactingFilter` logging, JSONL audit trail, `safe`/`developer`/`custom` permission modes, optional Docker execution backend, and `scripts/check_secrets.py`), plus pure-Python schema validation fallback when `pydantic_core` is blocked.
- Rich interactive terminal interface, slash commands, SQLite session persistence, full documentation, GitHub Actions CI, and automated unit/integration/security test suites.
