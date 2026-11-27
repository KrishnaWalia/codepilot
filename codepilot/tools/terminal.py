"""Cross-platform command execution and the terminal tools."""
from __future__ import annotations

import re
import shlex
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..security.sandbox import SandboxConfig, build_docker_argv
from ..security.secrets import redact
from ..security.validation import Field, StrictArgs
from ..utils.errors import ToolError
from ..utils.platform import IS_WINDOWS, child_env, kill_tree, popen_kwargs, shell_argv
from .registry import ToolContext, ToolRegistry, ToolResult


@dataclass
class CommandResult:
    command: str
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    cancelled: bool = False
    duration: float = 0.0
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out and not self.cancelled

    def format(self) -> str:
        status = ("TIMED OUT" if self.timed_out else "CANCELLED" if self.cancelled
                  else f"exit code {self.exit_code}")
        parts = [f"$ {self.command}", f"[{status} in {self.duration:.1f}s]"]
        if self.stdout.strip():
            parts.append("--- stdout ---\n" + self.stdout.rstrip())
        if self.stderr.strip():
            parts.append("--- stderr ---\n" + self.stderr.rstrip())
        if self.truncated:
            parts.append("(output truncated)")
        return "\n".join(parts)


def _read_capped(fh, cap: int) -> tuple[str, bool]:
    fh.flush()
    size = fh.seek(0, 2)
    if size <= cap:
        fh.seek(0)
        return fh.read().decode("utf-8", errors="replace"), False
    half = cap // 2
    fh.seek(0)
    head = fh.read(half)
    fh.seek(size - half)
    tail = fh.read(half)
    return (head.decode("utf-8", errors="replace") + f"\n... [{size - cap} bytes omitted] ...\n"
            + tail.decode("utf-8", errors="replace")), True


class CommandRunner:
    """Runs commands with timeouts, cancellation and bounded output (files, not pipes)."""

    def __init__(self, root: Path, settings, cancel: threading.Event | None = None):
        self.root = root
        self.settings = settings
        self.cancel = cancel or threading.Event()

    def argv_for(self, command: str, cwd_rel: str = ".") -> list[str]:
        if self.settings.sandbox_enabled:
            cfg = SandboxConfig(self.settings.sandbox_image, self.settings.sandbox_network,
                                self.settings.sandbox_memory, self.settings.sandbox_cpus)
            return build_docker_argv(command, self.root, cfg, cwd_rel)
        return shell_argv(command)

    def run(self, command: str, cwd: Path | None = None, timeout: int | None = None) -> CommandResult:
        timeout = min(timeout or self.settings.command_timeout, 1800)
        cap = self.settings.max_output_chars
        cwd = cwd or self.root
        rel = "." if cwd == self.root else str(cwd.relative_to(self.root)).replace("\\", "/")
        start = time.time()
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(self.argv_for(command, rel), cwd=str(cwd), stdout=out, stderr=err,
                                    stdin=subprocess.DEVNULL, env=child_env(), **popen_kwargs())
            timed_out = cancelled = False
            while True:
                try:
                    proc.wait(timeout=0.25)
                    break
                except subprocess.TimeoutExpired:
                    if self.cancel.is_set():
                        cancelled = True
                    elif time.time() - start > timeout:
                        timed_out = True
                    if cancelled or timed_out:
                        kill_tree(proc)
                        proc.wait(timeout=10)
                        break
            so, t1 = _read_capped(out, cap)
            se, t2 = _read_capped(err, cap)
        return CommandResult(command, proc.returncode, redact(so), redact(se), timed_out, cancelled,
                             time.time() - start, t1 or t2)


def quote_arg(value: str) -> str:
    if IS_WINDOWS:
        return "'" + value.replace("'", "''") + "'"
    return shlex.quote(value)


_PKG = re.compile(r"^[@A-Za-z0-9][A-Za-z0-9_@./=<>~^!,*\[\]-]{0,119}$")


class RunCommandArgs(StrictArgs):
    command: str = Field(min_length=1, max_length=4000, description="Shell command (PowerShell on Windows).")
    cwd: str = Field(".", description="Working directory relative to the workspace.")
    timeout: Optional[int] = Field(None, ge=1, le=1800, description="Timeout in seconds.")


class RunScriptArgs(StrictArgs):
    path: str
    args: list[str] = Field(default_factory=list, max_length=20)
    timeout: Optional[int] = Field(None, ge=1, le=1800)


class InstallArgs(StrictArgs):
    manager: str = Field(description="One of: npm, pnpm, yarn, pip, uv, poetry, cargo, composer.")
    packages: list[str] = Field(min_length=1, max_length=20)
    dev: bool = False


class DevServerArgs(StrictArgs):
    command: str = Field(min_length=1, max_length=1000, description="e.g. 'npm run dev'.")
    wait_seconds: int = Field(4, ge=0, le=30)


class ProcessOutputArgs(StrictArgs):
    process_id: str
    tail_lines: int = Field(60, ge=1, le=500)
    stop: bool = False


def execute_command(ctx: ToolContext, command: str, cwd: str = ".", timeout: int | None = None,
                    *, label: str | None = None) -> ToolResult:
    """Shared path for every tool that runs a shell command: classify -> authorize -> run -> record."""
    workdir = ctx.guard.resolve(cwd)
    if not workdir.is_dir():
        raise ToolError(f"Working directory does not exist: {cwd}")
    last = next((c for c in reversed(ctx.commands_run) if c[0] == command), None)
    if last and last[1] == 0 and getattr(ctx, "_last_cmd_change", None) == (command, ctx.change_counter):
        return ToolResult(True, f"Skipped: identical command already succeeded and no files changed since. "
                                f"Previous command: {command}")
    ctx.permissions.authorize_command(command)
    ctx.audit.record("command", command=command, cwd=ctx.guard.rel(workdir))
    res = ctx.runner.run(command, workdir, timeout)
    ctx.commands_run.append((command, res.exit_code))
    if res.ok:
        ctx._last_cmd_change = (command, ctx.change_counter)
    return ToolResult(res.ok, res.format(), "ok" if res.ok else "error",
                      {"exit_code": res.exit_code, "timed_out": res.timed_out})


def register_tools(reg: ToolRegistry) -> None:
    @reg.register("run_command", "Run a shell command in the workspace. Requires user approval by default.",
                  RunCommandArgs, read_only=False, category="command")
    def run_command(ctx: ToolContext, a: RunCommandArgs) -> ToolResult:
        return execute_command(ctx, a.command, a.cwd, a.timeout)

    @reg.register("run_script", "Run a script file from the workspace (.py, .js, .ts, .ps1, .sh).",
                  RunScriptArgs, read_only=False, category="command")
    def run_script(ctx: ToolContext, a: RunScriptArgs) -> ToolResult:
        p = ctx.guard.resolve(a.path)
        if not p.is_file():
            raise ToolError(f"Script not found: {a.path}")
        interp = {".py": "python", ".js": "node", ".mjs": "node", ".ps1": "powershell -NoProfile -File",
                  ".sh": "bash", ".ts": "npx tsx"}.get(p.suffix.lower())
        if not interp:
            raise ToolError(f"Unsupported script type: {p.suffix}")
        rel = ctx.guard.rel(p)
        cmd = " ".join([interp, quote_arg(rel), *[quote_arg(x) for x in a.args]])
        if IS_WINDOWS:
            cmd = "& " + cmd if interp == "python" else cmd
        return execute_command(ctx, cmd, ".", a.timeout)

    @reg.register("install_dependency", "Install packages with a supported package manager (needs approval).",
                  InstallArgs, read_only=False, category="install")
    def install_dependency(ctx: ToolContext, a: InstallArgs) -> ToolResult:
        for pkg in a.packages:
            if not _PKG.match(pkg) or pkg.startswith("-"):
                raise ToolError(f"Invalid package specifier: {pkg!r}")
        q = " ".join(quote_arg(p) for p in a.packages)
        table = {
            "npm": f"npm install {'--save-dev ' if a.dev else ''}{q}",
            "pnpm": f"pnpm add {'-D ' if a.dev else ''}{q}",
            "yarn": f"yarn add {'-D ' if a.dev else ''}{q}",
            "pip": f"python -m pip install {q}",
            "uv": f"uv add {'--dev ' if a.dev else ''}{q}",
            "poetry": f"poetry add {'--group dev ' if a.dev else ''}{q}",
            "cargo": f"cargo add {q}",
            "composer": f"composer require {'--dev ' if a.dev else ''}{q}",
        }
        if a.manager not in table:
            raise ToolError(f"Unsupported package manager {a.manager!r}. Supported: {', '.join(table)}")
        return execute_command(ctx, table[a.manager], ".", 600)

    @reg.register("start_development_server", "Start a long-running dev server in the background.",
                  DevServerArgs, read_only=False, category="command")
    def start_development_server(ctx: ToolContext, a: DevServerArgs) -> ToolResult:
        existing = ctx.processes.find_running(a.command)
        if existing:
            return ToolResult(True, "Already running.\n" + ctx.processes.output(existing.id))
        ctx.permissions.authorize_command(a.command)
        ctx.audit.record("process_start", command=a.command)
        mp = ctx.processes.start(a.command, ctx.runner.argv_for(a.command) if ctx.settings.sandbox_enabled else None)
        ctx.commands_run.append((a.command, None))
        time.sleep(a.wait_seconds)
        return ToolResult(True, f"Started {mp.id}. Initial output:\n" + ctx.processes.output(mp.id, 40))

    @reg.register("inspect_process_output", "Read recent output of a background process (optionally stop it).",
                  ProcessOutputArgs)
    def inspect_process_output(ctx: ToolContext, a: ProcessOutputArgs) -> ToolResult:
        try:
            text = ctx.processes.output(a.process_id, a.tail_lines)
        except KeyError:
            known = ", ".join(p.id for p in ctx.processes.list()) or "none"
            raise ToolError(f"Unknown process id. Known: {known}") from None
        if a.stop:
            ctx.processes.stop(a.process_id)
            text += "\n[stop requested]"
        return ToolResult(True, text)
