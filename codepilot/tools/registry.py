"""Tool registry: the only way the model can cause actions.

Only registered tools can run; arguments are strictly validated; output is truncated and
redacted before it goes back to the model.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from ..config import Settings
from ..git.checkpoints import CheckpointManager
from ..git.repository import GitRepo
from ..permissions.manager import PermissionManager
from ..security.audit import AuditLog
from ..security.secrets import redact
from ..security.validation import BaseModel, decode_arguments, validate_args
from ..security.workspace import WorkspaceGuard
from ..utils.errors import ConflictError, PermissionDenied, ToolError, UserDeclined
from .editor import Editor


@dataclass
class ToolResult:
    ok: bool
    output: str
    kind: str = "ok"   # ok | error | denied | declined | invalid | unknown | conflict
    data: dict[str, Any] | None = None


@dataclass
class ToolContext:
    settings: Settings
    guard: WorkspaceGuard
    editor: Editor
    permissions: PermissionManager
    audit: AuditLog
    repo: GitRepo
    checkpoints: CheckpointManager
    runner: Any = None        # tools.terminal.CommandRunner
    processes: Any = None     # tools.processes.ProcessManager
    cancel: threading.Event = field(default_factory=threading.Event)
    commands_run: list[tuple[str, int | None]] = field(default_factory=list)
    verifications: list[tuple[str, bool]] = field(default_factory=list)
    last_test_output: str = ""
    change_counter: int = 0
    _project: Any = None

    def project(self, refresh: bool = False):
        from ..context.project import project_summary
        if self._project is None or refresh:
            self._project = project_summary(self.guard)
        return self._project


Handler = Callable[[ToolContext, Any], ToolResult]


@dataclass
class Tool:
    name: str
    description: str
    args_model: type[BaseModel]
    handler: Handler
    read_only: bool = True
    category: str = "read"

    def schema(self) -> dict[str, Any]:
        params = self.args_model.model_json_schema()
        params.pop("title", None)
        for prop in params.get("properties", {}).values():
            prop.pop("title", None)
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                  "parameters": params}}


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, name: str, description: str, args_model: type[BaseModel], *, read_only: bool = True,
                 category: str = "read") -> Callable[[Handler], Handler]:
        def deco(fn: Handler) -> Handler:
            if name in self._tools:
                raise ValueError(f"Duplicate tool: {name}")
            self._tools[name] = Tool(name, description, args_model, fn, read_only, category)
            return fn
        return deco

    def names(self) -> list[str]:
        return sorted(self._tools)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def schemas(self, read_only: bool = False) -> list[dict[str, Any]]:
        return [t.schema() for t in self._tools.values() if t.read_only or not read_only]

    def execute(self, name: str, raw_args: str | dict | None, ctx: ToolContext, *, read_only: bool = False,
                max_output: int | None = None) -> ToolResult:
        limit = max_output or ctx.settings.max_output_chars
        tool = self._tools.get(name) if isinstance(name, str) else None
        if tool is None or (read_only and not tool.read_only):
            ctx.audit.record("tool_rejected", tool=str(name)[:80], reason="unknown or not permitted")
            return ToolResult(False, f"Unknown or unavailable tool: {str(name)[:60]!r}. "
                              f"Available tools: {', '.join(self.names())}", "unknown")
        try:
            args = validate_args(tool.args_model, decode_arguments(raw_args))
        except ToolError as exc:
            return ToolResult(False, str(exc), "invalid")
        ctx.audit.record("tool_call", tool=name, args=str(raw_args)[:500])
        try:
            result = tool.handler(ctx, args)
        except PermissionDenied as exc:
            result = ToolResult(False, str(exc), "denied")
        except UserDeclined as exc:
            result = ToolResult(False, str(exc), "declined")
        except ConflictError as exc:
            result = ToolResult(False, str(exc), "conflict")
        except PermissionError as exc:
            result = ToolResult(False, f"Blocked by security policy: {exc}", "denied")
        except ToolError as exc:
            result = ToolResult(False, str(exc), "error")
        except Exception as exc:  # noqa: BLE001 - never crash the agent on tool bugs
            result = ToolResult(False, f"Tool crashed ({type(exc).__name__}): {redact(str(exc))[:300]}", "error")
        out = redact(result.output)
        if len(out) > limit:
            out = out[: limit // 2] + f"\n... [output truncated: {len(out) - limit} chars omitted] ...\n" + out[-limit // 2:]
        result.output = out
        ctx.audit.record("tool_result", tool=name, ok=result.ok, kind=result.kind, chars=len(out))
        return result


def build_registry() -> ToolRegistry:
    """Create the registry with every built-in tool."""
    reg = ToolRegistry()
    from . import files, git, project, search, terminal, testing  # noqa: F401  (register on import)
    for module in (files, search, terminal, git, project, testing):
        module.register_tools(reg)
    return reg
