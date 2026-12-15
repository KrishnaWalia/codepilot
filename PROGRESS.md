# Progress and honest status

## Implemented
- Flattened Git repository layout (`pyproject.toml`, `codepilot/`, `tests/`, `docs/`, `scripts/`, `.github/`) with `python -m codepilot` entrypoint (`codepilot/__main__.py`) and PowerShell profile helper (`scripts/setup_profile.ps1`).
- Multi-provider remote-only architecture (`codepilot/providers/`):
  - Zero-dependency `OpenAICompatibleProvider` (`urllib.request`, SSE streaming, native tool calling + structured JSON fallback, exponential backoff) supporting **Groq**, **OpenRouter** (`:free` model prioritization), **Google Gemini**, and custom remote `https://` endpoints (`validate_remote_base_url()` blocks `http://` and localhost/loopback URLs).
  - Remote Hugging Face Inference Providers backend with streaming, retry/backoff, specific 401/402/403/gated-model diagnostics, fine-grained `inference.*` permission verification in `check_connection()`, zero-credit `check_model()` Hub compatibility checks, non-gated default discovery + `--search` / `--include-gated` filtering, and observed model capability tracking.
- Autonomous observe-plan-act-verify agent runtime with iteration/tool/timeout/loop guardrails, structured JSON fallback when native tool calling is unsupported, context compaction, cumulative session usage tracking, and truthful outcome reporting (`codepilot/agent/`).
- Multi-language manifest parsing (`package.json`, `pyproject.toml`, `requirements.txt`, `Cargo.toml`, `go.mod`) and SQL/script detection (`codepilot/context/project.py`), plus near-match line hints in `edit_file`.
- Strict tool registry (~45 tools across files, search, terminal, background processes, Git checkpoints/undo, project intelligence, verification) with Pydantic primary validation and a pure-Python fallback (`codepilot/security/validation.py`).
- Multi-provider CLI (`--provider`, `setup`, `doctor`, `models`, `config`, `config-set`, `config-reset`, `history --delete`) and interactive slash commands (`/resume`, `/checkpoint`/`/cp`, `/restore`, `/export`, `/models [search] [--all]`, etc.).
- Security boundaries (`WorkspaceGuard`, sensitive-file exclusions, multi-provider key redaction `hf_...`/`gsk_...`/`sk-or-v1-...`/`AIza...` + `RedactingFilter` logging, multi-key `.env` preservation, keeping `provider` & `base_url` out of `PROJECT_SAFE_KEYS`, JSONL audit log, `safe`/`developer`/`custom` permission modes, optional Docker sandbox argv builder, `scripts/check_secrets.py`, `scripts/install_hooks.py`).
- Documentation (`README.md`, `SECURITY.md`, `docs/ARCHITECTURE.md`, `docs/SECURITY.md`, `docs/PROVIDERS.md`, `docs/CONFIGURATION.md`, `docs/DEVELOPMENT.md`), GitHub Actions CI, and unit/integration/CLI-e2e/security/live-opt-in test suites.

## Verified in this environment (Windows 11 / Python 3.15.2)
- `.\.venv\Scripts\python.exe -m compileall -q codepilot tests`: passes (exit 0).
- `.\.venv\Scripts\python.exe -m pytest -v`: **166 passed, 2 skipped, 0 failed**.
  - Skipped: `tests/integration/test_live_hf.py::test_live_hf_whoami_and_list_models` (requires `CODEPILOT_LIVE=1` and user `HF_TOKEN`) and `tests/security/test_security.py::test_symlink_escape_blocked` (Windows user account lacks symlink privilege).
  - Covers unit tests (including `test_openai_compat.py`, `_PureStrictArgs` fallback, `RedactingFilter`, `scripts/check_secrets.py`, `scripts/install_hooks.py`, HF error/scope/metadata checks, `config-set`/`config-reset`), mocked-provider agent & OpenAI-compatible end-to-end tests (`test_openai_compat_agent.py`, `test_cli_e2e.py`), and security tests.
- `.\.venv\Scripts\python.exe scripts\check_secrets.py`: passes (`89 file(s) checked, 0 issues`).
- CLI smoke checks via `.\.venv\Scripts\python.exe -m codepilot`:
  - `--version` prints `CodePilot 0.1.0` (exit 0).
  - `doctor --offline` prints diagnostics table (`Python 3.15.2`, all runtime packages OK, `schema validator: pydantic`, `git: OK`, `local AI libraries: none installed`, `storage dirs writable: OK`).

## NOT verified locally
- Live Hugging Face / Groq / OpenRouter / Gemini API chat completions (`CODEPILOT_LIVE=1 pytest -m live` requires live credentials; HF requires PRO or pre-paid credits).
- `.venv\Scripts\codepilot.exe` console wrapper on this specific Windows machine is blocked by local Windows Application Control policy (`python -m codepilot` works).
- Docker sandbox container runtime execution (Docker is not installed on this machine; container argv generation is unit-tested).
- Windows symlink escape runtime test (skipped because symlink creation is restricted on this account).
