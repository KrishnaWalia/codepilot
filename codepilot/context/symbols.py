"""Symbol discovery: Python via ``ast``; other languages via conservative regexes.

tree-sitter is intentionally not a dependency; the regex fallback keeps installs light.
"""
from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass


@dataclass
class Symbol:
    name: str
    kind: str
    line: int
    file: str = ""


_JS = [
    (re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)"), "function"),
    (re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)"), "class"),
    (re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::[^=]+)?=>"), "function"),
    (re.compile(r"^\s*(?:export\s+)?(?:interface|type|enum)\s+([A-Za-z_$][\w$]*)"), "type"),
]
_GO = [(re.compile(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)"), "function"),
       (re.compile(r"^type\s+([A-Za-z_]\w*)\s+(?:struct|interface)"), "type")]
_RUST = [(re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)"), "function"),
         (re.compile(r"^\s*(?:pub\s+)?(?:struct|enum|trait)\s+([A-Za-z_]\w*)"), "type")]
_JAVA = [(re.compile(r"^\s*(?:public|private|protected)?\s*(?:static\s+|abstract\s+|final\s+)*(?:class|interface|enum)\s+([A-Za-z_]\w*)"), "class"),
         (re.compile(r"^\s*(?:public|private|protected)\s+(?:static\s+|final\s+|abstract\s+)*[\w<>\[\],\s]+\s+([a-z_]\w*)\s*\([^;]*$"), "method")]
_C = [(re.compile(r"^[A-Za-z_][\w\s\*]+\s+\**([A-Za-z_]\w*)\s*\([^;]*\)\s*\{?\s*$"), "function"),
      (re.compile(r"^\s*(?:struct|class)\s+([A-Za-z_]\w*)"), "type")]
_PHP = [(re.compile(r"^\s*(?:public|private|protected|static|\s)*function\s+([A-Za-z_]\w*)"), "function"),
        (re.compile(r"^\s*(?:abstract\s+)?class\s+([A-Za-z_]\w*)"), "class")]

_BY_EXT = {
    ".js": _JS, ".jsx": _JS, ".ts": _JS, ".tsx": _JS, ".mjs": _JS, ".cjs": _JS, ".vue": _JS, ".svelte": _JS,
    ".go": _GO, ".rs": _RUST, ".java": _JAVA, ".kt": _JAVA, ".c": _C, ".h": _C, ".cpp": _C, ".cc": _C,
    ".hpp": _C, ".php": _PHP,
}


def _python_symbols(text: str) -> list[Symbol]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return [Symbol(m.group(2), "class" if m.group(1) == "class" else "function", text[:m.start()].count("\n") + 1)
                for m in re.finditer(r"^\s*(def|class)\s+(\w+)", text, re.M)]
    out: list[Symbol] = []

    def visit(node: ast.AST, prefix: str = "") -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append(Symbol(prefix + child.name, "method" if prefix else "function", child.lineno))
            elif isinstance(child, ast.ClassDef):
                out.append(Symbol(prefix + child.name, "class", child.lineno))
                visit(child, child.name + ".")
    visit(tree)
    return out


def extract_symbols(path: str, text: str) -> list[Symbol]:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".py":
        syms = _python_symbols(text)
    else:
        rules = _BY_EXT.get(ext)
        if not rules:
            return []
        syms = []
        for i, line in enumerate(text.splitlines(), 1):
            if len(line) > 300:
                continue
            for rx, kind in rules:
                m = rx.match(line)
                if m:
                    syms.append(Symbol(m.group(1), kind, i))
                    break
    for s in syms:
        s.file = path
    return syms


_PY_IMPORT = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", re.M)
_JS_IMPORT = re.compile(r"""(?:import\s[^'"]*?from\s*|import\s*|require\(\s*|export\s[^'"]*?from\s*)['"](\.{1,2}/[^'"]+)['"]""")


def extract_imports(path: str, text: str) -> list[str]:
    """Return raw import targets (module names or relative specifiers)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".py":
        return [a or b for a, b in _PY_IMPORT.findall(text)]
    if ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte"):
        return _JS_IMPORT.findall(text)
    return []


def resolve_import(importer: str, target: str, known: set[str]) -> str | None:
    """Map an import target to a workspace-relative file in ``known`` if it is local."""
    base = os.path.dirname(importer)
    candidates: list[str] = []
    if target.startswith("."):
        if importer.endswith(".py"):
            dots = len(target) - len(target.lstrip("."))
            mod = target.lstrip(".").replace(".", "/")
            d = base
            for _ in range(dots - 1):
                d = os.path.dirname(d)
            stem = os.path.normpath(os.path.join(d, mod)).replace("\\", "/")
        else:
            stem = os.path.normpath(os.path.join(base, target)).replace("\\", "/")
        candidates = [stem]
    else:
        mod = target.replace(".", "/")
        candidates = [mod, os.path.join(base, mod).replace("\\", "/")]
        parts = mod.split("/")
        candidates += ["/".join(parts[i:]) for i in range(1, len(parts))]
    for stem in candidates:
        stem = stem.lstrip("./") if not stem.startswith("..") else stem
        for suffix in ("", ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", "/__init__.py", "/index.ts",
                       "/index.tsx", "/index.js", "/index.jsx"):
            cand = stem + suffix
            if cand in known:
                return cand
        for k in known:  # src/ layout: package lives below another directory
            if not target.startswith(".") and (k.endswith("/" + stem + ".py") or k.endswith("/" + stem + "/__init__.py")):
                return k
    return None
