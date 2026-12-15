"""Interactive slash commands."""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable, TYPE_CHECKING

from rich.table import Table

from ..context.budget import messages_tokens
from ..git.repository import GitError
from ..permissions.policy import CATEGORIES, DECISIONS, MODES
from ..tools.editor import make_diff
from ..tools.search import search_text

if TYPE_CHECKING:
    from .interface import Interface


@dataclass
class Command:
    name: str
    usage: str
    help: str
    handler: Callable[["Interface", str], None]
    aliases: tuple[str, ...] = ()


def _task(prefix: str, read_only: bool = False, needs_arg: bool = True):
    def handler(ui: "Interface", arg: str) -> None:
        if needs_arg and not arg:
            ui.display.console.print(f"[yellow]Usage:[/] {prefix.split(':')[0]} requires a description.")
            return
        ui.run_task(f"{prefix} {arg}".strip(), read_only=read_only, label=arg or prefix)
    return handler


def cmd_help(ui: "Interface", arg: str) -> None:
    t = Table(title="CodePilot commands", show_lines=False)
    t.add_column("Command", style="cyan")
    t.add_column("Aliases", style="dim")
    t.add_column("Description")
    for c in COMMANDS:
        t.add_row(c.usage, ", ".join("/" + a for a in c.aliases), c.help)
    ui.display.console.print(t)
    ui.display.console.print("[dim]Anything not starting with / is sent to the agent as a task.[/dim]")


def cmd_init(ui: "Interface", arg: str) -> None:
    from pathlib import Path
    info, summary = ui.runtime.ctx.project(refresh=True)
    c = ui.display.console
    c.print(f"[cyan]\\[DETECTION][/]\n{summary}")
    state_dir = Path(ui.settings.workspace) / ".codepilot"
    state_dir.mkdir(exist_ok=True)
    (state_dir / "project_summary.md").write_text(summary, encoding="utf-8")
    c.print("[dim]Saved .codepilot/project_summary.md (add .codepilot/ to .gitignore).[/dim]")
    target = Path(ui.settings.workspace) / "CODEPILOT.md"
    if not target.exists() and ui.confirm("Create CODEPILOT.md with this summary for project-specific notes?"):
        target.write_text("# CODEPILOT.md\n\nProject notes for CodePilot (conventions, commands, gotchas).\n\n"
                          "## Auto-detected overview\n\n```\n" + summary + "```\n", encoding="utf-8")
        c.print("[green]Created CODEPILOT.md[/]")


def cmd_search(ui: "Interface", arg: str) -> None:
    if not arg:
        ui.display.console.print("[yellow]Usage:[/] /search <text>")
        return
    hits = search_text(ui.runtime.ctx, arg, max_results=40)
    ui.display.console.print("\n".join(hits) if hits else "[dim]No matches.[/dim]", markup=False, highlight=False)


def _direct_tool(ui: "Interface", name: str, args: dict) -> None:
    import json
    res = ui.runtime.registry.execute(name, json.dumps(args), ui.runtime.ctx)
    ui.display.console.print(res.output, markup=False, highlight=False)


def cmd_test(ui: "Interface", arg: str) -> None:
    _direct_tool(ui, "execute_tests", {"target": arg} if arg else {})


def cmd_run(ui: "Interface", arg: str) -> None:
    if not arg:
        ui.display.console.print("[yellow]Usage:[/] /run <command>")
        return
    _direct_tool(ui, "run_command", {"command": arg})


def cmd_model(ui: "Interface", arg: str) -> None:
    c = ui.display.console
    if not arg:
        c.print(f"Current model: [bold]{ui.runtime.provider.model}[/]  (native tools: {'yes' if ui.runtime.native_tools else 'no - structured JSON fallback'})")
        return
    ui.runtime.set_model(arg.strip())
    ui.settings.model = arg.strip()
    c.print(f"[green]Model set to {arg.strip()}[/] (applies to this session; availability depends on your enabled Inference Providers)")


def cmd_models(ui: "Interface", arg: str) -> None:
    from ..utils.errors import ProviderError
    c = ui.display.console
    tokens = arg.split()
    include_gated = any(t in ("--all", "--include-gated") for t in tokens)
    query = " ".join(t for t in tokens if t not in ("--all", "--include-gated")).strip() or None
    try:
        try:
            raw = ui.runtime.provider.list_models(30, include_gated=include_gated, search=query)
        except TypeError:
            raw = ui.runtime.provider.list_models(30)
        models = ui.runtime.models.merge(raw) if ui.runtime.models else raw
    except ProviderError as exc:
        c.print(f"[red]{exc}[/]")
        return
    t = Table(title="Models served by Hugging Face Inference Providers (trending)")
    for col in ("Model", "Tool calling (observed)", "Availability"):
        t.add_column(col)
    for m in models:
        t.add_row(m.id, m.tool_calling, m.availability)
    c.print(t)
    c.print("[dim]'unknown' means CodePilot has not yet observed this model. Use /model <id> to switch.[/dim]")


def cmd_context(ui: "Interface", arg: str) -> None:
    rt = ui.runtime
    used = messages_tokens(rt.conversation.messages)
    limit = ui.settings.context_tokens
    c = ui.display.console
    c.print(f"Conversation: {len(rt.conversation.messages)} messages, ~{used} tokens of {limit} budget ({100 * used // max(limit, 1)}%)")
    if rt.conversation.summary:
        c.print("[dim]Earlier turns compacted into a summary.[/dim]")
    c.print(f"Files changed this session: {', '.join(sorted(rt.ctx.editor.session_files)) or 'none'}")
    if rt.last_state:
        s = rt.last_state
        c.print(f"Last task: {s.outcome.value if s.outcome else '-'} | tokens reported: {s.prompt_tokens + s.completion_tokens}")
    c.print(f"Session totals: tasks={rt.tasks_run}, tool calls={rt.total_tool_calls}, "
            f"tokens reported={rt.total_prompt_tokens + rt.total_completion_tokens}")


def cmd_diff(ui: "Interface", arg: str) -> None:
    c = ui.display.console
    ctx = ui.runtime.ctx
    tx = ctx.editor.last_transaction()
    if tx:
        c.print(f"[bold]CodePilot's latest change set:[/] {tx.label}")
        for rec in tx.records:
            p = ctx.guard.resolve(rec.path, allow_sensitive=True)
            old = (ctx.checkpoints.log.dir / tx.id / rec.backup).read_text(encoding="utf-8", errors="replace") if rec.backup else None
            new = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
            ui.display.diff(make_diff(rec.path, old.replace("\r\n", "\n") if old else old, new.replace("\r\n", "\n") if new else new))
    else:
        c.print("[dim]No CodePilot changes recorded.[/dim]")
    if ctx.repo.is_repo():
        try:
            c.print("[bold]git status:[/]")
            c.print(ctx.repo.status(), markup=False)
        except GitError as exc:
            c.print(f"[red]{exc}[/]")


def cmd_undo(ui: "Interface", arg: str) -> None:
    c = ui.display.console
    ed = ui.runtime.ctx.editor
    txs = ed.log.list()
    if arg.strip() == "list":
        for t in txs:
            c.print(f"{t.id}  {time.strftime('%H:%M:%S', time.localtime(t.created_at))}  {t.label}  ({len(t.records)} files)")
        return
    tx = ed.log.load(arg.strip()) if arg.strip() else ed.last_transaction()
    if tx is None or not tx.records:
        c.print("[dim]Nothing to undo.[/dim]")
        return
    c.print(f"Undo change set [bold]{tx.id}[/] ('{tx.label}'): " + ", ".join(r.path for r in tx.records))
    if not ui.confirm("Restore these files? (files you edited afterwards are left untouched)"):
        return
    rep = ed.undo(tx.id)
    c.print(f"[green]Restored:[/] {', '.join(rep.restored) or 'none'}")
    if rep.conflicts:
        c.print(f"[yellow]Skipped (changed since by someone else):[/] {', '.join(rep.conflicts)}")
        if ui.confirm("Force-restore the skipped files, discarding those later changes?"):
            rep2 = ed.undo(tx.id, force=True)
            c.print(f"[green]Force-restored:[/] {', '.join(rep2.restored)}")


def cmd_checkpoint(ui: "Interface", arg: str) -> None:
    c = ui.display.console
    mgr = ui.runtime.ctx.checkpoints
    label = arg.strip()
    if not label:
        items = mgr.list()
        if not items:
            c.print("[dim]No checkpoints created yet. Use /checkpoint <label>.[/dim]")
            return
        t = Table(title="CodePilot checkpoints")
        for col in ("ID", "When", "Label", "Git ref"):
            t.add_column(col)
        for cp in items:
            t.add_row(cp.id, time.strftime("%H:%M:%S", time.localtime(cp.created_at)), cp.label, cp.git_ref or "-")
        c.print(t)
        return
    cp = mgr.create(label)
    ref_note = f" [dim](Git ref {cp.git_ref})[/dim]" if cp.git_ref else ""
    c.print(f"[green]Created checkpoint {cp.id}[/] ('{cp.label}'){ref_note}")


def cmd_restore(ui: "Interface", arg: str) -> None:
    c = ui.display.console
    mgr = ui.runtime.ctx.checkpoints
    cp_id = arg.strip()
    if not cp_id:
        c.print("[yellow]Usage:[/] /restore <checkpoint-id>")
        return
    items = mgr.list()
    cp = next((x for x in items if x.id == cp_id), None) or next((x for x in items if x.id.startswith(cp_id)), None)
    if cp is None:
        c.print(f"[red]Unknown checkpoint: {cp_id}[/]")
        return
    later = [t for t in mgr.log.list() if t.id not in cp.seen_tx]
    files = sorted({r.path for t in later for r in t.records})
    if not files:
        c.print("[dim]Nothing to restore: no CodePilot changes since this checkpoint.[/dim]")
        return
    c.print(f"Checkpoint [bold]{cp.id}[/] ('{cp.label}') would revert: " + ", ".join(files))
    if not ui.confirm(f"Restore {len(files)} file(s)? (files you edited afterwards are left untouched)"):
        return
    reports = mgr.restore(cp.id)
    ui.runtime.ctx.change_counter += 1
    restored = [f for r in reports for f in r.restored]
    conflicts = [f for r in reports for f in r.conflicts]
    for rel in restored:
        ui.runtime.ctx.editor.reads.pop(rel, None)
    c.print(f"[green]Restored:[/] {', '.join(restored) or 'none'}")
    if conflicts:
        c.print(f"[yellow]Skipped (changed since by someone else):[/] {', '.join(conflicts)}")


def cmd_history(ui: "Interface", arg: str) -> None:
    c = ui.display.console
    store = ui.runtime.store
    if store is None:
        c.print("[dim]History persistence is disabled.[/dim]")
        return
    if arg:
        for sid, role, snip in store.search(arg):
            c.print(f"[cyan]{sid}[/] {role}: {snip}", highlight=False)
        return
    t = Table(title="Sessions")
    for col in ("ID", "When", "Msgs", "Title"):
        t.add_column(col)
    for s in store.list(15):
        t.add_row(s.id, time.strftime("%Y-%m-%d %H:%M", time.localtime(s.updated_at)), str(s.messages), s.title)
    c.print(t)
    c.print("[dim]Resume with: /resume <ID> or codepilot --resume <ID>   Search: /history <text>[/dim]")


def cmd_resume(ui: "Interface", arg: str) -> None:
    c = ui.display.console
    store = ui.runtime.store
    if store is None:
        c.print("[dim]History persistence is disabled.[/dim]")
        return
    sid = arg.strip()
    if not sid:
        c.print("[yellow]Usage:[/] /resume <session-id>")
        return
    info = store.get(sid)
    if info is None:
        c.print(f"[red]Session not found: {sid}[/]")
        return
    msgs = store.load_messages(info.id)
    ui.runtime.conversation.messages = msgs
    ui.runtime.conversation.summary = info.summary
    ui.runtime.session_id = info.id
    ui.runtime._persisted = len(msgs)
    c.print(f"[green]Resumed session {info.id}[/] ({len(msgs)} messages)")


def cmd_compact(ui: "Interface", arg: str) -> None:
    rt = ui.runtime
    before = messages_tokens(rt.conversation.messages)
    summary = rt.conversation.compact(rt.provider, keep_turns=1)
    after = messages_tokens(rt.conversation.messages)
    if rt.store:
        rt.store.replace_messages(rt.session_id, rt.conversation.messages)
        rt.store.set_summary(rt.session_id, rt.conversation.summary)
        rt._persisted = len(rt.conversation.messages)
    ui.display.console.print(f"Compacted ~{before} -> ~{after} tokens." if summary else "Nothing to compact yet.")


def cmd_clear(ui: "Interface", arg: str) -> None:
    ui.runtime.conversation.clear()
    ui.runtime._persisted = 0
    if ui.runtime.store:
        ui.runtime.store.replace_messages(ui.runtime.session_id, [])
    ui.display.console.print("[green]Conversation cleared.[/] (File changes and undo history are kept.)")


def cmd_export(ui: "Interface", arg: str) -> None:
    import json
    from ..security.secrets import redact

    c = ui.display.console
    path = arg.strip()
    if not path:
        c.print("[yellow]Usage:[/] /export <workspace-relative-path.md>")
        return
    rt = ui.runtime
    lines = [f"# CodePilot Session Transcript ({rt.session_id})", ""]
    for msg in rt.conversation.messages:
        role = str(msg.get("role", "unknown")).upper()
        content = redact(str(msg.get("content") or ""))
        lines.append(f"## {role}")
        if content.strip():
            lines.append(content)
        for tool_call in msg.get("tool_calls") or []:
            fn = tool_call.get("function") or {}
            lines.append(f"- Tool call: `{fn.get('name', '')}` `{redact(str(fn.get('arguments', '')))}`")
        lines.append("")
    res = rt.registry.execute(
        "write_file",
        json.dumps({"path": path, "content": "\n".join(lines)}),
        rt.ctx,
    )
    c.print(f"[green]{res.output}[/]" if res.ok else f"[red]{res.output}[/]")


def cmd_permissions(ui: "Interface", arg: str) -> None:
    c = ui.display.console
    pm = ui.runtime.ctx.permissions
    parts = arg.split()
    if parts and parts[0] in MODES:
        pm.set_mode(parts[0])
        ui.settings.mode = parts[0]
    elif len(parts) == 3 and parts[0] == "set" and parts[1] in CATEGORIES and parts[2] in DECISIONS:
        from ..permissions.policy import Policy
        custom = dict(pm.policy.custom) if pm.mode == "custom" else {c_: pm.policy.decide(c_) for c_ in CATEGORIES}
        custom[parts[1]] = parts[2]
        pm.policy = Policy("custom", custom, pm.policy.trusted_commands)
        pm._session_grants.clear()
        ui.settings.mode = "custom"
    elif len(parts) >= 2 and parts[0] == "trust":
        pm.policy.trusted_commands.append(" ".join(parts[1:]))
    elif parts:
        c.print("[yellow]Usage:[/] /permissions [safe|developer|custom] | set <category> <allow|ask|deny> | trust <command>")
    t = Table(title=f"Permission mode: {pm.mode.upper()}")
    t.add_column("Category")
    t.add_column("Decision")
    for cat, dec in pm.policy.describe().items():
        t.add_row(cat, dec)
    c.print(t)
    if pm.policy.trusted_commands:
        c.print("Trusted commands: " + ", ".join(pm.policy.trusted_commands))
    c.print("[dim]Dangerous commands and deletions always require explicit approval. The model cannot change these settings.[/dim]")


def cmd_exit(ui: "Interface", arg: str) -> None:
    ui.running = False


COMMANDS: list[Command] = [
    Command("help", "/help", "Show this help", cmd_help, ("h", "?")),
    Command("init", "/init", "Analyze the project and save its context", cmd_init),
    Command("ask", "/ask <question>", "Ask about the code (read-only)", _task("Question (answer only, make no changes):", True), ("q",)),
    Command("plan", "/plan <task>", "Produce an implementation plan (read-only)",
            _task("Create a detailed, numbered implementation plan for the following task. Inspect the code first. "
                  "Do NOT modify anything.", True)),
    Command("edit", "/edit <instruction>", "Edit existing code", _task("Edit task:")),
    Command("create", "/create <description>", "Create new files/features", _task("Create task:"), ("new",)),
    Command("fix", "/fix <problem>", "Diagnose and fix a problem", _task("Fix task: find the root cause using real output, fix it, and verify:")),
    Command("refactor", "/refactor <goal>", "Refactor code", _task("Refactor task (keep behaviour; verify with tests):")),
    Command("explain", "/explain <file|topic>", "Explain code (read-only)", _task("Explain (read-only):", True), ("e",)),
    Command("search", "/search <text>", "Search the codebase", cmd_search, ("grep", "s")),
    Command("test", "/test [target]", "Run the project's tests", cmd_test, ("t",)),
    Command("run", "/run <command>", "Run a shell command (with approval)", cmd_run),
    Command("model", "/model [id]", "Show or switch model", cmd_model, ("m",)),
    Command("models", "/models [search] [--all]", "List discoverable models (add --all for gated)", cmd_models),
    Command("context", "/context", "Show context usage", cmd_context, ("ctx",)),
    Command("diff", "/diff", "Show changes made by CodePilot", cmd_diff, ("d",)),
    Command("undo", "/undo [list|id]", "Undo CodePilot's last change set", cmd_undo, ("u",)),
    Command("checkpoint", "/checkpoint [label]", "List checkpoints or create a new one", cmd_checkpoint, ("cp",)),
    Command("restore", "/restore <id>", "Restore CodePilot changes to a checkpoint", cmd_restore),
    Command("history", "/history [text]", "List or search sessions", cmd_history),
    Command("resume", "/resume <id>", "Resume a saved session by id or prefix", cmd_resume),
    Command("compact", "/compact", "Compact the conversation", cmd_compact),
    Command("clear", "/clear", "Clear the conversation", cmd_clear, ("reset",)),
    Command("export", "/export <path>", "Export redacted conversation transcript as Markdown", cmd_export),
    Command("permissions", "/permissions [mode]", "Show or change permissions", cmd_permissions, ("perm",)),
    Command("exit", "/exit", "Quit", cmd_exit, ("quit", "q!")),
]

_LOOKUP: dict[str, Command] = {}
for _c in COMMANDS:
    _LOOKUP[_c.name] = _c
    for _a in _c.aliases:
        _LOOKUP.setdefault(_a, _c)


def dispatch(ui: "Interface", line: str) -> None:
    name, _, arg = line[1:].partition(" ")
    cmd = _LOOKUP.get(name.lower())
    if cmd is None:
        ui.display.console.print(f"[red]Unknown command /{name}[/]. Type /help.")
        return
    cmd.handler(ui, arg.strip())
