"""Interactive REPL."""
from __future__ import annotations

from pathlib import Path

from ..agent.orchestrator import build_runtime
from ..agent.runtime import AgentRuntime
from ..config import Settings
from ..utils.errors import ProviderError
from .commands import dispatch
from .display import Display


class Interface:
    def __init__(self, settings: Settings, display: Display | None = None, resume: str | None = None,
                 runtime: AgentRuntime | None = None):
        self.settings = settings
        self.display = display or Display()
        self.running = True
        self.runtime = runtime or build_runtime(settings, approver=self.display.approve, ui=self.display,
                                                resume_session=resume)

    def confirm(self, question: str) -> bool:
        try:
            return self.display.console.input(f"[bold yellow]{question} [y/N]: [/]").strip().lower() in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            return False

    def api_status(self) -> str:
        if not self.settings.token:
            return "[red]no token - run `codepilot setup`[/]"
        try:
            ok, msg = self.runtime.provider.check_connection()
        except Exception as exc:  # noqa: BLE001
            return f"[yellow]unchecked ({type(exc).__name__})[/]"
        return f"[green]{msg}[/]" if ok else f"[red]{msg}[/]"

    def run_task(self, text: str, *, read_only: bool = False, label: str | None = None) -> None:
        try:
            state = self.runtime.run(text, read_only=read_only, label=label)
        except KeyboardInterrupt:
            self.display.console.print("\n[yellow]Interrupted.[/]")
            return
        except ProviderError as exc:
            self.display.on_error(str(exc))
            return
        self.display.report(getattr(state, "report", ""), state.outcome.value if state.outcome else "failed")

    def banner(self) -> None:
        self.display.welcome(workspace=self.settings.workspace, provider=self.settings.provider,
                             model=self.runtime.provider.model, api_status=self.api_status(),
                             mode=self.runtime.ctx.permissions.mode, session_id=self.runtime.session_id,
                             persistence=self.settings.persistence)

    def repl(self) -> None:
        self.banner()
        c = self.display.console
        while self.running:
            try:
                line = c.input(f"[bold cyan]{Path(self.settings.workspace).name} ({self.runtime.ctx.permissions.mode})> [/]").strip()
            except (EOFError, KeyboardInterrupt):
                c.print()
                break
            if not line:
                continue
            try:
                if line.startswith("/"):
                    dispatch(self, line)
                elif line in ("exit", "quit"):
                    break
                else:
                    self.run_task(line)
            except KeyboardInterrupt:
                c.print("\n[yellow]Interrupted.[/]")
            except Exception as exc:  # noqa: BLE001 - keep the session alive
                from ..security.secrets import redact
                self.display.on_error(f"{type(exc).__name__}: {redact(str(exc))}")
        self.shutdown()

    def shutdown(self) -> None:
        self.runtime.ctx.processes.stop_all()
        if self.runtime.store:
            self.runtime.store.close()
        self.display.console.print("[dim]Goodbye.[/dim]")
