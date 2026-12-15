# Changelog

## 0.1.1 (2026-12-15)
- Added `python -m codepilot` module entrypoint (`codepilot/__main__.py`) and `scripts/setup_profile.ps1` PowerShell profile helper.
- Improved Hugging Face auth diagnostics (distinct 401, 403 permission, and gated-model messages with redacted Hub details), fine-grained `inference.*` token scope validation in `check_connection()`, non-gated default model discovery, `--search` / `--include-gated` flags on `models` and `/models`, and zero-credit `check_model()` Hub verification in `doctor`.
- Added `config-set` and `config-reset` CLI commands, `history --delete`, and interactive `/resume`, `/checkpoint` (`/cp`), `/restore`, and `/export` slash commands.
- Added `tomllib`-based dependency parsing for `pyproject.toml`, `Cargo.toml`, `requirements.txt`, and `go.mod`, SQL/script detection, near-match line hints on `edit_file` misses, and cumulative session usage counters in `/context`.
- Added `scripts/install_hooks.py` pre-commit secret-scan hook installer and end-to-end CLI integration tests (`tests/integration/test_cli_e2e.py`).

## 0.1.0 (2026-11-27)
- Initial release of CodePilot CLI (`codepilot`).
- Remote Hugging Face Inference Providers backend with streaming, exponential-backoff retries, error classification, and observed model capability tracking (`codepilot/providers/`).
- Autonomous observe-plan-act-verify agent runtime with iteration/tool/timeout/loop guardrails, structured JSON fallback when native tool calling is unsupported, context compaction, and truthful outcome reporting (`codepilot/agent/`).
- 40+ strict schema-validated tools across file editing, search (`ripgrep` + Python fallback), cross-platform terminal commands, background dev servers, Git inspection/checkpoints, project intelligence, and verification (`codepilot/tools/`, `codepilot/context/`, `codepilot/git/`).
- Defense-in-depth security layer (`WorkspaceGuard`, symlink protection, sensitive-file exclusion, secret redaction, `RedactingFilter` logging, JSONL audit trail, `safe`/`developer`/`custom` permission modes, optional Docker execution backend, and `scripts/check_secrets.py`), plus pure-Python schema validation fallback when `pydantic_core` is blocked.
- Rich interactive terminal interface, slash commands, SQLite session persistence, full documentation, GitHub Actions CI, and automated unit/integration/security test suites.
