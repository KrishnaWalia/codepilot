"""Safe Git inspection through argv-based subprocess calls (never via a shell)."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from ..security.secrets import redact

_REV = re.compile(r"^[A-Za-z0-9][\w./~^@{}:-]{0,100}$")


class GitError(RuntimeError):
    pass


class GitRepo:
    def __init__(self, root: Path):
        self.root = root

    @staticmethod
    def installed() -> bool:
        return shutil.which("git") is not None

    def run(self, *args: str, timeout: int = 30, check: bool = True) -> str:
        if not self.installed():
            raise GitError("git is not installed.")
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "LC_ALL": "C"}
        try:
            proc = subprocess.run(["git", "-C", str(self.root), *args], capture_output=True, timeout=timeout,
                                  env=env, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise GitError("git command timed out.") from None
        out = proc.stdout.decode("utf-8", errors="replace")
        if check and proc.returncode != 0:
            raise GitError(redact(proc.stderr.decode("utf-8", errors="replace").strip() or "git failed"))
        return out

    def is_repo(self) -> bool:
        try:
            return self.run("rev-parse", "--is-inside-work-tree").strip() == "true"
        except GitError:
            return False

    def status(self) -> str:
        return self.run("status", "--short", "--branch", "--untracked-files=normal")

    def diff(self, staged: bool = False, path: str | None = None) -> str:
        args = ["diff", "--no-color"] + (["--cached"] if staged else [])
        if path:
            args += ["--", path]
        return self.run(*args)

    def log(self, n: int = 10) -> str:
        n = max(1, min(n, 100))
        return self.run("log", f"-n{n}", "--date=short", "--pretty=format:%h %ad %an  %s", check=False)

    def branches(self) -> str:
        return self.run("branch", "--list", "--all", "--no-color", "-vv")

    def show(self, rev: str = "HEAD") -> str:
        if not _REV.match(rev):
            raise GitError("Invalid revision.")
        return self.run("show", "--no-color", "--stat", "--patch", "--max-count=1", rev)

    def head(self) -> str | None:
        try:
            return self.run("rev-parse", "HEAD").strip()
        except GitError:
            return None

    def snapshot_commit(self) -> str | None:
        """``git stash create`` builds a commit of tracked changes without touching the tree/index."""
        try:
            sha = self.run("stash", "create", "codepilot checkpoint").strip()
        except GitError:
            return None
        return sha or self.head()

    def set_ref(self, ref: str, sha: str) -> None:
        self.run("update-ref", ref, sha)
