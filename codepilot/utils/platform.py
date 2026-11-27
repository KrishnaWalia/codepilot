"""Platform helpers: shell selection, process-tree termination, child environment."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys

IS_WINDOWS = sys.platform.startswith("win")

_SECRET_ENV_HINTS = ("TOKEN", "SECRET", "PASSWORD", "API_KEY", "APIKEY", "CREDENTIAL", "PRIVATE_KEY")


def shell_argv(command: str) -> list[str]:
    """Return the argv used to run ``command`` in the platform's shell."""
    if IS_WINDOWS:
        exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        wrapped = (
            "$global:LASTEXITCODE = 0\n"
            f"{command}\n"
            "if (-not $?) { if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE } exit 1 }"
        )
        return [exe, "-NoProfile", "-NonInteractive", "-Command", wrapped]
    return [shutil.which("bash") or "/bin/sh", "-c", command]


def shell_name() -> str:
    return "PowerShell" if IS_WINDOWS else "bash/sh"


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    """Environment for child processes with obvious credentials removed."""
    env = {
        k: v for k, v in os.environ.items()
        if not any(h in k.upper() for h in _SECRET_ENV_HINTS)
    }
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["CI"] = env.get("CI", "1")  # discourage interactive prompts
    if extra:
        env.update(extra)
    return env


def popen_kwargs() -> dict:
    if IS_WINDOWS:
        return {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return {"start_new_session": True}


def kill_tree(proc: subprocess.Popen) -> None:
    """Terminate a process and its children."""
    if proc.poll() is not None:
        return
    try:
        if IS_WINDOWS:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           capture_output=True, timeout=15)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
