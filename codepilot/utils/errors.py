"""Exception hierarchy shared across CodePilot."""
from __future__ import annotations


class CodePilotError(Exception):
    """Base class for expected, user-presentable errors."""


class ToolError(CodePilotError):
    """A tool failed in an expected way (bad arguments, missing file, ...)."""


class PermissionDenied(ToolError):
    """The permission policy forbids this action (fail closed)."""


class UserDeclined(ToolError):
    """The user was asked for approval and declined."""


class ConflictError(ToolError):
    """A file changed on disk since the agent last read it."""


class ProviderError(CodePilotError):
    """Remote AI provider failure. ``kind`` is one of: auth, quota, rate_limit,
    not_found, bad_request, server, timeout, network, unknown."""

    def __init__(self, message: str, kind: str = "unknown", retry_after: float | None = None):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after


class ToolCallingUnsupported(ProviderError):
    """The selected model/provider rejected native tool calling."""

    def __init__(self, message: str = "Model does not support native tool calling."):
        super().__init__(message, kind="bad_request")
