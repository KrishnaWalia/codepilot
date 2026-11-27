# Progress and honest status

## Implemented
- Flattened Git repository layout (`pyproject.toml`, `codepilot/`, `tests/`, `docs/`, `scripts/`, `.github/`).
- Remote Hugging Face Inference Providers backend with streaming, retry/backoff, error classification, and observed model capability tracking (`codepilot/providers/`).
- Autonomous observe-plan-act-verify agent runtime with iteration/tool/timeout/loop guardrails, structured JSON fallback when native tool calling is unsupported, context compaction, and truthful outcome reporting (`codepilot/agent/`).
- Strict tool registry (~45 tools across files, search, terminal, background processes, Git checkpoints/undo, project intelligence, verification) with Pydantic primary validation and a pure-Python fallback (`codepilot/security/validation.py`).
- Security boundaries (`WorkspaceGuard`, sensitive-file exclusions, `redact()` + `RedactingFilter` logging, JSONL audit log, `safe`/`developer`/`custom` permission modes, optional Docker sandbox argv builder, `scripts/check_secrets.py`).
- Documentation (`README.md`, `SECURITY.md`, `docs/ARCHITECTURE.md`, `docs/SECURITY.md`, `docs/PROVIDERS.md`, `docs/CONFIGURATION.md`, `docs/DEVELOPMENT.md`), GitHub Actions CI, and unit/integration/security/live-opt-in test suites.

## Verified in this environment (Windows 11 / Python 3.15.2)
- `.\.venv\Scripts\python.exe -m compileall -q codepilot tests`: passes (exit 0).
- `.\.venv\Scripts\python.exe -m pytest -v`: **128 passed, 2 skipped, 0 failed**.
  - Skipped: `tests/integration/test_live_hf.py::test_live_hf_whoami_and_list_models` (requires `CODEPILOT_LIVE=1` and user `HF_TOKEN`) and `tests/security/test_security.py::test_symlink_escape_blocked` (Windows user account lacks symlink privilege).
  - Covers unit tests (including `_PureStrictArgs` fallback, `RedactingFilter`, `scripts/check_secrets.py`), mocked-provider integration tests, and security tests.
- `.\.venv\Scripts\python.exe scripts\check_secrets.py`: passes with 0 issues.
- CLI smoke checks via `.\.venv\Scripts\python.exe -m codepilot.main`:
  - `--version` prints `CodePilot 0.1.0` (exit 0).
  - `doctor --offline` prints diagnostics table (`Python 3.15.2`, all 6 runtime packages OK, `schema validator: pydantic`, `git: OK`, `local AI libraries: none installed`, `storage dirs writable: OK`, `HF token: FAIL` when unconfigured).
  - `config` prints effective configuration with `token: not set` (exit 0).

## NOT verified locally
- Live Hugging Face Inference API requests (`CODEPILOT_LIVE=1 pytest -m live` requires a user-supplied `HF_TOKEN`).
- `.venv\Scripts\codepilot.exe` console wrapper on this specific Windows machine is blocked by local Windows Application Control policy (`python -m codepilot.main` works).
- Docker sandbox container runtime execution (Docker is not installed on this machine; container argv generation is unit-tested).
- Windows symlink escape runtime test (skipped because symlink creation is restricted on this account).
