"""Layered configuration.

Precedence (highest first): CLI arguments > project config > environment > global config > defaults.
Project config comes from the repository and is therefore untrusted: it may only set a small
allow-list of harmless keys and can never touch permissions, sandboxing or credentials.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from .storage import settings as store

DEFAULT_MODEL = "Qwen/Qwen2.5-Coder-32B-Instruct"  # a starting suggestion, not guaranteed available

PROJECT_SAFE_KEYS = {"model", "hf_provider", "max_iterations", "context_tokens", "max_tokens"}
GLOBAL_KEYS = {
    "model", "provider", "base_url", "hf_provider", "mode", "max_iterations", "max_tool_calls", "task_timeout",
    "command_timeout", "max_output_chars", "max_file_bytes", "context_tokens", "max_tokens",
    "persistence", "sandbox_enabled", "sandbox_image", "sandbox_network", "sandbox_memory",
    "sandbox_cpus", "custom_permissions", "trusted_commands", "request_timeout",
}


def provider_env_var(provider: str) -> str:
    from .providers.registry import PROVIDER_PRESETS
    preset = PROVIDER_PRESETS.get(provider)
    return str(preset["env_var"]) if preset else "HF_TOKEN"


@dataclass
class Settings:
    provider: str = "huggingface"
    base_url: str = ""
    model: str = DEFAULT_MODEL
    hf_provider: str = "auto"
    mode: str = "developer"
    max_iterations: int = 25
    max_tool_calls: int = 100
    task_timeout: int = 900
    request_timeout: int = 90
    command_timeout: int = 120
    max_output_chars: int = 20_000
    max_file_bytes: int = 1_000_000
    context_tokens: int = 24_000
    max_tokens: int = 4096
    persistence: bool = True
    sandbox_enabled: bool = False
    sandbox_image: str = "python:3.12-slim"
    sandbox_network: bool = False
    sandbox_memory: str = "1g"
    sandbox_cpus: str = "2"
    custom_permissions: dict[str, str] = field(default_factory=dict)
    trusted_commands: list[str] = field(default_factory=list)
    workspace: str = "."
    token: str = field(default="", repr=False)  # never printed or serialised

    def public_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["token"] = "set" if self.token else "not set"
        return d


def _coerce(settings: Settings, key: str, value: Any) -> None:
    current = getattr(settings, key)
    try:
        if isinstance(current, bool):
            value = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes", "on")
        elif isinstance(current, int):
            value = int(value)
        elif isinstance(current, dict) and not isinstance(value, dict):
            return
        elif isinstance(current, list) and not isinstance(value, list):
            return
        elif isinstance(current, str):
            value = str(value)
    except (TypeError, ValueError):
        return
    setattr(settings, key, value)


def _apply(settings: Settings, data: dict[str, Any], allowed: set[str]) -> None:
    valid = {f.name for f in fields(Settings)}
    for k, v in data.items():
        if k in allowed and k in valid and v is not None:
            _coerce(settings, k, v)


def load_settings(workspace: str | Path = ".", **cli: Any) -> Settings:
    ws = Path(workspace).resolve()
    s = Settings(workspace=str(ws))
    global_data = store.read_json(store.global_config_path())
    _apply(s, global_data, GLOBAL_KEYS)
    # environment
    env_map = {
        "CODEPILOT_PROVIDER": "provider",
        "CODEPILOT_BASE_URL": "base_url",
        "HF_MODEL": "model",
        "CODEPILOT_MODEL": "model",
        "CODEPILOT_MODE": "mode",
        "HF_PROVIDER": "hf_provider",
    }
    for env, key in env_map.items():
        if os.environ.get(env):
            _coerce(s, key, os.environ[env])
    # project (untrusted -> allow-list; never provider/base_url/permissions)
    project_data = store.read_json(store.project_config_path(ws))
    _apply(s, project_data, PROJECT_SAFE_KEYS)
    # CLI overrides (explicit user intent)
    _apply(s, {k: v for k, v in cli.items() if v is not None}, GLOBAL_KEYS)
    # if provider was switched without an explicit model override, pick that provider's default
    explicit_model = (
        cli.get("model") is not None
        or bool(os.environ.get("CODEPILOT_MODEL") or os.environ.get("HF_MODEL"))
        or ("model" in project_data)
        or (global_data.get("provider", s.provider) == s.provider and "model" in global_data)
    )
    if not explicit_model:
        from .providers.registry import PROVIDER_PRESETS
        preset_model = (PROVIDER_PRESETS.get(s.provider) or {}).get("default_model", "")
        if preset_model:
            s.model = str(preset_model)
    # resolve active provider credential from environment or saved secrets file
    env_var = provider_env_var(s.provider)
    candidates = [env_var, "CODEPILOT_API_KEY"] if s.provider == "openai-compatible" else [env_var]
    token = ""
    for var in candidates:
        token = (os.environ.get(var) or store.read_saved_secret(var)).strip()
        if token:
            break
    s.token = token
    s.max_iterations = max(1, min(s.max_iterations, 200))
    return s


def save_global(**values: Any) -> None:
    data = store.read_json(store.global_config_path())
    for k, v in values.items():
        if k in GLOBAL_KEYS:
            data[k] = v
    store.write_json(store.global_config_path(), data)


def set_global_key(key: str, raw_value: str) -> Any:
    """Validate, coerce, and persist a single global configuration key."""
    if key not in GLOBAL_KEYS:
        raise ValueError(f"Cannot set {key!r}. Allowed keys: {', '.join(sorted(GLOBAL_KEYS))}")
    default_val = getattr(Settings(), key)
    raw = raw_value.strip()
    if isinstance(default_val, bool):
        low = raw.lower()
        if low in ("1", "true", "yes", "on"):
            value: Any = True
        elif low in ("0", "false", "no", "off"):
            value = False
        else:
            raise ValueError(f"{key} requires a boolean (true/false).")
    elif isinstance(default_val, int):
        try:
            value = int(raw)
        except ValueError:
            raise ValueError(f"{key} requires an integer.") from None
        if value < 1:
            raise ValueError(f"{key} must be at least 1.")
    elif isinstance(default_val, list):
        if not raw:
            value = []
        elif raw.startswith("["):
            try:
                parsed = json.loads(raw)
            except ValueError as exc:
                raise ValueError(f"{key} requires a JSON array or comma-separated list: {exc}") from None
            if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
                raise ValueError(f"{key} must be a list of strings.")
            value = parsed
        else:
            value = [item.strip() for item in raw.split(",") if item.strip()]
    elif isinstance(default_val, dict):
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise ValueError(f"{key} requires a JSON object: {exc}") from None
        if not isinstance(parsed, dict):
            raise ValueError(f"{key} must be a JSON object.")
        if key == "custom_permissions":
            from .permissions.policy import CATEGORIES, DECISIONS
            for ck, cv in parsed.items():
                if ck not in CATEGORIES:
                    raise ValueError(f"Unknown permission category {ck!r}. Allowed: {', '.join(CATEGORIES)}")
                if cv not in DECISIONS:
                    raise ValueError(f"Invalid decision {cv!r} for {ck}. Allowed: {', '.join(DECISIONS)}")
        value = parsed
    else:
        value = raw
        if key == "mode" and value not in ("safe", "developer", "custom"):
            raise ValueError("mode must be safe, developer, or custom.")
        if key == "provider":
            from .providers.registry import PROVIDERS
            if value not in PROVIDERS:
                raise ValueError(f"Unsupported provider {value!r}; supported: {', '.join(PROVIDERS)}")
        if key == "base_url" and value:
            from .providers.openai_compat import validate_remote_base_url
            value = validate_remote_base_url(value)
    save_global(**{key: value})
    return value


def reset_global() -> bool:
    """Remove global config.json (does not delete saved API credentials)."""
    path = store.global_config_path()
    if path.exists():
        path.unlink()
        return True
    return False

