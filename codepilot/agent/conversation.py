"""Conversation container and wire-format conversion."""
from __future__ import annotations

import json
from typing import Any

from ..providers.base import ChatResponse
from .compaction import compact_messages, needs_compaction


class Conversation:
    """Canonical history in OpenAI chat format (assistant.tool_calls + role=tool results)."""

    def __init__(self, messages: list[dict[str, Any]] | None = None):
        self.messages: list[dict[str, Any]] = messages or []
        self.summary = ""

    def add_user(self, text: str) -> dict[str, Any]:
        m = {"role": "user", "content": text}
        self.messages.append(m)
        return m

    def add_assistant(self, resp: ChatResponse) -> dict[str, Any]:
        m = resp.assistant_message()
        self.messages.append(m)
        return m

    def add_tool(self, call_id: str, name: str, content: str) -> dict[str, Any]:
        m = {"role": "tool", "tool_call_id": call_id, "name": name, "content": content}
        self.messages.append(m)
        return m

    def repair(self) -> None:
        """After an interruption, give every dangling tool call a result so the history stays valid."""
        answered = {m.get("tool_call_id") for m in self.messages if m.get("role") == "tool"}
        for m in list(self.messages):
            for tc in m.get("tool_calls") or []:
                if tc["id"] not in answered:
                    self.add_tool(tc["id"], tc["function"]["name"], "<tool_output>\nNot executed: interrupted by user.\n</tool_output>")

    def clear(self) -> None:
        self.messages.clear()
        self.summary = ""

    def compact(self, provider=None, keep_turns: int = 2) -> str:
        self.messages, summary = compact_messages(self.messages, keep_turns=keep_turns, provider=provider)
        if summary:
            self.summary = summary
        return summary

    def over_budget(self, limit_tokens: int) -> bool:
        return needs_compaction(self.messages, limit_tokens)

    def wire(self, system: str, native_tools: bool) -> list[dict[str, Any]]:
        """Messages in the shape the provider expects."""
        out: list[dict[str, Any]] = [{"role": "system", "content": system}]
        if native_tools:
            out.extend(self.messages)
            return out
        for m in self.messages:
            role = m["role"]
            if role == "assistant" and m.get("tool_calls"):
                calls = []
                for tc in m["tool_calls"]:
                    try:
                        args = json.loads(tc["function"]["arguments"] or "{}")
                    except ValueError:
                        args = {}
                    calls.append({"name": tc["function"]["name"], "arguments": args})
                out.append({"role": "assistant", "content": json.dumps({"tool_calls": calls})})
            elif role == "tool":
                out.append({"role": "user", "content": f"TOOL_RESULT for {m.get('name', 'tool')}:\n{m['content']}"})
            else:
                out.append({"role": role, "content": m.get("content") or ""})
        merged: list[dict[str, Any]] = []
        for m in out:  # many chat templates require strict alternation
            if merged and merged[-1]["role"] == m["role"] and m["role"] in ("user", "assistant"):
                merged[-1] = {**merged[-1], "content": merged[-1]["content"] + "\n\n" + m["content"]}
            else:
                merged.append(m)
        return merged
