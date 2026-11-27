"""CodePilot checkpoints: named markers in the transaction history.

A checkpoint records which transactions existed when it was made. Restoring a checkpoint undoes
only the CodePilot-owned transactions created *after* it (newest first), with per-file conflict
detection. When inside a Git repo a reference snapshot is also stored under
``refs/codepilot/checkpoints/`` for manual recovery; Git state itself is never reset.
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from .repository import GitError, GitRepo
from .undo import TransactionLog, UndoReport


@dataclass
class Checkpoint:
    id: str
    label: str
    created_at: float
    seen_tx: list[str]
    git_ref: str | None = None


class CheckpointManager:
    def __init__(self, store_dir: Path, log: TransactionLog, repo: GitRepo | None = None):
        self.path = store_dir / "checkpoints.json"
        self.log = log
        self.repo = repo

    def _load(self) -> list[Checkpoint]:
        try:
            return [Checkpoint(**c) for c in json.loads(self.path.read_text(encoding="utf-8"))]
        except (OSError, ValueError):
            return []

    def _save(self, items: list[Checkpoint]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps([c.__dict__ for c in items], indent=2), encoding="utf-8")

    def list(self) -> list[Checkpoint]:
        return self._load()

    def create(self, label: str = "checkpoint") -> Checkpoint:
        cp = Checkpoint(f"cp-{uuid.uuid4().hex[:6]}", label[:80], time.time(), [t.id for t in self.log.list()])
        if self.repo and self.repo.is_repo():
            try:
                sha = self.repo.snapshot_commit()
                if sha:
                    ref = f"refs/codepilot/checkpoints/{cp.id}"
                    self.repo.set_ref(ref, sha)
                    cp.git_ref = ref
            except GitError:
                pass
        items = self._load()
        items.append(cp)
        self._save(items)
        return cp

    def restore(self, checkpoint_id: str) -> list[UndoReport]:
        cp = next((c for c in self._load() if c.id == checkpoint_id), None)
        if cp is None:
            raise KeyError(f"Unknown checkpoint: {checkpoint_id}")
        later = [t for t in self.log.list() if t.id not in cp.seen_tx]
        return [self.log.undo(t.id) for t in reversed(later)]
