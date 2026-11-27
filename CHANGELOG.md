# Changelog

## 0.1.0 (2026-11-27)
- Initial release of CodePilot CLI (`codepilot`).
- Remote Hugging Face Inference Providers backend with streaming, exponential-backoff retries, error classification, and observed model capability tracking (`codepilot/providers/`).
- Autonomous observe-plan-act-verify agent runtime with iteration/tool/timeout/loop guardrails, structured JSON fallback when native tool calling is unsupported, context compaction, and truthful outcome reporting (`codepilot/agent/`).
- 40+ strict schema-validated tools across file editing, search (`ripgrep` + Python fallback), cross-platform terminal commands, background dev servers, Git inspection/checkpoints, project intelligence, and verification (`codepilot/tools/`, `codepilot/context/`, `codepilot/git/`).
- Defense-in-depth security layer (`WorkspaceGuard`, symlink protection, sensitive-file exclusion, secret redaction, `RedactingFilter` logging, JSONL audit trail, `safe`/`developer`/`custom` permission modes, optional Docker execution backend, and `scripts/check_secrets.py`), plus pure-Python schema validation fallback when `pydantic_core` is blocked.
- Rich interactive terminal interface, 22 slash commands, SQLite session persistence, full documentation, GitHub Actions CI, and automated unit/integration/security test suites.
