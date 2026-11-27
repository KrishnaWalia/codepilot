"""Code search: ripgrep when available, pure-Python fallback otherwise."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from typing import Optional

from ..context.scanner import BINARY_EXT
from ..context.symbols import extract_symbols
from ..security.secrets import is_sensitive_path
from ..security.validation import Field, StrictArgs
from ..security.workspace import IGNORED_DIRS
from ..utils.errors import ToolError
from .registry import ToolContext, ToolRegistry, ToolResult


class SearchArgs(StrictArgs):
    pattern: str = Field(min_length=1, max_length=300, description="Text (or regex if is_regex) to find.")
    path: str = Field(".", description="Directory or file to search.")
    glob: Optional[str] = Field(None, description="Only search files matching this glob, e.g. '*.py'.")
    is_regex: bool = False
    ignore_case: bool = True
    max_results: int = Field(60, ge=1, le=300)


class SymbolArgs(StrictArgs):
    name: str = Field(min_length=1, max_length=100, description="Symbol name or substring.")
    kind: Optional[str] = Field(None, description="function, class, method or type.")
    max_results: int = Field(40, ge=1, le=200)


def ripgrep_available() -> bool:
    return shutil.which("rg") is not None


def search_text(ctx: ToolContext, pattern: str, path: str = ".", glob: str | None = None, is_regex: bool = False,
                ignore_case: bool = True, max_results: int = 60) -> list[str]:
    base = ctx.guard.resolve(path)
    if is_regex:
        try:
            rx = re.compile(pattern, re.I if ignore_case else 0)
        except re.error as exc:
            raise ToolError(f"Invalid regex: {exc}") from None
    else:
        rx = re.compile(re.escape(pattern), re.I if ignore_case else 0)
    results: list[str] = []
    if ripgrep_available():
        cmd = ["rg", "--line-number", "--no-heading", "--color", "never", "--max-filesize", "1M",
               "--max-columns", "300", "--no-follow", "-e", pattern]
        cmd += ["-i"] if ignore_case else ["-s"]
        if not is_regex:
            cmd.append("-F")
        if glob:
            cmd += ["--glob", glob]
        for d in IGNORED_DIRS:
            cmd += ["--glob", f"!{d}/"]
        cmd += ["--glob", "!.env*", "--glob", "!*.pem", "--glob", "!*.key", "--glob", "!id_rsa*", "--", str(base)]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=30, cwd=str(ctx.guard.root),
                                  stdin=subprocess.DEVNULL)
            for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
                m = re.match(r"^(.*?):(\d+):(.*)$", line) if not re.match(r"^[A-Za-z]:[\\/]", line) else \
                    re.match(r"^([A-Za-z]:[^:]*):(\d+):(.*)$", line)
                if not m:
                    continue
                rel = ctx.guard.rel(ctx.guard.root / os.path.relpath(m.group(1), ctx.guard.root)) \
                    if os.path.isabs(m.group(1)) else m.group(1).replace("\\", "/")
                if is_sensitive_path(rel):
                    continue
                results.append(f"{rel}:{m.group(2)}: {m.group(3).strip()[:200]}")
                if len(results) >= max_results:
                    break
            return results
        except (OSError, subprocess.TimeoutExpired):
            results = []
    deadline = time.time() + 20
    files = [str(base)] if base.is_file() else None
    for dirpath, dirnames, filenames in ([(os.path.dirname(files[0]), [], [os.path.basename(files[0])])] if files
                                         else os.walk(base)):
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS and not os.path.islink(os.path.join(dirpath, d))]
        for fn in filenames:
            if os.path.splitext(fn)[1].lower() in BINARY_EXT:
                continue
            full = os.path.join(dirpath, fn)
            rel = ctx.guard.rel(ctx.guard.root / os.path.relpath(full, ctx.guard.root))
            if is_sensitive_path(rel) or (glob and not re.fullmatch(_glob_rx(glob), fn)):
                continue
            try:
                if os.path.getsize(full) > 1_000_000:
                    continue
                if os.path.islink(full):
                    ctx.guard.resolve(rel)
                with open(full, "r", encoding="utf-8", errors="ignore") as fh:
                    for i, line in enumerate(fh, 1):
                        if len(line) < 2000 and rx.search(line):
                            results.append(f"{rel}:{i}: {line.strip()[:200]}")
                            if len(results) >= max_results:
                                return results
            except (OSError, PermissionError):
                continue
            if time.time() > deadline:
                results.append("(search stopped: time limit reached)")
                return results
    return results


def _glob_rx(glob: str) -> str:
    import fnmatch
    return fnmatch.translate(glob)


def register_tools(reg: ToolRegistry) -> None:
    @reg.register("search_code", "Search file contents for text or a regex across the workspace.", SearchArgs)
    def search_code(ctx: ToolContext, a: SearchArgs) -> ToolResult:
        hits = search_text(ctx, a.pattern, a.path, a.glob, a.is_regex, a.ignore_case, a.max_results)
        if not hits:
            return ToolResult(True, "No matches.")
        tail = f"\n(limit of {a.max_results} results reached)" if len(hits) >= a.max_results else ""
        return ToolResult(True, "\n".join(hits) + tail)

    @reg.register("find_symbol", "Find where a function/class/method/type is defined.", SymbolArgs)
    def find_symbol(ctx: ToolContext, a: SymbolArgs) -> ToolResult:
        from ..context.scanner import scan_workspace
        scan = scan_workspace(ctx.guard)
        needle = a.name.lower()
        out = []
        for f in scan.files:
            if f.size > 300_000 or f.ext in (".md", ".json", ".txt"):
                continue
            try:
                text = (ctx.guard.root / f.rel).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for s in extract_symbols(f.rel, text):
                if needle in s.name.lower() and (not a.kind or s.kind == a.kind):
                    out.append(f"{f.rel}:{s.line}: {s.kind} {s.name}")
                    if len(out) >= a.max_results:
                        return ToolResult(True, "\n".join(out) + "\n(result limit reached)")
        return ToolResult(True, "\n".join(out) if out else "No matching symbols.")
