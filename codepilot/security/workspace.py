"""Workspace boundary enforcement (application-level, not an OS sandbox)."""
from __future__ import annotations

import os
from pathlib import Path

from .secrets import is_sensitive_path

IGNORED_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".mypy_cache", ".pytest_cache",
    ".ruff_cache", "dist", "build", "target", ".next", ".nuxt", ".idea", ".vscode", ".gradle",
    ".tox", "coverage", ".turbo", ".cache", ".codepilot", "site-packages", ".svelte-kit",
}
PROTECTED_WRITE_DIRS = {".git", ".codepilot"}


def _within(path: str, root: str) -> bool:
    p, r = os.path.normcase(path), os.path.normcase(root)
    try:
        return os.path.commonpath([p, r]) == r
    except ValueError:  # different drives on Windows
        return False


class WorkspaceGuard:
    """Resolves model-supplied paths and rejects anything outside the workspace."""

    def __init__(self, root: str | Path):
        self.root = Path(os.path.realpath(str(root)))

    def resolve(self, path: str, *, allow_sensitive: bool = False, for_write: bool = False) -> Path:
        if not isinstance(path, str) or not path.strip() or "\x00" in path:
            raise PermissionError("Invalid path.")
        p = Path(path)
        candidate = p if p.is_absolute() else self.root / p
        resolved = os.path.realpath(str(candidate))  # follows symlinks (escape protection)
        if not _within(resolved, str(self.root)):
            raise PermissionError(f"Path is outside the workspace: {path}")
        out = Path(resolved)
        rel = self.rel(out)
        if not allow_sensitive and is_sensitive_path(rel):
            raise PermissionError(f"Access to sensitive file is blocked: {rel}")
        if for_write and any(part in PROTECTED_WRITE_DIRS for part in Path(rel).parts):
            raise PermissionError(f"Writing inside protected directory is blocked: {rel}")
        return out

    def rel(self, path: Path) -> str:
        try:
            r = os.path.relpath(str(path), str(self.root))
        except ValueError:
            return str(path)
        return "." if r == "." else Path(r).as_posix()

    def is_ignored_dir(self, name: str) -> bool:
        return name in IGNORED_DIRS
