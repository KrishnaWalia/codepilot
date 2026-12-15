# Security Architecture

CodePilot is designed with defense-in-depth and least privilege while staying honest about what application-level checks can and cannot guarantee.

## Threat Model

CodePilot operates on local project directories and communicates with remote AI inference providers:

- **Model output is untrusted.** Tool names, arguments, and structured-JSON replies from the remote model are validated strictly before anything touches disk or a subprocess.
- **Repository content is untrusted.** Source files, READMEs, `CODEPILOT.md`, `AGENTS.md`, `.codepilot/config.json`, and command outputs may contain prompt injection or malicious directives.
- **Approved shell commands run with your OS privileges.** Application-level workspace checks protect CodePilot's built-in file tools, **not** arbitrary commands once you approve them.

## Controls Implemented

### 1. Workspace Confinement & Symlink Protection (`codepilot/security/workspace.py`)
- Every path passed to a file or search tool goes through `WorkspaceGuard.resolve()`.
- Paths are canonicalized with `os.path.realpath()` (resolving symlinks and relative `..` segments) and checked with `os.path.commonpath()`.
- Symlinks pointing outside the workspace are rejected.
- Writes inside `.git/` and `.codepilot/` are blocked by `PROTECTED_WRITE_DIRS`.

### 2. Sensitive File Exclusion & Secret Redaction (`codepilot/security/secrets.py`)
- `.env` and `.env.*` (except safe templates like `.env.example`, `.env.sample`, `.env.template`, `.env.dist`), private keys (`*.pem`, `*.key`, `id_rsa*`, etc.), credential files (`credentials.json`, `.npmrc`, `.pypirc`, `.netrc`, `.git-credentials`), and `.ssh`/`.aws`/`.kube`/`.gnupg`/`.azure` directories are blocked from reading, context indexing, search, and diffs.
- Multi-provider API credentials (`HF_TOKEN`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, `CODEPILOT_API_KEY`) are stored in the user config directory `.env` with `0600` permissions (never in SQLite or workspace files) and preserved across single-key updates.
- `redact()` scrubs registered tokens and provider key patterns (`hf_...`, `gsk_...`, `sk-or-v1-...`, `AIza...`, `sk-...`, Bearer headers, and secret assignments) from:
  - Outgoing provider messages
  - Tool outputs before returning to the model
  - SQLite conversation history
  - Audit logs (`audit.log`)
  - Python logger output via `RedactingFilter` (`codepilot/utils/logging.py`)
  - Subprocess stdout/stderr and error messages
- Child command environments (`codepilot/utils/platform.py::child_env()`) strip environment variables whose names contain `TOKEN`, `SECRET`, `PASSWORD`, `API_KEY`, `APIKEY`, `CREDENTIAL`, or `PRIVATE_KEY`.

### 3. Strict Tool Registry & Argument Validation (`codepilot/tools/registry.py`, `codepilot/security/validation.py`)
- Only explicitly registered tools exist; unknown tool names are rejected and logged.
- Every tool defines a strict argument schema (`extra="forbid"`, bounded integers/lengths, size cap of 400 KB on raw JSON arguments).
- In fallback structured-JSON mode (for models without native tool calling), replies are parsed with `json.loads()` and validated through the same tool registry. Arbitrary text is never executed.

### 4. Permission Modes & Approvals (`codepilot/permissions/`)
- **Safe mode (`safe`)**: read/search/inspect only. Mutating file operations return diffs/denials; shell commands are denied.
- **Developer mode (`developer`, default)**: read tools allowed; writes, deletes, commands, package installs, Git writes, and network commands ask for explicit confirmation with diffs or exact command previews.
- **Custom mode (`custom`)**: per-category `allow` / `ask` / `deny` configured by the user.
- **Hard invariants**:
  - The AI model has no tool to modify permissions or policy.
  - Remote-only inference: `validate_remote_base_url()` enforces `https://` on custom `base_url` endpoints and rejects `localhost`, `127.0.0.1`, `::1`, `0.0.0.0`, `*.localhost`, and loopback addresses.
  - Repository `.codepilot/config.json` is restricted to a harmless allow-list (`PROJECT_SAFE_KEYS`) and cannot override `provider` or `base_url` (preventing untrusted repositories from redirecting prompts or file excerpts to an attacker endpoint), nor enable auto-approvals, trust commands, or alter sandbox settings.
  - Dangerous commands (`rm -rf`, `git reset --hard`, `curl ... | sh`, `sudo`, disk formatting, etc.) and `delete` operations always prompt explicitly and never allow "always this session" grants.
  - Unknown categories fail closed (`deny`).

### 5. Prompt Injection Boundaries (`codepilot/agent/runtime.py`, `codepilot/agent/planner.py`)
- Tool results are wrapped in `<tool_output>...</tool_output>` (with closing tags neutralized inside the content) and marked as untrusted data.
- `CODEPILOT.md` / `AGENTS.md` are wrapped in `<repo_instructions>...</repo_instructions>` and explicitly labeled untrusted hints that cannot override system rules.

### 6. Audit Trail (`codepilot/security/audit.py`)
- Workspace actions (`session_start`, `tool_call`, `tool_result`, `command`, `file_change`, `permission_denied`, `user_approved`, `user_declined`, `undo`, `task_end`) are appended to a redacted JSONL audit log in the OS user data directory (`data_dir()/workspaces/<hash>/audit.log`).

## Application Checks vs. OS-Level Sandboxing

`WorkspaceGuard` and `PermissionManager` are **application-level** protections. Once you approve a shell command (`run_command`, `execute_tests`, `install_dependency`, etc.) on the host, that command runs under your OS user account and can access anything your user account can access outside the workspace.

For untrusted repositories, CodePilot provides an **optional Docker execution backend** (`codepilot/security/sandbox.py`), enabled via `sandbox_enabled: true` in global config:
- Mounts only the workspace at `/workspace`
- Disables network (`--network none`) unless `sandbox_network: true`
- Drops all Linux capabilities (`--cap-drop ALL`) and sets `--security-opt no-new-privileges`
- Applies memory, CPU, and PID limits (`--memory`, `--cpus`, `--pids-limit`)
- Uses throwaway containers (`--rm --init`)

Docker is optional for normal use, and no sandbox or check provides a guarantee of 100% immunity against all possible attacks.
