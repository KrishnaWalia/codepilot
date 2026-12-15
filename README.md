# CodePilot

An autonomous AI coding agent for your terminal. It reads your project, plans, edits files, runs approved commands, tests and reports honestly. **All AI inference is remote** through [Hugging Face Inference Providers](https://huggingface.co/docs/inference-providers): no local model, no PyTorch, no GPU, no model downloads.

> **Status: v0.1.0** — Verified locally on Windows (Python 3.15): `pytest -v` passes (`148 passed, 2 skipped`; live HF API and Windows symlink tests skipped in standard local runs). Run `codepilot setup` with your own `HF_TOKEN` for live inference. See [PROGRESS.md](PROGRESS.md).

## Is it free?
Hugging Face gives every account a small monthly allowance of Inference Provider credits (more with PRO). CodePilot itself is free and open source, but usage is **limited, not unlimited**: when credits or rate limits run out you will see a clear `quota` / `rate_limit` message. You can pick any model your enabled providers serve, and some providers offer free tiers. Agents make many requests per task, so a free allowance goes quickly with large models; smaller coder models stretch it further.

## Privacy
Your prompts and the file excerpts the agent reads are sent to Hugging Face and the underlying inference provider. `.env` files, private keys and credential files are never read or sent, and detected secrets are redacted, but do not use CodePilot on code you may not share with a third party.

## Install
Requires Python 3.12+ and Git (optional: ripgrep, Docker).

**Windows (PowerShell)**
```powershell
git clone https://github.com/KrishnaWalia/codepilot.git
cd codepilot
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1      # if blocked: Set-ExecutionPolicy -Scope Process Bypass
pip install -e .
codepilot setup
```
**Linux / macOS**
```bash
git clone https://github.com/KrishnaWalia/codepilot.git && cd codepilot
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
codepilot setup
```
Or use `scripts/install.ps1` / `scripts/install.sh`. To use `codepilot` from any folder, install with `pipx install .`, or run `.\scripts\setup_profile.ps1` on Windows PowerShell. If Windows Application Control blocks `.venv\Scripts\codepilot.exe`, invoke the CLI via `.\.venv\Scripts\python.exe -m codepilot`.

## Hugging Face setup
1. Create an account at huggingface.co.
2. Create a **fine-grained token** with *Make calls to Inference Providers*: `https://huggingface.co/settings/tokens/new?preset=inference`.
3. Run `codepilot setup`, paste the token (input hidden) and choose an open model. Model ids come from the live hub listing (`codepilot models --search qwen`, filtering out gated models by default; pass `--include-gated` to see gated models). Availability varies by account and provider. Tool-calling support differs per model: CodePilot learns it by observation and otherwise falls back to a validated JSON protocol.

Environment overrides: `HF_TOKEN`, `HF_MODEL`, `HF_PROVIDER` (see `.env.example`).

## Usage
```bash
cd your-project
codepilot                       # interactive (or: python -m codepilot)
codepilot -p "run the tests and fix failures"   # one-shot
codepilot --model Qwen/Qwen3-Coder-30B-A3B-Instruct --mode safe
codepilot setup | init | models [--search Q] [--include-gated] | config | config-set KEY VAL | config-reset | doctor | history [--delete ID] | history-clear | --version
```
Slash commands: `/help /init /ask /plan /edit /create /fix /refactor /explain /search /test /run /model /models /context /diff /undo /checkpoint /restore /history /resume /compact /clear /export /permissions /exit` (aliases in `/help`). Anything else is a natural-language task.

## Permission modes
| Mode | Behaviour |
|---|---|
| `safe` | Read/search/analyse only. Writes and commands are blocked; you get previews. |
| `developer` (default) | Everything allowed but each write, delete, command, install and git-write asks for approval (diffs are shown). |
| `custom` | Per-category `allow`/`ask`/`deny` via `/permissions set <category> <decision>` or global config. |

Dangerous commands (`rm -rf`, `git reset --hard`, `curl | sh`, `sudo` …) and deletions always require explicit approval and can never be auto-allowed. The model cannot change permissions.

## Safety model (honest version)
Application-level checks: workspace confinement with symlink resolution, sensitive-file blocking, strict tool schemas, approvals, timeouts, output/size limits, secret redaction, audit log, scrubbed child environment. These are **not an OS sandbox**: a command you approve runs with your user's rights. For untrusted repositories enable the optional Docker backend (`sandbox_enabled` in global config: no network, dropped capabilities, CPU/memory limits, only the workspace mounted). No security claim is absolute. See [SECURITY.md](SECURITY.md).

## Undo
Every task is a transaction holding backups of each file CodePilot touched. `/undo` restores only those files, and skips any you edited afterwards (with an option to force). No `git reset --hard` is ever used; Git checkpoints create a reference under `refs/codepilot/` and never commit to your branch.

## Development & Documentation
```bash
pip install -e ".[dev]"
pytest                    # mocked provider; no API credits needed
python scripts/check_secrets.py
```

Documentation:
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — module layout, agent loop, editing and undo
- [docs/SECURITY.md](docs/SECURITY.md) — threat model, controls, and optional Docker sandbox
- [docs/PROVIDERS.md](docs/PROVIDERS.md) — Hugging Face Inference Providers, free credits, fallback protocol
- [docs/CONFIGURATION.md](docs/CONFIGURATION.md) — precedence, settings reference, storage paths
- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) — setup, tests, secret scanner, contributing workflow

## Known limitations
- No tree-sitter integration: symbol discovery uses `ast` (Python) and regexes elsewhere.
- Streaming Markdown rendering needs a real terminal; piped output is plain text.
- Token counts are estimates (chars/4) used only for budgeting.
- Live Hugging Face behaviour (model availability, tool-call quirks) requires your own `HF_TOKEN` and was not executed against the live API during automated offline CI/local testing (`tests/integration/test_live_hf.py` is opt-in via `CODEPILOT_LIVE=1`).
