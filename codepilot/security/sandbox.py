"""Optional Docker execution backend.

IMPORTANT: this is an *opt-in OS-level isolation layer*, distinct from the application-level
permission checks. When enabled, shell commands run inside a throwaway container with only the
workspace mounted, no network by default, and CPU/memory/process limits. Docker is never
required for ordinary use and CodePilot makes no claim of perfect isolation.
"""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SandboxConfig:
    image: str = "python:3.12-slim"
    network: bool = False
    memory: str = "1g"
    cpus: str = "2"
    pids_limit: int = 256


def docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        return subprocess.run(["docker", "info"], capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def build_docker_argv(command: str, workspace: Path, cfg: SandboxConfig, cwd_rel: str = ".") -> list[str]:
    workdir = "/workspace" + ("" if cwd_rel in (".", "") else "/" + cwd_rel.strip("/"))
    argv = ["docker", "run", "--rm", "--init",
            "--memory", cfg.memory, "--cpus", cfg.cpus, "--pids-limit", str(cfg.pids_limit),
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "-v", f"{workspace}:/workspace", "-w", workdir]
    if not cfg.network:
        argv += ["--network", "none"]
    argv += [cfg.image, "sh", "-c", command]
    return argv
