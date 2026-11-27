"""Safe editing engine: validation, diffs, conflict detection, atomic writes, transactions."""
from __future__ import annotations

import difflib
from dataclasses import dataclass
from pathlib import Path

from ..git.undo import Transaction, TransactionLog, UndoReport, atomic_write_bytes, sha256_bytes
from ..security.audit import AuditLog
from ..security.workspace import WorkspaceGuard
from ..utils.errors import ConflictError, ToolError


@dataclass
class TextFile:
    text: str
    encoding: str
    newline: str  # "\n" or "\r\n"
    raw_sha: str


@dataclass
class Preview:
    rel: str
    old: str | None
    new: str | None
    diff: str

    @property
    def changed(self) -> bool:
        return self.old != self.new


def is_binary(data: bytes) -> bool:
    return b"\x00" in data[:8192]


def decode_bytes(data: bytes) -> TextFile:
    if is_binary(data):
        raise ToolError("File appears to be binary; refusing to treat it as text.")
    encoding = "utf-8-sig" if data.startswith(b"\xef\xbb\xbf") else "utf-8"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        encoding = "latin-1"
        text = data.decode(encoding)
    newline = "\r\n" if data.count(b"\r\n") > data.count(b"\n") / 2 and b"\r\n" in data else "\n"
    return TextFile(text.replace("\r\n", "\n"), encoding, newline, sha256_bytes(data) or "")


def make_diff(rel: str, old: str | None, new: str | None) -> str:
    a = (old or "").splitlines(keepends=True)
    b = (new or "").splitlines(keepends=True)
    return "".join(difflib.unified_diff(a, b, fromfile=f"a/{rel}" if old is not None else "/dev/null",
                                        tofile=f"b/{rel}" if new is not None else "/dev/null"))


class Editor:
    """All workspace file mutations go through here."""

    def __init__(self, guard: WorkspaceGuard, log: TransactionLog, audit: AuditLog | None = None,
                 max_bytes: int = 1_000_000):
        self.guard = guard
        self.log = log
        self.audit = audit or AuditLog(None)
        self.max_bytes = max_bytes
        self.reads: dict[str, str] = {}   # rel -> sha of bytes when last read/written by us
        self.tx: Transaction | None = None
        self.session_files: set[str] = set()

    # transactions ------------------------------------------------------------------------
    def begin(self, label: str) -> None:
        self.tx = self.log.begin(label)

    def tx_has_changes(self) -> bool:
        return bool(self.tx and self.tx.records)

    def last_transaction(self) -> Transaction | None:
        txs = self.log.list()
        return txs[-1] if txs else None

    def undo(self, tx_id: str | None = None, force: bool = False) -> UndoReport | None:
        tx = self.log.load(tx_id) if tx_id else self.last_transaction()
        if tx is None:
            return None
        report = self.log.undo(tx.id, force)
        for rel in report.restored:
            self.reads.pop(rel, None)
        self.audit.record("undo", tx=tx.id, restored=report.restored, conflicts=report.conflicts)
        return report

    # reading -----------------------------------------------------------------------------
    def read(self, rel: str, *, track: bool = True) -> TextFile:
        path = self.guard.resolve(rel)
        if not path.is_file():
            raise ToolError(f"Not a file: {rel}")
        size = path.stat().st_size
        if size > self.max_bytes:
            raise ToolError(f"File too large ({size} bytes > limit {self.max_bytes}): {rel}")
        tf = decode_bytes(path.read_bytes())
        if track:
            self.reads[self.guard.rel(path)] = tf.raw_sha
        return tf

    def check_fresh(self, rel: str) -> TextFile:
        """Verify an existing writable file has been read and has not changed on disk."""
        path = self.guard.resolve(rel, for_write=True)
        crel = self.guard.rel(path)
        if path.is_dir():
            raise ToolError(f"Path is a directory: {crel}")
        if not path.is_file():
            raise ToolError(f"File does not exist: {crel}")
        size = path.stat().st_size
        if size > self.max_bytes:
            raise ToolError(f"File too large ({size} bytes > limit {self.max_bytes}): {crel}")
        data = path.read_bytes()
        current_sha = sha256_bytes(data)
        known = self.reads.get(crel)
        if known is None:
            raise ConflictError(f"{crel} has not been read yet. Read it first so changes are made "
                                "against its real content.")
        if known != current_sha:
            raise ConflictError(f"{crel} changed on disk since it was last read (possibly edited by "
                                "you or another process). Re-read it and re-apply the change.")
        return decode_bytes(data)

    # writing -----------------------------------------------------------------------------
    def preview(self, rel: str, new_text: str | None, *, must_exist: bool | None = None) -> Preview:
        """Validate a proposed change and build its diff without touching the disk."""
        path = self.guard.resolve(rel, for_write=True)
        crel = self.guard.rel(path)
        exists = path.is_file()
        if path.is_dir():
            raise ToolError(f"Path is a directory: {crel}")
        if must_exist is True and not exists:
            raise ToolError(f"File does not exist: {crel}")
        if must_exist is False and exists:
            raise ToolError(f"File already exists: {crel} (use write_file or edit_file to modify it)")
        if new_text is not None and len(new_text.encode("utf-8")) > self.max_bytes:
            raise ToolError(f"Proposed content exceeds the size limit of {self.max_bytes} bytes.")
        old_text = None
        if exists:
            data = path.read_bytes()
            current_sha = sha256_bytes(data)
            known = self.reads.get(crel)
            if known is None:
                raise ConflictError(f"{crel} has not been read yet. Read it first so changes are made "
                                    "against its real content.")
            if known != current_sha:
                raise ConflictError(f"{crel} changed on disk since it was last read (possibly edited by "
                                    "you or another process). Re-read it and re-apply the change.")
            old_text = decode_bytes(data).text
        return Preview(crel, old_text, new_text, make_diff(crel, old_text, new_text))

    def apply(self, rel: str, new_text: str | None) -> Preview:
        """Apply a previously previewed change (re-validates conflicts, writes atomically, verifies)."""
        prev = self.preview(rel, new_text)
        path = self.guard.resolve(rel, for_write=True)
        if self.tx is None:
            self.begin("changes")
        self.log.capture(self.tx, prev.rel, path)
        if new_text is None:
            if path.is_file():
                path.unlink()
            self.reads.pop(prev.rel, None)
        else:
            newline, encoding = "\n", "utf-8"
            if path.is_file():
                tf = decode_bytes(path.read_bytes())
                newline, encoding = tf.newline, tf.encoding
            payload = new_text.replace("\n", newline).encode(encoding if encoding != "latin-1" else "utf-8")
            atomic_write_bytes(path, payload)
            written = path.read_bytes()
            if sha256_bytes(written) != sha256_bytes(payload):
                raise ToolError(f"Write verification failed for {prev.rel}.")
            self.reads[prev.rel] = sha256_bytes(written) or ""
        self.log.finalize(self.tx, prev.rel, path)
        self.session_files.add(prev.rel)
        self.audit.record("file_change", path=prev.rel, deleted=new_text is None)
        return prev
