# CodePilot

An autonomous AI coding agent for your terminal. It reads your project, plans, edits files, runs approved commands, tests and reports honestly. **All AI inference is remote** via [Groq](https://console.groq.com/), [OpenRouter](https://openrouter.ai/), [Google Gemini](https://aistudio.google.com/), [Hugging Face Inference Providers](https://huggingface.co/docs/inference-providers), or any remote `https://` OpenAI-compatible endpoint: no local model, no PyTorch, no GPU, no model downloads.

> **Status: v0.1.1** — Verified locally on Windows: `pytest -v` passes (`166 passed, 2 skipped`; live HF API and Windows symlink tests skipped in standard local runs). Run `codepilot setup` with your own API key (such as a free Groq, OpenRouter, or Gemini key) for live inference. See [PROGRESS.md](PROGRESS.md).

## Is it free?
CodePilot itself is free and open source, and several supported remote providers offer **free, rate-limited developer tiers** (such as **Groq**, **OpenRouter** free models like `openrouter/free`, and **Google Gemini**). **Hugging Face free accounts have `$0` monthly Inference Provider credits** — live Hugging Face inference now requires a PRO plan (`$2.00`/mo included credits) or pre-paid credits. None of these free tiers are unlimited: when daily quotas or rate limits run out, CodePilot reports a `quota` or `rate_limit` error cleanly.

## Privacy
Your prompts and the file excerpts the agent reads are sent to the configured remote provider (Groq, OpenRouter, Google Gemini, Hugging Face, or your custom `https://` OpenAI-compatible host). Some free developer tiers may log prompts or use data to improve models — review your chosen provider's terms before use. `.env` files, private keys and credential files are never read or sent, and detected secrets are redacted, but do not use CodePilot on code you may not share with a third party.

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

## Provider setup
1. Pick a remote provider (free tiers available on **Groq**, **OpenRouter**, and **Google Gemini**; **Hugging Face** requires PRO or pre-paid credits; or bring any remote `https://` **OpenAI-compatible** endpoint):
   - **Groq**: `https://console.groq.com/keys` (`GROQ_API_KEY`, default `llama-3.3-70b-versatile`)
   - **OpenRouter**: `https://openrouter.ai/keys` (`OPENROUTER_API_KEY`, default `openrouter/free`, prioritizes `:free` models)
   - **Gemini**: `https://aistudio.google.com/apikey` (`GEMINI_API_KEY`, default `gemini-2.5-flash`)
   - **Hugging Face**: `https://huggingface.co/settings/tokens/new?preset=inference` (`HF_TOKEN`, requires *Make calls to Inference Providers* + PRO or pre-paid credits)
2. Run `codepilot setup` (or `python -m codepilot setup`), pick your provider, paste your API key (input hidden), and pick a model. Model ids are queried live (`codepilot models`; for Hugging Face, use `--search` and optional `--include-gated`). Tool-calling support differs per model: CodePilot learns it by observation and otherwise falls back to a validated JSON protocol.

Environment overrides: `CODEPILOT_PROVIDER`, `CODEPILOT_MODEL`, `CODEPILOT_BASE_URL`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY` / `CODEPILOT_API_KEY`, `HF_TOKEN`, `HF_MODEL`, `HF_PROVIDER` (see `.env.example`).

## Usage
```bash
cd your-project
codepilot                       # interactive (or: python -m codepilot)
codepilot -p "run the tests and fix failures"   # one-shot
codepilot --provider groq --model llama-3.3-70b-versatile --mode safe
codepilot setup | init | models [--search Q] [--include-gated] | config | config-set KEY VAL | config-reset | doctor [--offline] | history [--delete ID] | history-clear | --version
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
- [docs/PROVIDERS.md](docs/PROVIDERS.md) — Groq, OpenRouter, Gemini, Hugging Face, custom HTTPS endpoints, fallback protocol
- [docs/CONFIGURATION.md](docs/CONFIGURATION.md) — precedence, settings reference, storage paths
- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) — setup, tests, secret scanner, contributing workflow

## Known limitations
- No tree-sitter integration: symbol discovery uses `ast` (Python) and regexes elsewhere.
- Streaming Markdown rendering needs a real terminal; piped output is plain text.
- Token counts are estimates (chars/4) used only for budgeting.
- Live provider API behaviour (model availability, free-tier quotas, tool-call quirks) requires your own API key and was not executed against live APIs during automated offline CI/local testing (`tests/integration/test_live_hf.py` is opt-in via `CODEPILOT_LIVE=1`).
