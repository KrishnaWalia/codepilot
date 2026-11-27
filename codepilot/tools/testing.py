"""Verification tools: tests, build, lint, type-check, and failure inspection."""
from __future__ import annotations

import json
import re
import shutil
from typing import Optional

from ..security.validation import Field, StrictArgs
from ..utils.errors import ToolError
from ..utils.platform import IS_WINDOWS
from .registry import ToolContext, ToolRegistry, ToolResult
from .terminal import execute_command, quote_arg


class VerifyArgs(StrictArgs):
    target: Optional[str] = Field(None, description="Optional file/dir/test selector (workspace-relative).")
    timeout: Optional[int] = Field(None, ge=1, le=1800)


class NoArgs(StrictArgs):
    pass


class FailureArgs(StrictArgs):
    max_chars: int = Field(4000, ge=500, le=12000)


def _py() -> str:
    return "python" if IS_WINDOWS or not shutil.which("python3") else "python3"


def detect_commands(ctx: ToolContext) -> dict[str, str]:
    """Infer verification commands from project files (never from model input)."""
    root = ctx.guard.root
    info = ctx.project()[0]
    cmds: dict[str, str] = {}
    pm = next((p for p in info.package_managers if p in ("pnpm", "yarn", "bun")), "npm")
    pkg_path = root / "package.json"
    if pkg_path.exists():
        try:
            scripts = json.loads(pkg_path.read_text(encoding="utf-8")).get("scripts", {})
        except (OSError, ValueError):
            scripts = {}
        run = f"{pm} run" if pm != "yarn" else "yarn"
        if "test" in scripts:
            cmds["test"] = f"{pm} test" if pm != "yarn" else "yarn test"
        if "build" in scripts:
            cmds["build"] = f"{run} build"
        if "lint" in scripts:
            cmds["lint"] = f"{run} lint"
        if "typecheck" in scripts or "type-check" in scripts:
            cmds["typecheck"] = f"{run} {'typecheck' if 'typecheck' in scripts else 'type-check'}"
        elif (root / "tsconfig.json").exists():
            cmds["typecheck"] = "npx tsc --noEmit"
    is_py = "Python" in info.languages
    if is_py and "test" not in cmds:
        if info.test_dirs or any("pytest" in " ".join(v) for v in info.dependencies.values()) or (root / "pytest.ini").exists():
            cmds["test"] = f"{_py()} -m pytest -q"
        elif info.test_dirs:
            cmds["test"] = f"{_py()} -m unittest discover"
    if is_py:
        pyproj = (root / "pyproject.toml").read_text(encoding="utf-8", errors="ignore") if (root / "pyproject.toml").exists() else ""
        if "lint" not in cmds and ("ruff" in pyproj or (root / "ruff.toml").exists()):
            cmds["lint"] = f"{_py()} -m ruff check ."
        if "typecheck" not in cmds and ("mypy" in pyproj or (root / "mypy.ini").exists()):
            cmds["typecheck"] = f"{_py()} -m mypy ."
        if "build" not in cmds:
            cmds["build"] = f"{_py()} -m compileall -q ."
    if (root / "Cargo.toml").exists():
        cmds.setdefault("test", "cargo test")
        cmds.setdefault("build", "cargo build")
        cmds.setdefault("lint", "cargo clippy")
        cmds.setdefault("typecheck", "cargo check")
    if (root / "go.mod").exists():
        cmds.setdefault("test", "go test ./...")
        cmds.setdefault("build", "go build ./...")
        cmds.setdefault("lint", "go vet ./...")
        cmds.setdefault("typecheck", "go vet ./...")
    if (root / "pom.xml").exists():
        cmds.setdefault("test", "mvn -q test")
        cmds.setdefault("build", "mvn -q package -DskipTests")
    if (root / "build.gradle").exists() or (root / "build.gradle.kts").exists():
        cmds.setdefault("test", "gradle test")
        cmds.setdefault("build", "gradle build")
    return cmds


def _verify(ctx: ToolContext, kind: str, a: VerifyArgs) -> ToolResult:
    cmds = detect_commands(ctx)
    base = cmds.get(kind)
    if not base:
        raise ToolError(f"No {kind} command could be detected for this project. "
                        "Use run_command with an explicit command instead.")
    if a.target:
        rel = ctx.guard.rel(ctx.guard.resolve(a.target))
        base = f"{base} {quote_arg(rel)}" if kind in ("test", "lint", "typecheck") and "npm" not in base.split()[0] else base
    res = execute_command(ctx, base, ".", a.timeout)
    ctx.verifications.append((kind, res.ok))
    if kind == "test":
        ctx.last_test_output = res.output
    return res


_FAIL_LINE = re.compile(r"(FAILED|FAIL\b|ERROR\b|Error:|AssertionError|✕|✖|panic:|error\[E\d+\]|npm ERR!|Traceback)")


def register_tools(reg: ToolRegistry) -> None:
    for tool_name, kind, desc in (
        ("execute_tests", "test", "Run the project's tests (auto-detected command; needs approval)."),
        ("run_unit_tests", "test", "Run the project's unit tests (same detection as execute_tests)."),
        ("build_project", "build", "Build the project using the detected build command."),
        ("run_build", "build", "Run the build verification step."),
        ("run_linter", "lint", "Run the project's linter."),
        ("run_type_checker", "typecheck", "Run the project's type checker."),
    ):
        def make(k: str):
            def handler(ctx: ToolContext, a: VerifyArgs) -> ToolResult:
                return _verify(ctx, k, a)
            return handler
        reg.register(tool_name, desc, VerifyArgs, read_only=False, category="command")(make(kind))

    @reg.register("inspect_test_failures", "Extract failing tests/errors from the most recent test run.", FailureArgs)
    def inspect_test_failures(ctx: ToolContext, a: FailureArgs) -> ToolResult:
        text = ctx.last_test_output
        if not text:
            raise ToolError("No test output captured yet. Run execute_tests first.")
        lines = text.splitlines()
        idx = [i for i, l in enumerate(lines) if _FAIL_LINE.search(l)]
        if not idx:
            return ToolResult(True, "No failure markers found in the last test output.\n" + "\n".join(lines[-15:]))
        keep: set[int] = set()
        for i in idx[:40]:
            keep.update(range(max(0, i - 3), min(len(lines), i + 6)))
        excerpt = "\n".join(lines[i] for i in sorted(keep))
        return ToolResult(True, excerpt[-a.max_chars:])
