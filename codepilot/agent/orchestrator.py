"""Wires settings, security, tools and provider into a ready-to-use AgentRuntime."""
from __future__ import annotations

import hashlib
from pathlib import Path

from ..config import Settings
from ..git.checkpoints import CheckpointManager
from ..git.repository import GitRepo
from ..git.undo import TransactionLog
from ..permissions.approvals import Approver, deny_all
from ..permissions.manager import PermissionManager
from ..permissions.policy import Policy
from ..providers.base import Provider
from ..providers.registry import ModelRegistry, create_provider
from ..security.audit import AuditLog
from ..security.secrets import register_secret
from ..security.workspace import WorkspaceGuard
from ..storage import settings as store_paths
from ..storage.sessions import SessionStore
from ..tools.editor import Editor
from ..tools.processes import ProcessManager
from ..tools.registry import ToolContext, build_registry
from ..tools.terminal import CommandRunner
from .conversation import Conversation
from .runtime import UI, AgentRuntime


def workspace_state_dir(root: Path) -> Path:
    key = hashlib.sha1(str(root).lower().encode()).hexdigest()[:12]
    path = store_paths.data_dir() / "workspaces" / key
    path.mkdir(parents=True, exist_ok=True)
    return path


def open_store(settings: Settings) -> SessionStore:
    return SessionStore(store_paths.data_dir() / "sessions.sqlite3", enabled=settings.persistence)


def build_policy(settings: Settings) -> Policy:
    return Policy(settings.mode, dict(settings.custom_permissions), list(settings.trusted_commands))


def build_runtime(settings: Settings, *, approver: Approver = deny_all, ui: UI | None = None,
                  provider: Provider | None = None, store: SessionStore | None = None,
                  resume_session: str | None = None) -> AgentRuntime:
    register_secret(settings.token)
    guard = WorkspaceGuard(settings.workspace)
    state_dir = workspace_state_dir(guard.root)
    store = store if store is not None else open_store(settings)
    messages = []
    if resume_session:
        info = store.get(resume_session)
        if info is None:
            raise KeyError(f"No such session: {resume_session}")
        session_id, messages = info.id, store.load_messages(info.id)
    else:
        session_id = store.create(str(guard.root), settings.model) if store.enabled else _ephemeral_id()
    audit = AuditLog(state_dir / "audit.log", session_id)
    permissions = PermissionManager(build_policy(settings), approver, audit)
    log = TransactionLog(state_dir / "transactions", guard)
    repo = GitRepo(guard.root)
    editor = Editor(guard, log, audit, settings.max_file_bytes)
    ctx = ToolContext(settings=settings, guard=guard, editor=editor, permissions=permissions, audit=audit,
                      repo=repo, checkpoints=CheckpointManager(state_dir, log, repo))
    ctx.runner = CommandRunner(guard.root, settings, ctx.cancel)
    ctx.processes = ProcessManager(guard.root)
    if provider is None:
        provider = create_provider(settings.provider, token=settings.token, model=settings.model,
                                   base_url=settings.base_url, timeout=settings.request_timeout,
                                   max_tokens=settings.max_tokens, hf_provider=settings.hf_provider)
    models = ModelRegistry(store_paths.data_dir() / "model_capabilities.json")
    audit.record("session_start", workspace=str(guard.root), model=provider.model, mode=settings.mode)
    return AgentRuntime(provider, build_registry(), ctx, settings, ui, Conversation(messages),
                        store if store.enabled else None, session_id, models)


def _ephemeral_id() -> str:
    import time
    import uuid
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6] + "-mem"
