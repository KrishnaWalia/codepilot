"""Transaction log for CodePilot-owned file changes (basis of /undo).

Each transaction stores the pre-change bytes of every file CodePilot touched plus the hash of
the file *after* CodePilot's write. Undo restores a file only if its current hash still equals
that "after" hash, so concurrent user edits are never silently discarded. Git is not involved,
and nothing resembling ``git reset --hard`` is ever used.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..security.workspace import WorkspaceGuard


def sha256_bytes(data: bytes | None) -> str | None:
    return hashlib.sha256(data).hexdigest() if data is not None else None


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".cp-tmp-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        if path.exists():
            try:
                os.chmod(tmp, path.stat().st_mode & 0o777)
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


@dataclass
class Record:
    path: str
    existed: bool
    backup: str | None
    after_sha: str | None = None


@dataclass
class Transaction:
    id: str
    label: str
    created_at: float
    records: list[Record] = field(default_factory=list)

    def find(self, rel: str) -> Record | None:
        return next((r for r in self.records if r.path == rel), None)


@dataclass
class UndoReport:
    tx_id: str
    restored: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not self.conflicts


class TransactionLog:
    def __init__(self, store_dir: Path, guard: WorkspaceGuard):
        self.dir = store_dir
        self.guard = guard
        self.dir.mkdir(parents=True, exist_ok=True)

    # persistence -------------------------------------------------------------------------
    def _manifest(self, tx_id: str) -> Path:
        return self.dir / tx_id / "manifest.json"

    def save(self, tx: Transaction) -> None:
        (self.dir / tx.id).mkdir(parents=True, exist_ok=True)
        data = {"id": tx.id, "label": tx.label, "created_at": tx.created_at,
                "records": [r.__dict__ for r in tx.records]}
        self._manifest(tx.id).write_text(json.dumps(data, indent=2), encoding="utf-8")

    def load(self, tx_id: str) -> Transaction | None:
        try:
            d = json.loads(self._manifest(tx_id).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return Transaction(d["id"], d["label"], d["created_at"], [Record(**r) for r in d["records"]])

    def list(self) -> list[Transaction]:
        """Transactions that still have something to undo, oldest first."""
        txs = [t for p in self.dir.iterdir() if p.is_dir() and (t := self.load(p.name)) and t.records]
        return sorted(txs, key=lambda t: (t.created_at, t.id))

    # operations ----------------------------------------------------------------------------
    def begin(self, label: str) -> Transaction:
        return Transaction(f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:4]}", label[:80], time.time())

    def capture(self, tx: Transaction, rel: str, absolute: Path) -> None:
        """Snapshot the file's state before CodePilot changes it (first touch only)."""
        if tx.find(rel):
            return
        existed = absolute.is_file()
        backup = None
        if existed:
            backup = f"{len(tx.records)}.bak"
            (self.dir / tx.id).mkdir(parents=True, exist_ok=True)
            (self.dir / tx.id / backup).write_bytes(absolute.read_bytes())
        tx.records.append(Record(rel, existed, backup))

    def finalize(self, tx: Transaction, rel: str, absolute: Path) -> None:
        rec = tx.find(rel)
        if rec:
            rec.after_sha = sha256_bytes(absolute.read_bytes() if absolute.is_file() else None)
        self.save(tx)

    def undo(self, tx_id: str, force: bool = False) -> UndoReport:
        tx = self.load(tx_id)
        report = UndoReport(tx_id)
        if tx is None:
            return report
        remaining: list[Record] = []
        for rec in reversed(tx.records):
            abs_path = self.guard.resolve(rec.path, allow_sensitive=True, for_write=True)
            current = sha256_bytes(abs_path.read_bytes() if abs_path.is_file() else None)
            if not force and current != rec.after_sha:
                report.conflicts.append(rec.path)
                remaining.append(rec)
                continue
            if rec.existed and rec.backup:
                atomic_write_bytes(abs_path, (self.dir / tx.id / rec.backup).read_bytes())
            elif abs_path.is_file():
                abs_path.unlink()
            report.restored.append(rec.path)
        tx.records = list(reversed(remaining))
        self.save(tx)
        return report
