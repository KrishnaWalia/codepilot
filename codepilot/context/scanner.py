"""Bounded, symlink-safe file-tree indexing."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from ..security.secrets import is_sensitive_path
from ..security.workspace import IGNORED_DIRS, WorkspaceGuard

LANGUAGES = {
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".java": "Java", ".c": "C", ".h": "C", ".cpp": "C++",
    ".cc": "C++", ".hpp": "C++", ".go": "Go", ".rs": "Rust", ".php": "PHP", ".html": "HTML", ".css": "CSS",
    ".scss": "CSS", ".rb": "Ruby", ".cs": "C#", ".kt": "Kotlin", ".swift": "Swift", ".vue": "Vue",
    ".svelte": "Svelte", ".sh": "Shell", ".ps1": "PowerShell", ".sql": "SQL",
}
BINARY_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".pdf", ".zip", ".gz", ".tar", ".exe", ".dll", ".so", ".dylib",
    ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4", ".mov", ".pyc", ".class", ".jar", ".bin", ".sqlite",
    ".db", ".lock", ".webp", ".svgz", ".7z",
}


@dataclass
class FileEntry:
    rel: str
    size: int

    @property
    def ext(self) -> str:
        return os.path.splitext(self.rel)[1].lower()


@dataclass
class ScanResult:
    files: list[FileEntry] = field(default_factory=list)
    dirs: list[str] = field(default_factory=list)
    truncated: bool = False
    sensitive_skipped: int = 0
    env_files: list[str] = field(default_factory=list)  # names only, never contents

    def by_ext(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for f in self.files:
            lang = LANGUAGES.get(f.ext)
            if lang:
                counts[lang] = counts.get(lang, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: -kv[1]))


def scan_workspace(guard: WorkspaceGuard, max_files: int = 5000, max_depth: int = 12) -> ScanResult:
    res = ScanResult()
    root = str(guard.root)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        depth = dirpath[len(root):].count(os.sep)
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS
                             and not os.path.islink(os.path.join(dirpath, d)))
        if depth >= max_depth:
            dirnames[:] = []
        rel_dir = guard.rel(guard.root / os.path.relpath(dirpath, root))
        if rel_dir != ".":
            res.dirs.append(rel_dir)
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            rel = guard.rel(guard.root / os.path.relpath(full, root))
            if is_sensitive_path(rel):
                res.sensitive_skipped += 1
                if name.lower().startswith(".env"):
                    res.env_files.append(rel)
                continue
            if os.path.islink(full):
                try:
                    guard.resolve(rel)
                except PermissionError:
                    continue
            if os.path.splitext(name)[1].lower() in BINARY_EXT:
                continue
            if len(res.files) >= max_files:
                res.truncated = True
                return res
            try:
                res.files.append(FileEntry(rel, os.path.getsize(full)))
            except OSError:
                continue
    return res


def render_tree(scan: ScanResult, max_lines: int = 80, max_depth: int = 3) -> str:
    """Compact directory tree built from the scan."""
    lines: list[str] = []
    counts: dict[str, int] = {}
    for f in scan.files:
        parent = os.path.dirname(f.rel) or "."
        counts[parent] = counts.get(parent, 0) + 1
    shown_dirs = sorted({d for d in scan.dirs if d.count("/") < max_depth})
    top_files = [f.rel for f in scan.files if "/" not in f.rel]
    for d in shown_dirs:
        indent = "  " * d.count("/")
        lines.append(f"{indent}{d.rsplit('/', 1)[-1]}/  ({counts.get(d, 0)} files)")
    lines.extend(top_files[:40])
    if len(lines) > max_lines:
        lines = lines[:max_lines] + [f"... ({len(lines) - max_lines} more entries)"]
    if scan.truncated:
        lines.append("... (scan truncated: file limit reached)")
    return "\n".join(lines)
