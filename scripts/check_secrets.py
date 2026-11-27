#!/usr/bin/env python3
"""Check repository files for forbidden artifacts or accidentally committed secrets.

Usage:
    python scripts/check_secrets.py            # scan tracked + non-ignored workspace files
    python scripts/check_secrets.py --staged   # scan staged files (for pre-commit hooks)
"""
from __future__ import annotations

import argparse
import fnmatch
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from codepilot.security.secrets import _BEARER, _PATTERNS, _SAFE_ENV, is_sensitive_path  # noqa: E402

FORBIDDEN_EXTRA = (
    "*.sqlite3",
    "*.db",
    ".codepilot/*",
    "*/.codepilot/*",
)
IGNORE_WALK_DIRS = {
    ".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".ruff_cache",
    ".mypy_cache", "dist", "build", "node_modules",
}
FILENAME_ALLOWLIST = {
    "codepilot/security/secrets.py",  # application secret-redaction module
}
CONTENT_ALLOWLIST = {
    "codepilot/security/secrets.py",  # defines detection regexes
}
_HARDCODED_SECRET = re.compile(
    r"""(?i)\b[A-Z0-9_]*(?:api[_-]?key|secret|token|password|passwd)[A-Z0-9_]*\s*[:=]\s*(['"])([^\s'"{}<>]{12,})\1"""
)
_PLACEHOLDER_HINTS = ("your_", "example", "changeme", "placeholder", "replace_me", "dummy")


def is_forbidden_filename(rel: str) -> bool:
    norm = rel.replace("\\", "/")
    if norm in FILENAME_ALLOWLIST:
        return False
    if is_sensitive_path(norm):
        return True
    name = norm.rsplit("/", 1)[-1].lower()
    if norm.startswith(".codepilot/") or "/.codepilot/" in norm:
        return True
    return any(fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(norm, pat) for pat in FORBIDDEN_EXTRA)


def _line_has_secret(line: str, *, is_safe_template: bool) -> bool:
    if any(p.search(line) for p in _PATTERNS) or _BEARER.search(line):
        return True
    if is_safe_template:
        return False
    m = _HARDCODED_SECRET.search(line)
    if m:
        val = m.group(2).lower()
        if not any(h in val for h in _PLACEHOLDER_HINTS):
            return True
    return False


def _git_files(root: Path, staged: bool) -> list[str] | None:
    args = (
        ["git", "-C", str(root), "diff", "--cached", "--name-only", "--diff-filter=ACMR"]
        if staged
        else ["git", "-C", str(root), "ls-files", "--cached", "--others", "--exclude-standard"]
    )
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return [line.strip().replace("\\", "/") for line in proc.stdout.splitlines() if line.strip()]


def _walk_files(root: Path) -> list[str]:
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_WALK_DIRS and not d.endswith(".egg-info")]
        for fn in filenames:
            rel = os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/")
            out.append(rel)
    return out


def scan_paths(root: Path, paths: list[str]) -> list[str]:
    findings: list[str] = []
    for rel in sorted(set(paths)):
        norm = rel.replace("\\", "/")
        full = root / norm
        if not full.is_file():
            continue
        if is_forbidden_filename(norm):
            findings.append(f"{norm}: forbidden sensitive/local file")
            continue
        if norm.startswith("tests/") or norm in CONTENT_ALLOWLIST:
            continue
        try:
            data = full.read_bytes()
        except OSError:
            continue
        if len(data) > 2_000_000 or b"\x00" in data[:8192]:
            continue
        text = data.decode("utf-8", errors="ignore")
        is_safe_template = norm.rsplit("/", 1)[-1].lower() in _SAFE_ENV
        for lineno, line in enumerate(text.splitlines(), 1):
            if _line_has_secret(line, is_safe_template=is_safe_template):
                findings.append(f"{norm}:{lineno}: potential secret/token pattern matched")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scan repository for secrets and sensitive files.")
    parser.add_argument("--staged", action="store_true", help="Only scan staged Git files.")
    parser.add_argument("--root", type=Path, default=ROOT, help="Repository root.")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    paths = _git_files(root, staged=args.staged)
    if paths is None:
        if args.staged:
            print("Could not query staged git files.", file=sys.stderr)
            return 1
        paths = _walk_files(root)

    findings = scan_paths(root, paths)
    if findings:
        print("Secret scan FAILED:", file=sys.stderr)
        for item in findings:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print(f"Secret scan passed ({len(paths)} file(s) checked, 0 issues).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
