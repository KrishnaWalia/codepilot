"""Relevant-file selection without embeddings: keyword scoring + symbol match + import expansion."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

from ..security.workspace import WorkspaceGuard
from .budget import ContextBudget
from .scanner import ScanResult
from .symbols import extract_imports, extract_symbols, resolve_import

STOPWORDS = {
    "the", "a", "an", "and", "or", "to", "of", "in", "for", "on", "with", "this", "that", "is", "it", "my",
    "me", "please", "all", "from", "into", "add", "make", "create", "build", "fix", "find", "why", "how",
    "project", "code", "file", "files", "use", "using", "run", "new", "be", "are", "can", "you", "i", "app",
    "application", "complete", "entire", "explain", "analyze", "refactor", "update", "change", "implement",
}
TEXT_EXT_LIMIT = 150_000


@dataclass
class Selected:
    path: str
    score: float
    reason: str


def keywords(query: str) -> list[str]:
    words = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", query.lower())
    out: list[str] = []
    for w in words:
        for part in re.split(r"_+", w):
            if part and part not in STOPWORDS and part not in out and len(part) > 2:
                out.append(part)
    return out[:12]


def select_relevant(guard: WorkspaceGuard, scan: ScanResult, query: str, limit: int = 8) -> list[Selected]:
    kws = keywords(query)
    if not kws:
        return []
    known = {f.rel for f in scan.files}
    scores: dict[str, tuple[float, list[str]]] = {}

    def bump(path: str, amount: float, why: str) -> None:
        cur = scores.setdefault(path, (0.0, []))
        cur[1].append(why) if why not in cur[1] else None
        scores[path] = (cur[0] + amount, cur[1])

    texts: dict[str, str] = {}
    for f in scan.files:
        low = f.rel.lower()
        for k in kws:
            if k in low:
                bump(f.rel, 3.0, f"path matches '{k}'")
        if f.size <= TEXT_EXT_LIMIT and f.ext not in (".md", ".txt", ".json", ".lock", ".svg", ".csv"):
            try:
                text = (guard.root / f.rel).read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            texts[f.rel] = text
            lowt = text.lower()
            for k in kws:
                n = lowt.count(k)
                if n:
                    bump(f.rel, min(n, 5) * 0.8, f"content mentions '{k}'")
            for s in extract_symbols(f.rel, text):
                if any(k in s.name.lower() for k in kws):
                    bump(f.rel, 2.0, f"defines {s.kind} {s.name}")
    ranked = sorted(scores.items(), key=lambda kv: -kv[1][0])[:limit]
    selected = {p: Selected(p, sc, "; ".join(why[:3])) for p, (sc, why) in ranked}
    # follow local imports of the top three
    for p, _ in ranked[:3]:
        for imp in extract_imports(p, texts.get(p, "")):
            target = resolve_import(p, imp, known)
            if target and target not in selected and len(selected) < limit + 3:
                selected[target] = Selected(target, 0.5, f"imported by {p}")
    return sorted(selected.values(), key=lambda s: -s.score)


def build_context(guard: WorkspaceGuard, selected: list[Selected], budget: ContextBudget,
                  head_lines: int = 60, top_n: int = 3) -> str:
    """Compose a prompt block: hints for all files, heads of the top few, with budget warnings."""
    if not selected:
        return ""
    lines = ["Likely relevant files (ranked by keyword/symbol/import analysis):"]
    for s in selected:
        lines.append(f"- {s.path}  [{s.reason}]")
    block = "\n".join(lines)
    out = [budget.take("relevant-file list", block) or ""]
    for s in selected[:top_n]:
        try:
            text = (guard.root / s.path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        head = "\n".join(text.splitlines()[:head_lines])
        part = budget.take(s.path, f"\n--- {s.path} (first {head_lines} lines) ---\n{head}")
        if part:
            out.append(part)
    warn = budget.warning()
    if warn:
        out.append("\nNOTE: " + warn)
    return "\n".join(o for o in out if o)
