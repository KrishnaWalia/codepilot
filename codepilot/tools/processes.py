"""Long-running background processes (dev servers) with bounded output buffers."""
from __future__ import annotations

import collections
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..security.secrets import redact
from ..utils.platform import child_env, kill_tree, popen_kwargs, shell_argv


@dataclass
class ManagedProcess:
    id: str
    command: str
    proc: subprocess.Popen
    started: float
    lines: collections.deque = field(default_factory=lambda: collections.deque(maxlen=2000))

    @property
    def running(self) -> bool:
        return self.proc.poll() is None


class ProcessManager:
    def __init__(self, cwd: Path, max_processes: int = 4):
        self.cwd = cwd
        self.max_processes = max_processes
        self.procs: dict[str, ManagedProcess] = {}

    def _pump(self, mp: ManagedProcess) -> None:
        assert mp.proc.stdout is not None
        for raw in iter(mp.proc.stdout.readline, b""):
            mp.lines.append(raw.decode("utf-8", errors="replace").rstrip("\r\n")[:2000])

    def find_running(self, command: str) -> ManagedProcess | None:
        return next((p for p in self.procs.values() if p.command == command and p.running), None)

    def start(self, command: str, argv: list[str] | None = None) -> ManagedProcess:
        if sum(p.running for p in self.procs.values()) >= self.max_processes:
            raise RuntimeError(f"Too many background processes (max {self.max_processes}). Stop one first.")
        proc = subprocess.Popen(argv or shell_argv(command), cwd=str(self.cwd), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=child_env(),
                                **popen_kwargs())
        mp = ManagedProcess(f"proc-{uuid.uuid4().hex[:6]}", command, proc, time.time())
        threading.Thread(target=self._pump, args=(mp,), daemon=True).start()
        self.procs[mp.id] = mp
        return mp

    def output(self, pid: str, tail: int = 80) -> str:
        mp = self.procs.get(pid)
        if mp is None:
            raise KeyError(pid)
        text = "\n".join(list(mp.lines)[-tail:])
        status = "running" if mp.running else f"exited with code {mp.proc.returncode}"
        return redact(f"[{mp.id}] {mp.command!r} is {status}\n{text}")

    def stop(self, pid: str) -> bool:
        mp = self.procs.get(pid)
        if mp is None:
            return False
        kill_tree(mp.proc)
        return True

    def stop_all(self) -> None:
        for mp in self.procs.values():
            kill_tree(mp.proc)

    def list(self) -> list[ManagedProcess]:
        return list(self.procs.values())
