#!/usr/bin/env python3
"""Install a Git pre-commit hook that runs CodePilot's secret scanner on staged files.

Usage:
    python scripts/install_hooks.py
    python scripts/install_hooks.py --repo /path/to/repo --force
"""
from __future__ import annotations

import argparse
import os
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARKER = "# installed by codepilot install_hooks"
HOOK_BODY = f"""#!/usr/bin/env sh
{MARKER}
set -eu
if [ -x ".venv/Scripts/python.exe" ]; then
    PY=".venv/Scripts/python.exe"
elif [ -x ".venv/bin/python" ]; then
    PY=".venv/bin/python"
else
    PY="python"
fi
exec "$PY" scripts/check_secrets.py --staged
"""


def install_pre_commit(repo: Path, *, force: bool = False) -> Path:
    git_dir = repo / ".git"
    if not git_dir.is_dir():
        raise FileNotFoundError(f"No .git directory found in {repo}")
    hooks_dir = git_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    hook_path = hooks_dir / "pre-commit"
    if hook_path.exists():
        existing = hook_path.read_text(encoding="utf-8", errors="ignore")
        if MARKER not in existing and not force:
            raise FileExistsError(
                f"{hook_path} already exists and was not installed by CodePilot. Pass --force to overwrite."
            )
    hook_path.write_text(HOOK_BODY, encoding="utf-8", newline="\n")
    try:
        mode = hook_path.stat().st_mode
        os.chmod(hook_path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass
    return hook_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install Git pre-commit secret-scanning hook.")
    parser.add_argument("--repo", type=Path, default=ROOT, help="Repository root containing .git/")
    parser.add_argument("--force", action="store_true", help="Overwrite an existing non-CodePilot hook.")
    args = parser.parse_args(argv)
    try:
        hook_path = install_pre_commit(args.repo.resolve(), force=args.force)
    except (FileNotFoundError, FileExistsError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(f"Installed pre-commit hook at {hook_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
