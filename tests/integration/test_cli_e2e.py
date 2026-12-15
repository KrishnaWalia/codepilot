"""End-to-end CLI integration tests using Typer CliRunner and a scripted provider."""
from __future__ import annotations

from typer.testing import CliRunner

import codepilot.agent.orchestrator as orch
import codepilot.cli.app as cli_app
from codepilot.providers.base import ModelInfo
from codepilot.storage import settings as store_paths
from codepilot.storage.sessions import SessionStore

from conftest import FakeProvider, reply, tc

runner = CliRunner()


class CliStubProvider(FakeProvider):
    def __init__(self, script, model="fake-model"):
        super().__init__(script, model)
        self.list_calls = []

    def list_models(self, limit: int = 25, *, include_gated: bool = False, search: str | None = None):
        self.list_calls.append({"limit": limit, "include_gated": include_gated, "search": search})
        return [ModelInfo("Qwen/Qwen3-Coder-30B-A3B-Instruct", "fake", availability="live")]


def _patch_provider(monkeypatch, provider):
    monkeypatch.setattr(cli_app, "create_provider", lambda *a, **kw: provider)
    monkeypatch.setattr(orch, "create_provider", lambda *a, **kw: provider)


def test_cli_prompt_reads_file_end_to_end(ws, monkeypatch):
    (ws / "a.txt").write_text("hello-e2e-content\n", encoding="utf-8")
    monkeypatch.setenv("HF_TOKEN", "hf_e2e_token_value_1234567890")
    prov = CliStubProvider([
        reply("", [tc("read_file", path="a.txt")]),
        reply("The file contains hello-e2e-content."),
    ])
    _patch_provider(monkeypatch, prov)

    r = runner.invoke(cli_app.app, ["-p", "read a.txt", "--workspace", str(ws), "--no-history"])
    assert r.exit_code == 0, r.output
    assert "hello-e2e-content" in r.output
    assert "completed" in r.output


def test_cli_prompt_safe_mode_blocks_writes(ws, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_e2e_token_value_1234567890")
    prov = CliStubProvider([
        reply("", [tc("create_file", path="x.py", content="print(1)\n")]),
        reply("Cannot create x.py in safe mode."),
    ])
    _patch_provider(monkeypatch, prov)

    r = runner.invoke(cli_app.app, ["-p", "create x.py", "--workspace", str(ws), "--mode", "safe", "--no-history"])
    assert r.exit_code == 0, r.output
    assert not (ws / "x.py").exists()
    assert "blocked_by_approval" in r.output


def test_cli_models_search_and_include_gated(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_e2e_token_value_1234567890")
    prov = CliStubProvider([])
    _patch_provider(monkeypatch, prov)

    r = runner.invoke(cli_app.app, ["models", "--search", "coder", "--include-gated"])
    assert r.exit_code == 0, r.output
    assert prov.list_calls == [{"limit": 25, "include_gated": True, "search": "coder"}]
    assert "Qwen/Qwen3-Coder-30B-A3B-Instruct" in r.output


def test_cli_config_set_show_and_reset():
    r_set = runner.invoke(cli_app.app, ["config-set", "max_iterations", "15"])
    assert r_set.exit_code == 0, r_set.output

    r_show = runner.invoke(cli_app.app, ["config"])
    assert r_show.exit_code == 0 and "15" in r_show.output

    r_reset = runner.invoke(cli_app.app, ["config-reset", "--yes"])
    assert r_reset.exit_code == 0

    r_after = runner.invoke(cli_app.app, ["config"])
    assert r_after.exit_code == 0 and "25" in r_after.output


def test_cli_history_list_and_delete(ws, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_e2e_token_value_1234567890")
    prov = CliStubProvider([reply("done e2e")])
    _patch_provider(monkeypatch, prov)

    r_run = runner.invoke(cli_app.app, ["-p", "say done", "--workspace", str(ws)])
    assert r_run.exit_code == 0, r_run.output

    store = SessionStore(store_paths.data_dir() / "sessions.sqlite3")
    sessions = store.list()
    store.close()
    assert len(sessions) == 1
    sid = sessions[0].id

    r_hist = runner.invoke(cli_app.app, ["history"])
    assert r_hist.exit_code == 0 and sid[:12] in r_hist.output

    r_del = runner.invoke(cli_app.app, ["history", "--delete", sid[:12]])
    assert r_del.exit_code == 0 and sid in r_del.output

    store2 = SessionStore(store_paths.data_dir() / "sessions.sqlite3")
    assert store2.list() == []
    store2.close()


def test_cli_doctor_offline_with_groq_provider(monkeypatch):
    monkeypatch.setenv("CODEPILOT_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_e2e_groq_value_1234567890")
    r = runner.invoke(cli_app.app, ["doctor", "--offline"])
    assert r.exit_code == 0, r.output
    assert "groq API key (GROQ_API_KEY)" in r.output and "llama-3.3-70b-versatile" in r.output

