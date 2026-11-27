"""Rich-based terminal presentation. Implements the runtime UI and the approval prompt."""
from __future__ import annotations

import json
import sys

from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from .. import __version__
from ..agent.runtime import UI
from ..permissions.approvals import ALWAYS, NO, YES, ApprovalRequest
from ..tools.registry import ToolResult

PHASE_STYLE = {"ANALYSIS": "cyan", "DETECTION": "cyan", "CONTEXT": "blue", "PLAN": "magenta",
               "EXECUTION": "yellow", "VERIFICATION": "green", "RESULT": "bold green", "THINKING": "dim"}
MODE_STYLE = {"safe": "green", "developer": "yellow", "custom": "magenta"}


class Display(UI):
    def __init__(self, console: Console | None = None):
        self.console = console or Console()
        self._live: Live | None = None
        self._buf = ""
        self._status = None

    # ---- streaming ------------------------------------------------------------------------
    def _stop_status(self) -> None:
        if self._status is not None:
            self._status.stop()
            self._status = None

    def on_status(self, phase: str, message: str) -> None:
        self.on_text_end()
        self._stop_status()
        if phase == "THINKING":
            if self.console.is_terminal:
                self._status = self.console.status(f"[dim]{message}[/dim]", spinner="dots")
                self._status.start()
            return
        self.console.print(f"[{PHASE_STYLE.get(phase, 'white')}]\\[{phase}][/] {message}")

    def on_text(self, chunk: str) -> None:
        self._stop_status()
        self._buf += chunk
        if not self.console.is_terminal:
            self.console.print(chunk, end="", markup=False, highlight=False)
            return
        if self._live is None:
            self._live = Live(Markdown(self._buf), console=self.console, refresh_per_second=8,
                              vertical_overflow="visible")
            self._live.start()
        else:
            self._live.update(Markdown(self._buf))

    def on_text_end(self) -> None:
        if self._live is not None:
            self._live.update(Markdown(self._buf))
            self._live.stop()
            self._live = None
        elif self._buf and not self.console.is_terminal:
            self.console.print()
        self._buf = ""

    # ---- tools ----------------------------------------------------------------------------
    def on_tool_start(self, name: str, args: str) -> None:
        self.on_text_end()
        self._stop_status()
        try:
            data = json.loads(args or "{}")
            shown = ", ".join(f"{k}={str(v)[:60]!r}" for k, v in data.items() if k not in ("content", "new_string", "old_string"))
        except ValueError:
            shown = args[:80]
        self.console.print(f"[yellow]\\[EXECUTION][/] [bold]{name}[/bold] [dim]{shown}[/dim]")

    def on_tool_result(self, name: str, result: ToolResult) -> None:
        style = "green" if result.ok else "red"
        first = result.output.strip().splitlines()[0][:160] if result.output.strip() else ""
        mark = "ok" if result.ok else result.kind
        self.console.print(f"  [{style}]{mark}[/] [dim]{first}[/dim]")

    def on_warning(self, message: str) -> None:
        self.on_text_end()
        self.console.print(f"[yellow]Warning:[/] {message}")

    def on_error(self, message: str) -> None:
        self.on_text_end()
        self._stop_status()
        self.console.print(Panel(Text(message), title="Error", border_style="red"))

    # ---- approvals ------------------------------------------------------------------------
    def approve(self, req: ApprovalRequest) -> str:
        self.on_text_end()
        self._stop_status()
        style = "red" if req.dangerous else "yellow"
        body: list = []
        for w in req.warnings:
            body.append(Text(w, style="bold red"))
        if req.detail:
            if req.category in ("write", "delete") and (req.detail.startswith(("---", "+++", "@@")) or "\n@@" in req.detail):
                body.append(Syntax(req.detail[:12000], "diff", theme="ansi_dark", word_wrap=True))
            else:
                body.append(Text(req.detail[:4000]))
        self.console.print(Panel(Text.assemble(Text(req.summary + "\n", style="bold"), *body) if not body
                                 else _group(Text(req.summary, style="bold"), *body),
                                 title=f"Approval required: {req.category}", border_style=style))
        choices = "[y]es / [n]o" + (" / [a]lways this session" if req.allow_always else "")
        if not sys.stdin or not sys.stdin.isatty():
            self.console.print("[red]Non-interactive session: declined.[/]")
            return NO
        while True:
            try:
                ans = self.console.input(f"[bold {style}]Allow? {choices}: [/]").strip().lower()
            except (EOFError, KeyboardInterrupt):
                return NO
            if ans in ("y", "yes"):
                return YES
            if ans in ("n", "no", ""):
                return NO
            if ans in ("a", "always") and req.allow_always:
                return ALWAYS

    # ---- screens --------------------------------------------------------------------------
    def welcome(self, *, workspace: str, provider: str, model: str, api_status: str, mode: str,
                session_id: str, persistence: bool) -> None:
        logo = Text("  CodePilot", style="bold cyan")
        logo.append(f"  v{__version__}", style="dim")
        table = Table.grid(padding=(0, 2))
        table.add_row("Workspace", workspace)
        table.add_row("Provider", provider + " (remote inference; no local models)")
        table.add_row("Model", model)
        table.add_row("API", api_status)
        table.add_row("Mode", Text(mode.upper(), style=MODE_STYLE.get(mode, "white")))
        table.add_row("Session", session_id + ("" if persistence else "  (history disabled)"))
        self.console.print(Panel(_group(logo, Text(""), table, Text(""),
                                        Text("Type a task in plain English, or /help for commands. "
                                             "Ctrl+C cancels a running task; /exit quits.", style="dim")),
                                 border_style="cyan"))

    def report(self, report: str, outcome: str) -> None:
        style = {"completed": "green", "partial": "yellow", "cancelled": "yellow"}.get(outcome, "red")
        self.console.print(Panel(report, title="[RESULT]", border_style=style))

    def diff(self, text: str) -> None:
        self.console.print(Syntax(text, "diff", theme="ansi_dark", word_wrap=True) if text.strip()
                           else Text("No changes.", style="dim"))


def _group(*items):
    from rich.console import Group
    return Group(*items)
