"""Project-intelligence tools."""
from __future__ import annotations

import os
import re
from collections import defaultdict

from ..context.project import detect_project
from ..context.scanner import scan_workspace
from ..context.symbols import extract_imports, resolve_import
from ..security.secrets import redact
from ..security.validation import Field, StrictArgs
from .registry import ToolContext, ToolRegistry, ToolResult

CONFIG_NAMES = {
    "package.json", "tsconfig.json", "pyproject.toml", "setup.cfg", "tox.ini", "pytest.ini", "ruff.toml",
    ".eslintrc", ".eslintrc.json", "eslint.config.js", "vite.config.ts", "vite.config.js", "next.config.js",
    "next.config.mjs", "next.config.ts", "tailwind.config.js", "tailwind.config.ts", "Dockerfile",
    "docker-compose.yml", "docker-compose.yaml", "Makefile", "Cargo.toml", "go.mod", "pom.xml",
    "build.gradle", "composer.json", "schema.prisma", ".gitignore", "jest.config.js", "vitest.config.ts",
    "webpack.config.js", ".prettierrc", "CMakeLists.txt", ".env.example",
}


class NoArgs(StrictArgs):
    pass


class ConfigArgs(StrictArgs):
    max_files: int = Field(8, ge=1, le=20)


def register_tools(reg: ToolRegistry) -> None:
    @reg.register("inspect_project", "Detect languages, frameworks, entry points and structure of the workspace.", NoArgs)
    def inspect_project(ctx: ToolContext, a: NoArgs) -> ToolResult:
        return ToolResult(True, ctx.project(refresh=True)[1])

    @reg.register("detect_framework", "List detected frameworks, languages and package managers.", NoArgs)
    def detect_framework(ctx: ToolContext, a: NoArgs) -> ToolResult:
        info = ctx.project()[0]
        return ToolResult(True, f"Frameworks/tools: {', '.join(info.frameworks) or 'none detected'}\n"
                                f"Languages: {', '.join(f'{k} ({v})' for k, v in info.languages.items()) or 'none'}\n"
                                f"Package managers: {', '.join(info.package_managers) or 'none'}")

    @reg.register("detect_dependencies", "List declared dependencies from manifests (package.json, pyproject, ...).", NoArgs)
    def detect_dependencies(ctx: ToolContext, a: NoArgs) -> ToolResult:
        info = ctx.project()[0]
        if not info.dependencies:
            return ToolResult(True, "No dependency manifests found.")
        return ToolResult(True, "\n".join(f"{k}: {', '.join(v) or '(none recognised)'}"
                                          for k, v in info.dependencies.items()))

    @reg.register("inspect_configuration",
                  "Show non-secret configuration files (secrets are redacted; .env files are never read).", ConfigArgs)
    def inspect_configuration(ctx: ToolContext, a: ConfigArgs) -> ToolResult:
        scan = scan_workspace(ctx.guard)
        picked = [f for f in scan.files if f.rel.rsplit("/", 1)[-1] in CONFIG_NAMES and f.rel.count("/") <= 2][: a.max_files]
        parts = []
        for f in picked:
            try:
                text = (ctx.guard.root / f.rel).read_text(encoding="utf-8", errors="replace")[:3000]
            except OSError:
                continue
            parts.append(f"=== {f.rel} ===\n{redact(text)}")
        env = ", ".join(scan.env_files) or "none"
        return ToolResult(True, "\n\n".join(parts) + f"\n\nEnvironment files present (contents hidden): {env}")

    @reg.register("analyze_architecture", "Summarise modules, import relationships and likely layers.", NoArgs)
    def analyze_architecture(ctx: ToolContext, a: NoArgs) -> ToolResult:
        scan = scan_workspace(ctx.guard)
        known = {f.rel for f in scan.files}
        deps: dict[str, set[str]] = defaultdict(set)
        by_dir: dict[str, int] = defaultdict(int)
        for f in scan.files[:1500]:
            by_dir[os.path.dirname(f.rel) or "."] += 1
            if f.ext in (".py", ".js", ".jsx", ".ts", ".tsx") and f.size < 200_000:
                try:
                    text = (ctx.guard.root / f.rel).read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                for imp in extract_imports(f.rel, text):
                    target = resolve_import(f.rel, imp, known)
                    if target and target != f.rel:
                        deps[f.rel].add(target)
        inbound: dict[str, int] = defaultdict(int)
        for src, targets in deps.items():
            for t in targets:
                inbound[t] += 1
        hubs = sorted(inbound.items(), key=lambda kv: -kv[1])[:10]
        module_edges: dict[tuple[str, str], int] = defaultdict(int)
        for src, targets in deps.items():
            for t in targets:
                a_, b_ = os.path.dirname(src) or ".", os.path.dirname(t) or "."
                if a_ != b_:
                    module_edges[(a_, b_)] += 1
        out = ["Directories (files):", *[f"  {d}: {n}" for d, n in sorted(by_dir.items(), key=lambda kv: -kv[1])[:15]]]
        out.append("Most-imported files:")
        out += [f"  {p} (imported by {n})" for p, n in hubs] or ["  (no local import relationships detected)"]
        out.append("Cross-module dependencies:")
        out += [f"  {x} -> {y} ({n})" for (x, y), n in sorted(module_edges.items(), key=lambda kv: -kv[1])[:15]] or ["  (none)"]
        info = detect_project(ctx.guard, scan)
        out.append("Entry points: " + (", ".join(info.entry_points) or "none detected"))
        if info.api_routes:
            out.append("API routes: " + "; ".join(info.api_routes[:10]))
        return ToolResult(True, "\n".join(out))

    @reg.register("inspect_tests", "Find test directories/files and the detected test command.", NoArgs)
    def inspect_tests(ctx: ToolContext, a: NoArgs) -> ToolResult:
        from .testing import detect_commands
        scan = scan_workspace(ctx.guard)
        tests = [f.rel for f in scan.files if re.search(r"(^|/)(tests?|__tests__|spec)/|(\.|_)(test|spec)\.\w+$|(^|/)test_\w+\.py$", f.rel)]
        cmds = detect_commands(ctx)
        return ToolResult(True, f"Test command: {cmds.get('test') or 'not detected'}\n"
                                f"{len(tests)} test file(s):\n" + "\n".join(tests[:60]))

    @reg.register("generate_project_summary", "Produce a concise project summary for context.", NoArgs)
    def generate_project_summary(ctx: ToolContext, a: NoArgs) -> ToolResult:
        return ToolResult(True, ctx.project()[1])
