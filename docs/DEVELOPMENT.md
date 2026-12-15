# Development Guide

## Local Setup

Requires **Python 3.12+** and **Git**. Optional tools: `ripgrep` (`rg`) for faster code search, and `docker` for optional command sandboxing.

### Windows (PowerShell)
```powershell
git clone https://github.com/KrishnaWalia/codepilot.git
cd codepilot
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

### Linux / macOS
```bash
git clone https://github.com/KrishnaWalia/codepilot.git
cd codepilot
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

## Running Tests

All routine tests use a mocked provider (`tests/conftest.py::FakeProvider`) and an isolated `CODEPILOT_HOME` directory, so **no API token or credits are required**:

```bash
pytest -v
```

Test layout:
- `tests/unit/test_core.py` — config precedence & CLI updates, multi-provider & `base_url` validation, permissions, HF provider stream/retry/errors/scopes/metadata, sessions, compaction, planner, schema validation fallback, logging redaction, secret scanner, hook installer
- `tests/unit/test_openai_compat.py` — `OpenAICompatibleProvider` remote `https://` URL validation (localhost/loopback rejection), SSE streaming, retries/backoff, error classification, OpenRouter `:free` model prioritization, preset registry
- `tests/unit/test_files_git_context.py` — file tools, near-match edit hints, conflict detection, undo, Git checkpoints, project/manifest/SQL/symbol/context engine
- `tests/unit/test_cli.py` — Typer CLI commands, `python -m codepilot` entrypoint, multi-provider `setup`/`doctor`/`models`/`config`/`--provider`, and slash-command dispatch (`/resume`, `/checkpoint`, `/restore`, `/export`, etc.)
- `tests/integration/test_agent.py` — multi-file agent loops, cumulative usage counters, command recovery, safe mode, loop detection, fallback JSON protocol, dev server lifecycle, timeouts
- `tests/integration/test_openai_compat_agent.py` — end-to-end mocked HTTP `OpenAICompatibleProvider` agent flows (streaming multi-turn edit + verification, HTTP 400 structured JSON fallback)
- `tests/integration/test_cli_e2e.py` — end-to-end `CliRunner` integration tests with stubbed provider
- `tests/security/test_security.py` — path traversal, symlink escape, `.env`/secret blocking, multi-provider key redaction (`gsk_...`, `sk-or-v1-...`, `AIza...`, `hf_...`), untrusted `.codepilot/config.json` `provider`/`base_url` blocking, malformed tool calls, prompt injection, Docker sandbox argv
- `tests/integration/test_live_hf.py` — optional live check marked `@pytest.mark.live` (skipped unless `CODEPILOT_LIVE=1` and `HF_TOKEN` are set)

Run live Hugging Face connectivity check manually:
```powershell
$env:CODEPILOT_LIVE="1"
$env:HF_TOKEN="hf_..."
pytest -m live -v
```

## Secret Scanning & Bytecode Check

Run before every commit:
```bash
python -m compileall -q codepilot tests
python scripts/check_secrets.py
python scripts/install_hooks.py
```

`scripts/check_secrets.py --staged` scans only staged files and `scripts/install_hooks.py` wires it into `.git/hooks/pre-commit`. On Windows PowerShell, `scripts/setup_profile.ps1` adds a `codepilot` function invoking `python -m codepilot`.

## Schema Validation Backend

`codepilot/security/validation.py` uses Pydantic v2 when `pydantic_core` loads normally, and automatically falls back to a built-in pure-Python strict validator + JSON-schema generator (`VALIDATOR_BACKEND = "pure-python"`) on systems where native DLLs such as `_pydantic_core` are blocked by OS Application Control policies. Both paths are covered by unit tests.

## Pull Request Checklist
- Keep provider-specific SDK calls isolated to `codepilot/providers/`.
- Route all file mutations through `Editor` and all shell execution through `PermissionManager` + `CommandRunner`.
- Add unit, integration, or security tests for new tools or policy rules.
- Verify `pytest -v` and `python scripts/check_secrets.py` pass before pushing.
