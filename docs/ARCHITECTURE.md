# Architecture

```
cli/        Typer app, Rich display (also the approval prompt), REPL, slash commands
agent/      runtime (observe-plan-act-verify loop), state/outcomes, planner (prompts, task type,
            structured fallback protocol), conversation, compaction, orchestrator (wiring)
providers/  Provider ABC, Hugging Face backend (stream, retry/backoff, error classification), model registry
tools/      registry (strict pydantic schemas) + files, editor, search, terminal, processes, git, project, testing
permissions policy (modes, command classification), manager (single approval choke point), approvals
security/   workspace guard, secrets/redaction, audit log, validation, optional Docker sandbox
git/        repository (argv-only git), undo (transaction log), checkpoints
context/    scanner, project detection, symbols, selector (keyword/symbol/import ranking), budget
storage/    sqlite sessions, settings/token files
```

## Agent loop
`AgentRuntime.run` appends the user request plus ranked context hints, then loops: compact if over budget → call provider (native tools, or JSON protocol if the model rejects tools) → validate and execute each requested tool through `ToolRegistry.execute` → return redacted, `<tool_output>`-wrapped results → repeat. Limits: iterations, tool calls, wall-clock, duplicate/loop detection, consecutive failures, cancellation. Outcomes: completed, partial, failed, blocked_by_approval, blocked_by_provider, cancelled. The final report lists files, commands and verification results from recorded executions, never from model claims. If files changed with no verification, the agent is nudged once to verify or state that nothing was verified.

## Providers
`providers/base.py` defines `Provider` (`chat`, `list_models`, `check_connection`). Add a backend by implementing it and registering it in `providers/registry.py::create_provider`; nothing else changes. Capabilities are only recorded after they are observed.

## Editing & undo
`Editor.preview` validates (workspace, size, binary, read-before-write, hash conflict), `apply` writes atomically, preserves BOM/CRLF, re-verifies, and records the pre-image in a transaction. `TransactionLog.undo` restores a file only if its hash still equals the post-write hash.

## Configuration
Precedence: CLI > project `.codepilot/config.json` (allow-listed harmless keys only; it is untrusted repo content) > environment > global config > defaults. Token lives in the user config dir `.env`, never in the project or database.
