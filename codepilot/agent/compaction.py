"""Conversation history compaction (local, deterministic; optionally model-assisted)."""
from __future__ import annotations

import json
from typing import Any

from ..context.budget import messages_tokens

SUMMARY_PREFIX = "[Summary of earlier conversation]\n"


def shrink_tool_results(messages: list[dict[str, Any]], keep_last: int = 6, max_chars: int = 400) -> int:
    """Truncate old tool outputs in place. Returns number of messages shrunk."""
    idx = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    shrunk = 0
    for i in idx[:-keep_last] if keep_last else idx:
        content = messages[i].get("content") or ""
        if len(content) > max_chars:
            messages[i]["content"] = content[:max_chars] + f"\n... [older tool output compacted, {len(content) - max_chars} chars removed]"
            shrunk += 1
    return shrunk


def _digest(messages: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for m in messages:
        role, content = m.get("role"), (m.get("content") or "").strip()
        if role == "user" and not content.startswith(SUMMARY_PREFIX):
            lines.append("USER: " + content.split("\n\n[Context hints")[0][:300])
        elif role == "assistant":
            calls = [f"{tc['function']['name']}({tc['function']['arguments'][:80]})" for tc in m.get("tool_calls") or []]
            if calls:
                lines.append("ASSISTANT tools: " + ", ".join(calls)[:300])
            if content:
                lines.append("ASSISTANT: " + content[:300])
        elif content.startswith(SUMMARY_PREFIX):
            lines.append(content[len(SUMMARY_PREFIX):][:1500])
    return "\n".join(lines)[:6000]


def compact_messages(messages: list[dict[str, Any]], *, keep_turns: int = 2, provider=None) -> tuple[list[dict[str, Any]], str]:
    """Return (new_messages, summary). Older turns are replaced by one summary message.

    Cuts only at user-message boundaries so assistant tool_calls/tool results stay paired.
    """
    shrink_tool_results(messages)
    user_idx = [i for i, m in enumerate(messages) if m.get("role") == "user" and not (m.get("content") or "").startswith(SUMMARY_PREFIX)]
    if len(user_idx) <= keep_turns:
        return messages, ""
    cut = user_idx[-keep_turns]
    old, recent = messages[:cut], messages[cut:]
    digest = _digest(old)
    summary = digest
    if provider is not None:
        try:
            resp = provider.chat(
                [{"role": "system", "content": "Summarise this coding-session digest in under 200 words. Keep file "
                                               "names, decisions, errors and open tasks. Do not add facts."},
                 {"role": "user", "content": digest}], None, None, False)
            if resp.content.strip():
                summary = resp.content.strip()
        except Exception:  # noqa: BLE001 - local digest is a safe fallback
            summary = digest
    new = [{"role": "user", "content": SUMMARY_PREFIX + summary},
           {"role": "assistant", "content": "Understood. I'll continue from this summary."}] + recent
    return new, summary


def needs_compaction(messages: list[dict[str, Any]], limit_tokens: int) -> bool:
    return messages_tokens(messages) > limit_tokens


def dump(messages: list[dict[str, Any]]) -> str:
    return json.dumps(messages)
