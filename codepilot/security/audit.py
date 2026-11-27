"""Append-only JSONL audit trail with credential redaction."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from .secrets import redact


class AuditLog:
    def __init__(self, path: Path | None, session_id: str = ""):
        self.path = path
        self.session_id = session_id
        self._lock = threading.Lock()
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, event: str, **fields: Any) -> None:
        if not self.path:
            return
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "session": self.session_id, "event": event}
        for k, v in fields.items():
            entry[k] = redact(v) if isinstance(v, str) else v
        line = redact(json.dumps(entry, default=str, ensure_ascii=False))
        with self._lock:
            try:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass  # auditing must never crash the agent

    def tail(self, n: int = 20) -> list[str]:
        if not self.path or not self.path.exists():
            return []
        return self.path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]
