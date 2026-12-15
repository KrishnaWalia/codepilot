"""File-system tools."""
from __future__ import annotations

import fnmatch
import os
from typing import Optional

from ..context.scanner import LANGUAGES
from ..context.symbols import extract_imports, extract_symbols
from ..security.secrets import is_sensitive_path
from ..security.validation import Field, StrictArgs
from ..security.workspace import IGNORED_DIRS
from ..utils.errors import PermissionDenied, ToolError
from .editor import Preview, decode_bytes, make_diff
from .registry import ToolContext, ToolRegistry, ToolResult

MAX_READ_LINES = 800
MAX_READ_CHARS = 40_000


class PathArg(StrictArgs):
    path: str = Field(description="Path relative to the workspace root.")


class ListDirArgs(StrictArgs):
    path: str = Field(".", description="Directory to list.")
    max_entries: int = Field(200, ge=1, le=1000)


class FindFilesArgs(StrictArgs):
    pattern: str = Field(description="Glob pattern such as '*.py' or 'src/**/*.tsx'.")
    path: str = Field(".", description="Directory to search from.")
    max_results: int = Field(100, ge=1, le=500)


class ReadArgs(StrictArgs):
    path: str
    start_line: int = Field(1, ge=1)
    end_line: Optional[int] = Field(None, ge=1, description="Inclusive end line; omit to read to the limit.")
    line_numbers: bool = False


class ReadManyArgs(StrictArgs):
    paths: list[str] = Field(min_length=1, max_length=10)


class CreateArgs(StrictArgs):
    path: str
    content: str


class WriteArgs(StrictArgs):
    path: str
    content: str = Field(description="Complete new file content. Existing files must be read first.")


class EditArgs(StrictArgs):
    path: str
    old_string: str = Field(min_length=1, description="Exact text to replace (must match once unless replace_all).")
    new_string: str
    replace_all: bool = False


class MoveCopyArgs(StrictArgs):
    source: str
    destination: str


class DiffArgs(StrictArgs):
    path: str
    new_content: Optional[str] = Field(None, description="Proposed content to diff against the current file.")
    other_path: Optional[str] = Field(None, description="Second file to compare against.")


def _near_match_hint(text: str, needle: str) -> str:
    first = next((ln.strip() for ln in needle.splitlines() if ln.strip()), "")
    if not first:
        return ""
    lines = text.splitlines()
    hits = [str(i) for i, ln in enumerate(lines, 1) if ln.strip() == first]
    if not hits and len(first) >= 6:
        hits = [str(i) for i, ln in enumerate(lines, 1) if first in ln.strip()]
    if not hits:
        return ""
    return f" Closest match(es) near line(s): {', '.join(hits[:3])}."


def _authorize(ctx: ToolContext, prev: Preview, verb: str) -> None:
    category = "delete" if prev.new is None else "write"
    if ctx.permissions.decision(category) == "deny":
        raise PermissionDenied(f"{ctx.permissions.mode.capitalize()} mode does not allow '{category}'. "
                               f"Nothing was changed. Proposed change preview:\n{prev.diff or '(no differences)'}")
    ctx.permissions.authorize(category, f"{verb} {prev.rel}", prev.diff)


def _commit(ctx: ToolContext, rel: str, new_text: str | None, verb: str, *, must_exist=None) -> ToolResult:
    prev = ctx.editor.preview(rel, new_text, must_exist=must_exist)
    if not prev.changed:
        return ToolResult(True, f"No changes needed for {prev.rel} (content already identical).")
    _authorize(ctx, prev, verb)
    ctx.editor.apply(rel, new_text)
    ctx.change_counter += 1
    if new_text is None:
        return ToolResult(True, f"Deleted {prev.rel}.", data={"path": prev.rel})
    check = ctx.editor.read(prev.rel).text   # re-read to verify
    ok = check == new_text.replace("\r\n", "\n")
    added = sum(1 for l in prev.diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
    removed = sum(1 for l in prev.diff.splitlines() if l.startswith("-") and not l.startswith("---"))
    past = {"create": "Created", "overwrite": "Updated", "edit": "Edited"}.get(verb, verb.capitalize() + "d")
    return ToolResult(ok, f"{past} {prev.rel} (+{added}/-{removed} lines)"
                      + ("" if ok else " WARNING: re-read content differs from what was written."),
                      data={"path": prev.rel})


def register_tools(reg: ToolRegistry) -> None:
    @reg.register("list_directory", "List files and subdirectories of a workspace directory.", ListDirArgs)
    def list_directory(ctx: ToolContext, a: ListDirArgs) -> ToolResult:
        d = ctx.guard.resolve(a.path)
        if not d.is_dir():
            raise ToolError(f"Not a directory: {a.path}")
        entries, hidden = [], 0
        for name in sorted(os.listdir(d)):
            rel = ctx.guard.rel(d / name)
            if is_sensitive_path(rel):
                hidden += 1
                continue
            if (d / name).is_dir():
                entries.append(name + "/" + ("  (ignored by default)" if name in IGNORED_DIRS else ""))
            else:
                entries.append(f"{name}  ({(d / name).stat().st_size} bytes)")
        shown = entries[: a.max_entries]
        extra = f"\n... {len(entries) - len(shown)} more" if len(entries) > len(shown) else ""
        note = f"\n({hidden} sensitive entries hidden)" if hidden else ""
        return ToolResult(True, f"{ctx.guard.rel(d)}/\n" + "\n".join(shown) + extra + note)

    @reg.register("find_files", "Find files by glob pattern (e.g. '*.py', 'src/**/*.ts').", FindFilesArgs)
    def find_files(ctx: ToolContext, a: FindFilesArgs) -> ToolResult:
        base = ctx.guard.resolve(a.path)
        found = []
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS and not os.path.islink(os.path.join(dirpath, d))]
            for fn in filenames:
                rel = ctx.guard.rel(ctx.guard.root / os.path.relpath(os.path.join(dirpath, fn), ctx.guard.root))
                if is_sensitive_path(rel):
                    continue
                sub = os.path.relpath(os.path.join(dirpath, fn), base).replace("\\", "/")
                if fnmatch.fnmatch(fn, a.pattern) or fnmatch.fnmatch(sub, a.pattern) or fnmatch.fnmatch(rel, a.pattern):
                    found.append(rel)
                    if len(found) >= a.max_results:
                        return ToolResult(True, "\n".join(found) + f"\n(stopped at {a.max_results} results)")
        return ToolResult(True, "\n".join(found) if found else "No files matched.")

    def _read(ctx: ToolContext, path: str, start: int = 1, end: int | None = None, numbers: bool = False) -> str:
        tf = ctx.editor.read(path)
        lines = tf.text.split("\n")
        total = len(lines)
        stop = min(end or total, start + MAX_READ_LINES - 1, total)
        chunk = lines[start - 1: stop]
        body = "\n".join(f"{start + i}\t{l}" for i, l in enumerate(chunk)) if numbers else "\n".join(chunk)
        truncated = ""
        if len(body) > MAX_READ_CHARS:
            body, truncated = body[:MAX_READ_CHARS], " (output cut at character limit)"
        if stop < total or truncated:
            truncated += f"\n[showing lines {start}-{stop} of {total}; use start_line/end_line to read more]"
        return f"=== {ctx.guard.rel(ctx.guard.resolve(path))} ({total} lines) ===\n{body}{truncated}"

    @reg.register("read_file", "Read a text file (optionally a line range). Required before editing a file.", ReadArgs)
    def read_file(ctx: ToolContext, a: ReadArgs) -> ToolResult:
        return ToolResult(True, _read(ctx, a.path, a.start_line, a.end_line, a.line_numbers))

    @reg.register("read_multiple_files", "Read up to 10 text files at once.", ReadManyArgs)
    def read_multiple_files(ctx: ToolContext, a: ReadManyArgs) -> ToolResult:
        parts = []
        for p in a.paths:
            try:
                parts.append(_read(ctx, p))
            except (ToolError, PermissionError) as exc:
                parts.append(f"=== {p} ===\nERROR: {exc}")
        return ToolResult(True, "\n\n".join(parts))

    @reg.register("create_file", "Create a NEW file (fails if it exists). Parent directories are created.",
                  CreateArgs, read_only=False, category="write")
    def create_file(ctx: ToolContext, a: CreateArgs) -> ToolResult:
        return _commit(ctx, a.path, a.content, "create", must_exist=False)

    @reg.register("write_file", "Replace the full content of a file (read it first) or create it.",
                  WriteArgs, read_only=False, category="write")
    def write_file(ctx: ToolContext, a: WriteArgs) -> ToolResult:
        return _commit(ctx, a.path, a.content, "overwrite" if ctx.guard.resolve(a.path, for_write=True).exists() else "create")

    @reg.register("edit_file", "Targeted edit: replace an exact string in a file (read it first).",
                  EditArgs, read_only=False, category="write")
    def edit_file(ctx: ToolContext, a: EditArgs) -> ToolResult:
        tf = ctx.editor.check_fresh(a.path)
        count = tf.text.count(a.old_string)
        if count == 0:
            hint = _near_match_hint(tf.text, a.old_string)
            raise ToolError(
                "old_string was not found. Re-read the file and copy the exact text including whitespace." + hint
            )
        if count > 1 and not a.replace_all:
            raise ToolError(f"old_string matches {count} places; add more context to make it unique or set replace_all.")
        new_text = tf.text.replace(a.old_string, a.new_string) if a.replace_all else tf.text.replace(a.old_string, a.new_string, 1)
        return _commit(ctx, a.path, new_text, "edit", must_exist=True)

    @reg.register("delete_file", "Delete a file (requires explicit user confirmation; undoable).",
                  PathArg, read_only=False, category="delete")
    def delete_file(ctx: ToolContext, a: PathArg) -> ToolResult:
        p = ctx.guard.resolve(a.path, for_write=True)
        if p.is_dir():
            raise ToolError("Refusing to delete a directory; delete files individually.")
        ctx.editor.read(a.path)  # records hash + validates text file
        return _commit(ctx, a.path, None, "delete", must_exist=True)

    @reg.register("copy_file", "Copy a text file to a new path (destination must not exist).",
                  MoveCopyArgs, read_only=False, category="write")
    def copy_file(ctx: ToolContext, a: MoveCopyArgs) -> ToolResult:
        text = ctx.editor.read(a.source).text
        return _commit(ctx, a.destination, text, "create", must_exist=False)

    @reg.register("move_file", "Move/rename a text file (destination must not exist). Undoable.",
                  MoveCopyArgs, read_only=False, category="write")
    def move_file(ctx: ToolContext, a: MoveCopyArgs) -> ToolResult:
        src = ctx.guard.resolve(a.source, for_write=True)
        text = ctx.editor.read(a.source).text
        first = _commit(ctx, a.destination, text, "create", must_exist=False)
        if not first.ok:
            return first
        ctx.permissions.authorize("delete", f"remove original {ctx.guard.rel(src)} after move",
                                  make_diff(ctx.guard.rel(src), text, None))
        ctx.editor.apply(a.source, None)
        ctx.change_counter += 1
        return ToolResult(True, f"Moved {a.source} -> {a.destination}.")

    @reg.register("create_directory", "Create a directory (and parents).", PathArg, read_only=False, category="write")
    def create_directory(ctx: ToolContext, a: PathArg) -> ToolResult:
        p = ctx.guard.resolve(a.path, for_write=True)
        if p.exists():
            return ToolResult(True, f"Already exists: {ctx.guard.rel(p)}")
        ctx.permissions.authorize("write", f"create directory {ctx.guard.rel(p)}", "")
        p.mkdir(parents=True, exist_ok=True)
        ctx.audit.record("mkdir", path=ctx.guard.rel(p))
        return ToolResult(True, f"Created directory {ctx.guard.rel(p)}")

    @reg.register("file_diff", "Show a unified diff between a file and proposed content or another file.", DiffArgs)
    def file_diff(ctx: ToolContext, a: DiffArgs) -> ToolResult:
        left = ctx.editor.read(a.path, track=False).text
        if a.new_content is not None:
            right, name = a.new_content, a.path
        elif a.other_path:
            right, name = ctx.editor.read(a.other_path, track=False).text, a.other_path
        else:
            raise ToolError("Provide new_content or other_path.")
        diff = make_diff(a.path, left, right) if name == a.path else make_diff(f"{a.path} vs {name}", left, right)
        return ToolResult(True, diff or "Files are identical.")

    @reg.register("inspect_file", "Summarise a file: size, language, line count, symbols and imports.", PathArg)
    def inspect_file(ctx: ToolContext, a: PathArg) -> ToolResult:
        p = ctx.guard.resolve(a.path)
        if not p.is_file():
            raise ToolError(f"Not a file: {a.path}")
        tf = decode_bytes(p.read_bytes()) if p.stat().st_size <= ctx.settings.max_file_bytes else None
        if tf is None:
            return ToolResult(True, f"{a.path}: {p.stat().st_size} bytes (too large to analyse)")
        rel = ctx.guard.rel(p)
        syms = extract_symbols(rel, tf.text)
        imports = sorted(set(extract_imports(rel, tf.text)))
        lang = LANGUAGES.get(os.path.splitext(rel)[1].lower(), "unknown")
        out = [f"{rel}: {p.stat().st_size} bytes, {len(tf.text.splitlines())} lines, language: {lang}, "
               f"encoding: {tf.encoding}, newlines: {'CRLF' if tf.newline == chr(13) + chr(10) else 'LF'}"]
        if syms:
            out.append("Symbols:\n" + "\n".join(f"  {s.line}: {s.kind} {s.name}" for s in syms[:80]))
        if imports:
            out.append("Imports: " + ", ".join(imports[:40]))
        return ToolResult(True, "\n".join(out))
