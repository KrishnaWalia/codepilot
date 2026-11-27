"""Persistent sessions. Everything stored is redacted first; credentials are never stored."""
from __future__ import annotations

import json
import sqlite3
import time
import uuid
from dataclasses import dataclass
from typing import Any

from ..security.secrets import redact
from .database import connect


@dataclass
class SessionInfo:
    id: str
    workspace: str
    model: str
    title: str
    summary: str
    created_at: float
    updated_at: float
    messages: int = 0


class SessionStore:
    def __init__(self, path, enabled: bool = True):
        self.enabled = enabled
        self.conn: sqlite3.Connection | None = connect(path) if enabled else None

    def create(self, workspace: str, model: str) -> str:
        sid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        if self.conn:
            now = time.time()
            self.conn.execute("INSERT INTO sessions(id, workspace, model, title, created_at, updated_at) "
                              "VALUES (?,?,?,?,?,?)", (sid, workspace, model, "", now, now))
            self.conn.commit()
        return sid

    def add_message(self, sid: str, message: dict[str, Any]) -> None:
        if not self.conn:
            return
        payload = redact(json.dumps(message, ensure_ascii=False))
        now = time.time()
        self.conn.execute("INSERT INTO messages(session_id, role, payload, created_at) VALUES (?,?,?,?)",
                          (sid, message.get("role", ""), payload, now))
        if message.get("role") == "user":
            row = self.conn.execute("SELECT title FROM sessions WHERE id=?", (sid,)).fetchone()
            if row is not None and not row["title"]:
                text = message.get("content") or ""
                self.conn.execute("UPDATE sessions SET title=? WHERE id=?", (redact(str(text))[:80], sid))
        self.conn.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now, sid))
        self.conn.commit()

    def replace_messages(self, sid: str, messages: list[dict[str, Any]]) -> None:
        """Rewrite stored history (used after compaction)."""
        if not self.conn:
            return
        self.conn.execute("DELETE FROM messages WHERE session_id=?", (sid,))
        for m in messages:
            self.conn.execute("INSERT INTO messages(session_id, role, payload, created_at) VALUES (?,?,?,?)",
                              (sid, m.get("role", ""), redact(json.dumps(m, ensure_ascii=False)), time.time()))
        self.conn.commit()

    def set_summary(self, sid: str, summary: str) -> None:
        if self.conn:
            self.conn.execute("UPDATE sessions SET summary=? WHERE id=?", (redact(summary), sid))
            self.conn.commit()

    def load_messages(self, sid: str) -> list[dict[str, Any]]:
        if not self.conn:
            return []
        rows = self.conn.execute("SELECT payload FROM messages WHERE session_id=? ORDER BY id", (sid,)).fetchall()
        return [json.loads(r["payload"]) for r in rows]

    def list(self, limit: int = 20, workspace: str | None = None) -> list[SessionInfo]:
        if not self.conn:
            return []
        sql = ("SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session_id=s.id) AS n FROM sessions s "
               + ("WHERE workspace=? " if workspace else "") + "ORDER BY updated_at DESC LIMIT ?")
        args: tuple = (workspace, limit) if workspace else (limit,)
        return [SessionInfo(r["id"], r["workspace"], r["model"] or "", r["title"] or "", r["summary"] or "",
                            r["created_at"], r["updated_at"], r["n"]) for r in self.conn.execute(sql, args)]

    def get(self, sid: str) -> SessionInfo | None:
        for s in self.list(1000):
            if s.id == sid or s.id.startswith(sid):
                return s
        return None

    def search(self, term: str, limit: int = 20) -> list[tuple[str, str, str]]:
        """Return (session_id, role, snippet) for messages containing ``term``."""
        if not self.conn or not term:
            return []
        like = "%" + term.replace("%", "").replace("_", "") + "%"
        rows = self.conn.execute("SELECT session_id, role, payload FROM messages WHERE payload LIKE ? "
                                 "ORDER BY id DESC LIMIT ?", (like, limit)).fetchall()
        out = []
        for r in rows:
            try:
                content = json.loads(r["payload"]).get("content") or ""
            except ValueError:
                content = r["payload"]
            out.append((r["session_id"], r["role"], str(content)[:120].replace("\n", " ")))
        return out

    def delete(self, sid: str) -> bool:
        if not self.conn:
            return False
        cur = self.conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
        self.conn.commit()
        return cur.rowcount > 0

    def clear_all(self) -> int:
        if not self.conn:
            return 0
        n = self.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        self.conn.execute("DELETE FROM messages")
        self.conn.execute("DELETE FROM sessions")
        self.conn.commit()
        return n

    def close(self) -> None:
        if self.conn:
            self.conn.close()
            self.conn = None
