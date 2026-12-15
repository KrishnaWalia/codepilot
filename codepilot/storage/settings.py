"""File persistence for global/project settings, token storage and application directories."""
from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

from dotenv import dotenv_values
from platformdirs import user_config_dir, user_data_dir

APP_NAME = "codepilot"


def config_dir() -> Path:
    base = os.environ.get("CODEPILOT_HOME")
    path = Path(base) / "config" if base else Path(user_config_dir(APP_NAME, appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_dir() -> Path:
    base = os.environ.get("CODEPILOT_HOME")
    path = Path(base) / "data" if base else Path(user_data_dir(APP_NAME, appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


def global_config_path() -> Path:
    return config_dir() / "config.json"


def secrets_env_path() -> Path:
    return config_dir() / ".env"


def project_config_path(workspace: Path) -> Path:
    return workspace / ".codepilot" / "config.json"


def _atomic_write(path: Path, text: str, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if private:
            try:
                os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)  # best effort; limited effect on Windows
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: Path, data: dict[str, Any]) -> None:
    _atomic_write(path, json.dumps(data, indent=2, sort_keys=True))


def read_saved_secret(env_var: str = "HF_TOKEN") -> str:
    return (dotenv_values(secrets_env_path()).get(env_var) or "").strip()


def save_secret(env_var: str, value: str) -> Path:
    path = secrets_env_path()
    entries = {k: v for k, v in dotenv_values(path).items() if v is not None} if path.exists() else {}
    entries[env_var] = value
    lines = []
    for k in sorted(entries):
        escaped = entries[k].replace("\\", "\\\\").replace('"', '\\"')
        lines.append(f'{k}="{escaped}"')
    _atomic_write(path, "\n".join(lines) + "\n", private=True)
    return path


def read_saved_token() -> str:
    return read_saved_secret("HF_TOKEN")


def save_token(token: str) -> Path:
    return save_secret("HF_TOKEN", token)


def delete_token() -> bool:
    path = secrets_env_path()
    if path.exists():
        path.unlink()
        return True
    return False
