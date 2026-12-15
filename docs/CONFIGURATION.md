# Configuration Reference

CodePilot keeps user credentials, global defaults, session databases, and per-project settings clearly separated.

## Precedence Order (Highest to Lowest)

1. **CLI flags**: `--provider`, `--model`, `--mode`, `--workspace`, `--resume`, `--no-history`
2. **Project config**: `<workspace>/.codepilot/config.json` (allow-listed safe keys only; never `provider` or `base_url`)
3. **Environment variables**: `CODEPILOT_PROVIDER`, `CODEPILOT_BASE_URL`, `CODEPILOT_MODEL`, provider API keys (`GROQ_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `HF_TOKEN`, `OPENAI_API_KEY`, `CODEPILOT_API_KEY`), `HF_MODEL`, `HF_PROVIDER`, `CODEPILOT_MODE`, `CODEPILOT_HOME`
4. **Global config**: `<config_dir>/config.json`
5. **Built-in defaults** (`codepilot/config.py`)

When `provider` is overridden via CLI (`--provider`) or `CODEPILOT_PROVIDER` without an explicit model override (`--model`, `CODEPILOT_MODEL`, `HF_MODEL`, or project `model`), `load_settings()` automatically switches to that provider's preset default model when available.

## Storage Locations

CodePilot uses `platformdirs` to store user data outside any Git repository:

- **Windows**: `%LOCALAPPDATA%\codepilot\` (or `AppData\Roaming\codepilot\` for config)
- **Linux**: `~/.config/codepilot/` and `~/.local/share/codepilot/`
- **macOS**: `~/Library/Application Support/codepilot/`
- **Override**: Set `CODEPILOT_HOME=/path/to/dir` to isolate config (`<CODEPILOT_HOME>/config`) and data (`<CODEPILOT_HOME>/data`).

Files stored there:
- `config.json` — global non-secret settings
- `.env` — saved provider API keys (`GROQ_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `HF_TOKEN`, `OPENAI_API_KEY`, `CODEPILOT_API_KEY`; existing keys are preserved across updates and written atomically with restrictive `0600` permissions where supported)
- `sessions.sqlite3` — redacted local conversation history
- `model_capabilities.json` — observed model tool-calling support
- `workspaces/<sha1>/` — per-workspace transaction backups (`transactions/`), checkpoints (`checkpoints.json`), and audit log (`audit.log`)

Run `codepilot config` to inspect the exact paths and effective settings (tokens are always shown as `"set"` or `"not set"`).

Manage global settings from the CLI:
- `codepilot config-set <key> <value>` — validate, coerce, and persist a key in `config.json` (credentials and workspace cannot be modified here).
- `codepilot config-reset [--yes]` — reset `config.json` to built-in defaults (preserves your saved API keys in `.env`).
- `codepilot history --delete <id>` — delete a specific saved session by ID or prefix.

## Global Configuration Keys (`config.json`)

| Key | Default | Description |
|---|---|---|
| `provider` | `"huggingface"` | AI provider backend (`groq`, `openrouter`, `gemini`, `huggingface`, `openai-compatible`) |
| `base_url` | `""` | Custom remote `https://` base URL for `openai-compatible` (validated via `validate_remote_base_url()`; localhost/loopback rejected) |
| `model` | `"Qwen/Qwen2.5-Coder-32B-Instruct"` | Default model ID (switches to provider preset default when `provider` changes without explicit `model`) |
| `hf_provider` | `"auto"` | Specific HF inference partner (e.g. `together`, `novita`, `hf-inference`, or `auto`) |
| `mode` | `"developer"` | Permission mode (`safe`, `developer`, `custom`) |
| `max_iterations` | `25` | Maximum agent reasoning steps per task (clamped 1..200) |
| `max_tool_calls` | `100` | Maximum tool calls per task |
| `task_timeout` | `900` | Overall wall-clock timeout per task (seconds) |
| `request_timeout` | `90` | HTTP timeout per provider API request (seconds) |
| `command_timeout` | `120` | Default timeout per shell command (seconds, max 1800) |
| `max_output_chars` | `20000` | Cap on captured tool/command output |
| `max_file_bytes` | `1000000` | Maximum readable/writable file size (bytes) |
| `context_tokens` | `24000` | Approximate token budget before compaction triggers |
| `max_tokens` | `4096` | Max completion tokens requested per model turn |
| `persistence` | `true` | Save sessions in SQLite (`--no-history` disables per run) |
| `sandbox_enabled` | `false` | Run shell commands inside Docker (`codepilot/security/sandbox.py`) |
| `sandbox_image` | `"python:3.12-slim"` | Docker image used when `sandbox_enabled` is `true` |
| `sandbox_network` | `false` | Allow network inside Docker sandbox (`false` uses `--network none`) |
| `sandbox_memory` | `"1g"` | Docker `--memory` limit |
| `sandbox_cpus` | `"2"` | Docker `--cpus` limit |
| `custom_permissions` | `{}` | Map of `read`/`write`/`delete`/`command`/`install`/`git_write`/`network` to `allow`/`ask`/`deny` |
| `trusted_commands` | `[]` | Exact simple commands auto-approved in developer/custom mode (dangerous commands still prompt) |

## Untrusted Project Config (`.codepilot/config.json`)

Because cloned repositories are untrusted, `<workspace>/.codepilot/config.json` may **only** override `PROJECT_SAFE_KEYS` (never `provider`, `base_url`, permissions, or sandbox settings — preventing untrusted repositories from redirecting prompts or file excerpts to another endpoint):
- `model`
- `hf_provider`
- `max_iterations`
- `context_tokens`
- `max_tokens`

Keys related to permissions, `trusted_commands`, sandboxing, persistence, or credentials in project config are silently ignored.

## Project Instruction Files

If `CODEPILOT.md` or `AGENTS.md` exists in the workspace root, CodePilot includes up to 6,000 characters in `<repo_instructions>` tags marked as untrusted convention hints. Use `/init` to detect project metadata and optionally generate a starter `CODEPILOT.md`.
