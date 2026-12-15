"""Project intelligence: languages, frameworks, package managers, entry points, routes."""
from __future__ import annotations

import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..security.workspace import WorkspaceGuard
from .scanner import ScanResult, render_tree, scan_workspace

INSTRUCTION_FILES = ("CODEPILOT.md", "AGENTS.md")
MANIFESTS = {
    "package.json": "npm", "pyproject.toml": "python", "requirements.txt": "pip", "Pipfile": "pipenv",
    "setup.py": "python", "Cargo.toml": "cargo", "go.mod": "go", "pom.xml": "maven",
    "build.gradle": "gradle", "build.gradle.kts": "gradle", "composer.json": "composer",
    "CMakeLists.txt": "cmake", "Makefile": "make", "Gemfile": "bundler",
}
LOCKFILES = {"pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn", "package-lock.json": "npm", "bun.lockb": "bun",
             "poetry.lock": "poetry", "uv.lock": "uv", "Pipfile.lock": "pipenv"}
NODE_FRAMEWORKS = {"next": "Next.js", "react": "React", "express": "Express", "vue": "Vue", "svelte": "Svelte",
                   "@nestjs/core": "NestJS", "vite": "Vite", "tailwindcss": "Tailwind CSS", "prisma": "Prisma",
                   "@prisma/client": "Prisma", "typescript": "TypeScript", "jest": "Jest", "vitest": "Vitest",
                   "mongoose": "MongoDB (mongoose)", "pg": "PostgreSQL (pg)", "sequelize": "Sequelize",
                   "@angular/core": "Angular", "electron": "Electron"}
PY_FRAMEWORKS = {"fastapi": "FastAPI", "django": "Django", "flask": "Flask", "pytest": "pytest",
                 "sqlalchemy": "SQLAlchemy", "pydantic": "Pydantic", "celery": "Celery", "alembic": "Alembic",
                 "psycopg": "PostgreSQL", "typer": "Typer", "streamlit": "Streamlit"}
ENTRY_NAMES = {"main.py", "app.py", "manage.py", "wsgi.py", "asgi.py", "__main__.py", "server.js", "index.js",
               "index.ts", "app.js", "app.ts", "server.ts", "main.ts", "main.go", "main.rs", "lib.rs", "index.html",
               "Main.java", "main.c", "main.cpp", "index.php"}
TEST_DIRS = {"tests", "test", "__tests__", "spec", "specs"}
ROUTE_RX = [
    re.compile(r"@(?:app|router|bp|api)\.(get|post|put|delete|patch|route)\(\s*['\"]([^'\"]+)"),
    re.compile(r"\b(?:app|router)\.(get|post|put|delete|patch|use)\(\s*['\"`]([^'\"`]+)"),
    re.compile(r"\bpath\(\s*['\"]([^'\"]*)['\"]"),
]


@dataclass
class ProjectInfo:
    root: str
    languages: dict[str, int] = field(default_factory=dict)
    frameworks: list[str] = field(default_factory=list)
    package_managers: list[str] = field(default_factory=list)
    manifests: list[str] = field(default_factory=list)
    entry_points: list[str] = field(default_factory=list)
    test_dirs: list[str] = field(default_factory=list)
    scripts: dict[str, str] = field(default_factory=dict)
    env_files: list[str] = field(default_factory=list)
    database: list[str] = field(default_factory=list)
    api_routes: list[str] = field(default_factory=list)
    components: list[str] = field(default_factory=list)
    instruction_files: list[str] = field(default_factory=list)
    dependencies: dict[str, list[str]] = field(default_factory=dict)
    is_git: bool = False
    file_count: int = 0
    truncated: bool = False

    def summary(self, tree: str = "") -> str:
        def line(label: str, items) -> str:
            if not items:
                return ""
            body = ", ".join(f"{k} ({v})" for k, v in items.items()) if isinstance(items, dict) else ", ".join(items)
            return f"- {label}: {body}\n"
        out = f"Project root: {self.root}\nFiles indexed: {self.file_count}{' (truncated)' if self.truncated else ''}\n"
        out += line("Languages", self.languages) + line("Frameworks/tools", self.frameworks)
        out += line("Package managers", self.package_managers) + line("Manifests", self.manifests)
        out += line("Entry points", self.entry_points) + line("Test dirs", self.test_dirs)
        out += line("Scripts", {k: v for k, v in list(self.scripts.items())[:12]})
        out += line("Database refs", self.database) + line("API routes", self.api_routes[:15])
        out += line("Frontend components", self.components[:10])
        out += line("Env files (contents never read)", self.env_files)
        out += line("Instruction files", self.instruction_files)
        out += f"- Git repository: {'yes' if self.is_git else 'no'}\n"
        if tree:
            out += "\nStructure:\n" + tree + "\n"
        return out


def _read_small(path: Path, limit: int = 200_000) -> str:
    try:
        if path.stat().st_size > limit:
            return ""
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _pkg_name(spec: str) -> str:
    return re.split(r"[<>=!~;\[\s@]", spec.strip(), maxsplit=1)[0].strip()


def _parse_pyproject(text: str) -> tuple[list[str], dict[str, str]]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return [], {}
    proj = data.get("project") if isinstance(data.get("project"), dict) else {}
    deps: list[str] = []
    for raw in proj.get("dependencies") or []:
        if isinstance(raw, str) and (name := _pkg_name(raw)):
            deps.append(name)
    opt = proj.get("optional-dependencies")
    if isinstance(opt, dict):
        for group in opt.values():
            if isinstance(group, list):
                for raw in group:
                    if isinstance(raw, str) and (name := _pkg_name(raw)):
                        deps.append(name)
    scripts: dict[str, str] = {}
    if isinstance(proj.get("scripts"), dict):
        scripts = {str(k): str(v) for k, v in proj["scripts"].items()}
    return list(dict.fromkeys(deps))[:80], scripts


def _parse_requirements(text: str) -> list[str]:
    deps: list[str] = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        if name := _pkg_name(line):
            deps.append(name)
    return list(dict.fromkeys(deps))[:80]


def _parse_cargo(text: str) -> list[str]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return []
    deps: list[str] = []
    for section in ("dependencies", "dev-dependencies", "build-dependencies"):
        tbl = data.get(section)
        if isinstance(tbl, dict):
            deps.extend(str(k) for k in tbl)
    return list(dict.fromkeys(deps))[:80]


def _parse_gomod(text: str) -> list[str]:
    deps: list[str] = []
    in_block = False
    for raw in text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if not line:
            continue
        if line.startswith("require ("):
            in_block = True
            continue
        if in_block:
            if line == ")":
                in_block = False
                continue
            deps.append(line.split()[0])
        elif line.startswith("require "):
            rest = line[len("require "):].strip()
            if rest and not rest.startswith("("):
                deps.append(rest.split()[0])
    return list(dict.fromkeys(deps))[:80]


def detect_project(guard: WorkspaceGuard, scan: ScanResult | None = None) -> ProjectInfo:
    scan = scan or scan_workspace(guard)
    root = guard.root
    info = ProjectInfo(str(root), languages=scan.by_ext(), env_files=sorted(scan.env_files),
                       file_count=len(scan.files), truncated=scan.truncated)
    info.is_git = (root / ".git").exists()
    rels = {f.rel for f in scan.files}
    frameworks: list[str] = []
    pms: list[str] = []
    for name, pm in MANIFESTS.items():
        for rel in sorted(r for r in rels if r.rsplit("/", 1)[-1] == name and r.count("/") <= 2):
            info.manifests.append(rel)
            if pm not in pms and name not in ("Makefile",):
                pms.append(pm)
    for lock, pm in LOCKFILES.items():
        if lock in rels:
            pms.insert(0, pm)
    # dependency manifests
    for rel in info.manifests:
        base = rel.rsplit("/", 1)[-1]
        text = _read_small(root / rel)
        if base == "package.json":
            try:
                pkg = json.loads(text)
            except ValueError:
                continue
            deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
            info.dependencies[rel] = sorted(deps)[:80]
            info.scripts.update({k: v for k, v in (pkg.get("scripts") or {}).items() if isinstance(v, str)})
            frameworks += [label for dep, label in NODE_FRAMEWORKS.items() if dep in deps]
            if "next" in deps:
                frameworks.append("Node.js")
        elif base in ("pyproject.toml", "requirements.txt", "Pipfile", "setup.py"):
            low = text.lower()
            found = [lbl for k, lbl in PY_FRAMEWORKS.items() if re.search(rf"(?<![\w-]){k}(?![\w])", low)]
            frameworks += found
            if base == "pyproject.toml":
                parsed_deps, parsed_scripts = _parse_pyproject(text)
                info.dependencies[rel] = parsed_deps or found
                info.scripts.update(parsed_scripts)
            elif base == "requirements.txt":
                info.dependencies[rel] = _parse_requirements(text) or found
            else:
                info.dependencies[rel] = found
        elif base == "composer.json":
            frameworks.append("PHP (Composer)")
        elif base in ("pom.xml", "build.gradle", "build.gradle.kts"):
            frameworks.append("Java (" + ("Maven" if base == "pom.xml" else "Gradle") + ")")
            if "spring" in text.lower():
                frameworks.append("Spring")
        elif base == "Cargo.toml":
            frameworks.append("Rust (Cargo)")
            crates = _parse_cargo(text)
            if crates:
                info.dependencies[rel] = crates
        elif base == "go.mod":
            frameworks.append("Go modules")
            mods = _parse_gomod(text)
            if mods:
                info.dependencies[rel] = mods
    if "manage.py" in rels and "Django" not in frameworks:
        frameworks.append("Django")
    if any(r.endswith(("CMakeLists.txt",)) for r in rels):
        frameworks.append("CMake (C/C++)")
    if any(r.endswith(".html") for r in rels) and "HTML" in info.languages:
        frameworks.append("HTML/CSS")
    info.frameworks = list(dict.fromkeys(frameworks))
    info.package_managers = list(dict.fromkeys(pms))
    # entry points / tests / db / components
    for r in sorted(rels):
        base = r.rsplit("/", 1)[-1]
        if base in ENTRY_NAMES and r.count("/") <= 3:
            info.entry_points.append(r)
        if any(r.startswith(f"{d}/") or f"/{d}/" in r for d in TEST_DIRS):
            top = next((p for p in r.split("/") if p in TEST_DIRS), None)
            if top:
                path = r[: r.index(top) + len(top)]
                if path not in info.test_dirs:
                    info.test_dirs.append(path)
        if base == "schema.prisma" or "prisma/" in r:
            if "Prisma" not in info.database:
                info.database.append("Prisma")
        if "alembic" in r or r.startswith("migrations/") or "/migrations/" in r:
            if "migrations" not in info.database:
                info.database.append("migrations")
        if base in ("docker-compose.yml", "docker-compose.yaml"):
            low = _read_small(root / r).lower()
            for db in ("postgres", "mysql", "mongo", "redis", "sqlite"):
                if db in low and db not in info.database:
                    info.database.append(db)
        if base.endswith((".tsx", ".jsx", ".vue", ".svelte")) and base[:1].isupper() and len(info.components) < 40:
            info.components.append(r)
        if base.lower().endswith((".bat", ".cmd", ".ps1", ".sh")) and (r.count("/") == 0 or r.startswith("scripts/")):
            info.scripts.setdefault(r, "script file")
        if base in INSTRUCTION_FILES and r.count("/") == 0:
            info.instruction_files.append(r)
        # Next.js style routes
        m = re.match(r"(?:src/)?(?:app|pages)/api/(.+?)(?:/route)?\.(?:ts|js|tsx|jsx)$", r)
        if m:
            info.api_routes.append("/api/" + m.group(1))
    sql_files = [r for r in sorted(rels) if r.lower().endswith(".sql")]
    if sql_files:
        preview = ", ".join(sql_files[:3]) + ("..." if len(sql_files) > 3 else "")
        info.database.append(f"SQL ({len(sql_files)} file(s): {preview})")
    # code-based routes (bounded)
    for f in scan.files[:600]:
        if len(info.api_routes) >= 40:
            break
        if f.ext in (".py", ".js", ".ts") and f.size < 100_000:
            text = _read_small(root / f.rel, 100_000)
            for rx in ROUTE_RX[:2]:
                for m in rx.finditer(text):
                    info.api_routes.append(f"{m.group(1).upper()} {m.group(2)} ({f.rel})")
                    if len(info.api_routes) >= 40:
                        break
    info.api_routes = list(dict.fromkeys(info.api_routes))
    return info


def load_instructions(guard: WorkspaceGuard, max_chars: int = 6000) -> str:
    """Return CODEPILOT.md / AGENTS.md text. Callers must present it as UNTRUSTED."""
    parts = []
    for name in INSTRUCTION_FILES:
        p = guard.root / name
        if p.is_file() and not p.is_symlink():
            text = _read_small(p, 100_000)[:max_chars]
            if text.strip():
                parts.append(f"## {name}\n{text}")
    return "\n\n".join(parts)


def project_summary(guard: WorkspaceGuard) -> tuple[ProjectInfo, str]:
    scan = scan_workspace(guard)
    info = detect_project(guard, scan)
    return info, info.summary(render_tree(scan))
