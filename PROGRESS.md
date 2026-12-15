# Progress and honest status

## Implemented
- Flattened Git repository layout (`pyproject.toml`, `codepilot/`, `tests/`, `docs/`, `scripts/`, `.github/`) with `python -m codepilot` entrypoint (`codepilot/__main__.py`) and PowerShell profile helper (`scripts/setup_profile.ps1`).
- Remote Hugging Face Inference Providers backend with streaming, retry/backoff, specific 401/403/gated-model diagnostics, fine-grained `inference.*` permission verification in `check_connection()`, zero-credit `check_model()` Hub compatibility checks, non-gated default discovery + `--search` / `--include-gated` filtering, and observed model capability tracking (`codepilot/providers/`).
- Autonomous observe-plan-act-verify agent runtime with iteration/tool/timeout/loop guardrails, structured JSON fallback when native tool calling is unsupported, context compaction, cumulative session usage tracking, and truthful outcome reporting (`codepilot/agent/`).
- Multi-language manifest parsing (`package.json`, `pyproject.toml`, `requirements.txt`, `Cargo.toml`, `go.mod`) and SQL/script detection (`codepilot/context/project.py`), plus near-match line hints in `edit_file`.
- Strict tool registry (~45 tools across files, search, terminal, background processes, Git checkpoints/undo, project intelligence, verification) with Pydantic primary validation and a pure-Python fallback (`codepilot/security/validation.py`).
- Full interactive slash commands (`/resume`, `/checkpoint`/`/cp`, `/restore`, `/export`, `/models [search] [--all]`, etc.) and CLI commands (`config-set`, `config-reset`, `history --delete`, `models --search/--include-gated`).
- Security boundaries (`WorkspaceGuard`, sensitive-file exclusions, `redact()` + `RedactingFilter` logging, JSONL audit log, `safe`/`developer`/`custom` permission modes, optional Docker sandbox argv builder, `scripts/check_secrets.py`, `scripts/install_hooks.py`).
- Documentation (`README.md`, `SECURITY.md`, `docs/ARCHITECTURE.md`, `docs/SECURITY.md`, `docs/PROVIDERS.md`, `docs/CONFIGURATION.md`, `docs/DEVELOPMENT.md`), GitHub Actions CI, and unit/integration/CLI-e2e/security/live-opt-in test suites.

## Verified in this environment (Windows 11 / Python 3.15.2)
- `.\.venv\Scripts\python.exe -m compileall -q codepilot tests`: passes (exit 0).
- `.\.venv\Scripts\python.exe -m pytest -v`: **148 passed, 2 skipped, 0 failed**.
  - Skipped: `tests/integration/test_live_hf.py::test_live_hf_whoami_and_list_models` (requires `CODEPILOT_LIVE=1` and user `HF_TOKEN`) and `tests/security/test_security.py::test_symlink_escape_blocked` (Windows user account lacks symlink privilege).
  - Covers unit tests (including `_PureStrictArgs` fallback, `RedactingFilter`, `scripts/check_secrets.py`, `scripts/install_hooks.py`, Hugging Face error/scope/metadata checks, `config-set`/`config-reset`), mocked-provider agent & CLI end-to-end tests (`tests/integration/test_cli_e2e.py`), and security tests.
- `.\.venv\Scripts\python.exe scripts\check_secrets.py`: passes (`86 file(s) checked, 0 issues`).
- CLI smoke checks via `.\.venv\Scripts\python.exe -m codepilot`:
  - `--version` prints `CodePilot 0.1.0` (exit 0).
  - `doctor --offline` prints diagnostics table (`Python 3.15.2`, all 6 runtime packages OK, `schema validator: pydantic`, `git: OK`, `local AI libraries: none installed`, `storage dirs writable: OK`).

## NOT verified locally
- Live Hugging Face Inference API chat completions (`CODEPILOT_LIVE=1 pytest -m live` requires a user-supplied `HF_TOKEN`).
- `.venv\Scripts\codepilot.exe` console wrapper on this specific Windows machine is blocked by local Windows Application Control policy (`python -m codepilot` works).
- Docker sandbox container runtime execution (Docker is not installed on this machine; container argv generation is unit-tested).
- Windows symlink escape runtime test (skipped because symlink creation is restricted on this account).
