"""Git tools (read-only inspection plus CodePilot-owned checkpoints)."""
from __future__ import annotations

from typing import Optional

from ..git.repository import GitError
from ..security.secrets import is_sensitive_path
from ..security.validation import Field, StrictArgs
from ..utils.errors import ToolError
from .registry import ToolContext, ToolRegistry, ToolResult


class NoArgs(StrictArgs):
    pass


class GitDiffArgs(StrictArgs):
    staged: bool = False
    path: Optional[str] = None


class GitLogArgs(StrictArgs):
    count: int = Field(10, ge=1, le=100)


class GitShowArgs(StrictArgs):
    revision: str = Field("HEAD", max_length=100)


class CheckpointArgs(StrictArgs):
    label: str = Field("checkpoint", max_length=80)


class RestoreArgs(StrictArgs):
    checkpoint_id: str = Field(max_length=40, description="Id from git_checkpoint (e.g. cp-ab12cd).")


def _need_repo(ctx: ToolContext) -> None:
    if not ctx.repo.installed():
        raise ToolError("git is not installed.")
    if not ctx.repo.is_repo():
        raise ToolError("This workspace is not a Git repository.")


def _strip_sensitive(diff: str) -> str:
    """Drop per-file sections of diffs for sensitive files."""
    out, skip = [], False
    for line in diff.splitlines():
        if line.startswith("diff --git"):
            parts = line.split(" b/", 1)
            skip = len(parts) == 2 and is_sensitive_path(parts[1])
            if skip:
                out.append(f"{line}\n[content hidden: sensitive file]")
        if not skip:
            out.append(line)
    return "\n".join(out)


def register_tools(reg: ToolRegistry) -> None:
    @reg.register("git_status", "Show Git working-tree status and branch.", NoArgs)
    def git_status(ctx: ToolContext, a: NoArgs) -> ToolResult:
        _need_repo(ctx)
        return ToolResult(True, ctx.repo.status() or "Clean working tree.")

    @reg.register("git_diff", "Show unstaged (or staged) changes, optionally for one path.", GitDiffArgs)
    def git_diff(ctx: ToolContext, a: GitDiffArgs) -> ToolResult:
        _need_repo(ctx)
        path = ctx.guard.rel(ctx.guard.resolve(a.path)) if a.path else None
        return ToolResult(True, _strip_sensitive(ctx.repo.diff(a.staged, path)) or "No differences.")

    @reg.register("git_log", "Show recent commits.", GitLogArgs)
    def git_log(ctx: ToolContext, a: GitLogArgs) -> ToolResult:
        _need_repo(ctx)
        return ToolResult(True, ctx.repo.log(a.count) or "No commits yet.")

    @reg.register("git_branch", "List branches.", NoArgs)
    def git_branch(ctx: ToolContext, a: NoArgs) -> ToolResult:
        _need_repo(ctx)
        return ToolResult(True, ctx.repo.branches() or "No branches.")

    @reg.register("git_show", "Show a commit (stat + patch).", GitShowArgs)
    def git_show(ctx: ToolContext, a: GitShowArgs) -> ToolResult:
        _need_repo(ctx)
        try:
            return ToolResult(True, _strip_sensitive(ctx.repo.show(a.revision)))
        except GitError as exc:
            raise ToolError(str(exc)) from None

    @reg.register("git_checkpoint", "Create a CodePilot checkpoint so later CodePilot edits can be rolled back.",
                  CheckpointArgs, read_only=False, category="git_write")
    def git_checkpoint(ctx: ToolContext, a: CheckpointArgs) -> ToolResult:
        ctx.permissions.authorize("git_write", f"create checkpoint '{a.label}' "
                                  "(stores a reference under refs/codepilot/; no commit on your branch)", "")
        cp = ctx.checkpoints.create(a.label)
        return ToolResult(True, f"Created checkpoint {cp.id} ('{cp.label}')"
                          + (f", Git snapshot ref {cp.git_ref}" if cp.git_ref else ", no Git snapshot (not a repo)"))

    @reg.register("git_restore_checkpoint",
                  "Undo ONLY the CodePilot-made file changes created after a checkpoint (conflict-safe).",
                  RestoreArgs, read_only=False, category="write")
    def git_restore_checkpoint(ctx: ToolContext, a: RestoreArgs) -> ToolResult:
        cps = {c.id: c for c in ctx.checkpoints.list()}
        cp = cps.get(a.checkpoint_id)
        if cp is None:
            raise ToolError(f"Unknown checkpoint. Known: {', '.join(cps) or 'none'}")
        later = [t for t in ctx.checkpoints.log.list() if t.id not in cp.seen_tx]
        files = sorted({r.path for t in later for r in t.records})
        if not files:
            return ToolResult(True, "Nothing to restore: no CodePilot changes since this checkpoint.")
        ctx.permissions.authorize("write", f"restore checkpoint {cp.id}: revert {len(files)} CodePilot-changed file(s)",
                                  "\n".join(files))
        reports = ctx.checkpoints.restore(cp.id)
        ctx.change_counter += 1
        restored = [f for r in reports for f in r.restored]
        conflicts = [f for r in reports for f in r.conflicts]
        msg = f"Restored {len(restored)} file(s): {', '.join(restored)}"
        if conflicts:
            msg += f"\nSKIPPED (modified since by someone else, left untouched): {', '.join(conflicts)}"
        return ToolResult(not conflicts, msg)
