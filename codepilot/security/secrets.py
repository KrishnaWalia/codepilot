"""Secret detection, redaction and sensitive-path rules."""
from __future__ import annotations

import fnmatch
import re
from pathlib import PurePosixPath

REDACTED = "[REDACTED]"

_PATTERNS = [
    re.compile(r"hf_[A-Za-z0-9]{20,}"),
    re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-or-v1-[A-Za-z0-9]{20,}"),
    re.compile(r"sk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"AIza[0-9A-Za-z\-_]{30,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"),
]
_BEARER = re.compile(r"(?i)(authorization:\s*bearer\s+)[A-Za-z0-9._\-]+")
_ASSIGN = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:api[_-]?key|secret|token|password|passwd)[A-Z0-9_]*)(\s*[:=]\s*)(['\"]?)([^\s'\"]{8,})"
)

_known: set[str] = set()


def register_secret(value: str | None) -> None:
    """Remember an exact secret value so it is always scrubbed from output."""
    if value and len(value) >= 8:
        _known.add(value)


def redact(text: str) -> str:
    if not text:
        return text
    for s in _known:
        if s in text:
            text = text.replace(s, REDACTED)
    for p in _PATTERNS:
        text = p.sub(REDACTED, text)
    text = _BEARER.sub(lambda m: m.group(1) + REDACTED, text)
    text = _ASSIGN.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTED}", text)
    return text


def contains_secret(text: str) -> bool:
    return redact(text) != text


_SAFE_ENV = {".env.example", ".env.sample", ".env.template", ".env.dist"}
_SENSITIVE_NAMES = [
    ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", ".npmrc", ".pypirc", ".netrc",
    ".git-credentials", "credentials", "credentials.json", "secrets.*", "*.secret", "*.secrets",
    "service-account*.json", "terraform.tfvars", "*.tfstate",
]
_SENSITIVE_DIRS = {".ssh", ".aws", ".gnupg", ".azure", ".kube"}


def is_sensitive_path(path: str) -> bool:
    """True for files that must never be read, listed in context or sent to a provider."""
    parts = PurePosixPath(path.replace("\\", "/")).parts
    if not parts:
        return False
    if any(p.lower() in _SENSITIVE_DIRS for p in parts[:-1]):
        return True
    name = parts[-1].lower()
    if name in _SAFE_ENV:
        return False
    return any(fnmatch.fnmatch(name, pat) for pat in _SENSITIVE_NAMES)
