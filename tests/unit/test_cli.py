"""CLI smoke tests (no network)."""
from __future__ import annotations

import subprocess
import sys

from typer.testing import CliRunner

from codepilot import __version__
from codepilot.cli.app import app

runner = CliRunner()


def test_version():
    r = runner.invoke(app, ["--version"])
    assert r.exit_code == 0 and __version__ in r.output


def test_config_hides_token(monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_cli_secret_value_1234567890")
    r = runner.invoke(app, ["config"])
    assert r.exit_code == 0 and "hf_cli_secret" not in r.output and "environment" in r.output


def test_no_token_message():
    r = runner.invoke(app, [])
    assert r.exit_code == 1 and "setup" in r.output


def test_doctor_offline():
    r = runner.invoke(app, ["doctor", "--offline"])
    assert "codepilot doctor" in r.output and "local AI libraries" in r.output


def test_history_commands():
    assert runner.invoke(app, ["history"]).exit_code == 0
    assert runner.invoke(app, ["history-clear", "--yes"]).exit_code == 0


def test_init_command(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"react": "18"}}')
    r = runner.invoke(app, ["init", "--workspace", str(tmp_path)])
    assert r.exit_code == 0 and "React" in r.output and (tmp_path / ".codepilot" / "project_summary.md").exists()


def test_slash_commands_dispatch(make_runtime, ws):
    from codepilot.cli.commands import COMMANDS, dispatch
    from codepilot.cli.display import Display
    from codepilot.cli.interface import Interface
    rt, _, _ = make_runtime([])
    ui = Interface(rt.settings, Display(), runtime=rt)
    required = {"help", "init", "ask", "plan", "edit", "create", "fix", "refactor", "explain", "search", "test", "run",
                "model", "models", "context", "diff", "undo", "history", "compact", "clear", "permissions", "exit"}
    assert required <= {c.name for c in COMMANDS}
    for line in ("/help", "/context", "/permissions", "/permissions safe", "/permissions set write allow", "/model", "/diff", "/undo list",
                 "/history", "/compact", "/clear", "/bogus"):
        dispatch(ui, line)
    assert rt.ctx.permissions.mode == "custom"
    dispatch(ui, "/exit")
    assert ui.running is False


def test_module_entrypoint():
    r = subprocess.run([sys.executable, "-m", "codepilot", "--version"], capture_output=True, text=True)
    assert r.returncode == 0 and __version__ in r.stdout


def test_config_set_and_reset_commands():
    r1 = runner.invoke(app, ["config-set", "mode", "safe"])
    assert r1.exit_code == 0 and "safe" in r1.output
    r_bad = runner.invoke(app, ["config-set", "token", "hf_x"])
    assert r_bad.exit_code == 2
    r2 = runner.invoke(app, ["config-reset", "--yes"])
    assert r2.exit_code == 0 and "reset" in r2.output.lower()


def test_resume_and_history_delete(ws):
    from codepilot.agent.orchestrator import build_runtime
    from codepilot.cli.commands import dispatch
    from codepilot.cli.display import Display
    from codepilot.cli.interface import Interface
    from codepilot.config import load_settings
    from codepilot.permissions.approvals import ScriptedApprover
    from codepilot.storage import settings as store_paths
    from codepilot.storage.sessions import SessionStore
    from conftest import FakeProvider, reply

    db = store_paths.data_dir() / "sessions.sqlite3"
    store = SessionStore(db)
    old_id = store.create(str(ws), "fake-model")
    store.add_message(old_id, {"role": "user", "content": "earlier task"})
    store.add_message(old_id, {"role": "assistant", "content": "earlier reply"})

    s = load_settings(ws, persistence=True)
    s.token = "hf_test_token_value_1234567890"
    rt = build_runtime(s, approver=ScriptedApprover(), provider=FakeProvider([reply("ok")]), store=store)
    ui = Interface(s, Display(), runtime=rt)
    dispatch(ui, f"/resume {old_id[:-2]}")
    assert rt.session_id == old_id
    assert any(m["content"] == "earlier reply" for m in rt.conversation.messages)
    dispatch(ui, "/resume missing-id")
    assert rt.session_id == old_id
    store.close()

    r_del = runner.invoke(app, ["history", "--delete", old_id[:-2]])
    assert r_del.exit_code == 0 and old_id in r_del.output
    r_miss = runner.invoke(app, ["history", "--delete", old_id])
    assert r_miss.exit_code == 1


def test_checkpoint_and_restore_commands(make_runtime, ws, monkeypatch):
    from codepilot.cli.commands import dispatch
    from codepilot.cli.display import Display
    from codepilot.cli.interface import Interface

    (ws / "app.py").write_text("v = 1\n", encoding="utf-8")
    rt, _, _ = make_runtime([], default_answer="yes")
    ui = Interface(rt.settings, Display(), runtime=rt)

    dispatch(ui, "/checkpoint")
    dispatch(ui, "/checkpoint before edit")
    cps = rt.ctx.checkpoints.list()
    assert len(cps) == 1 and cps[0].label == "before edit"
    dispatch(ui, "/checkpoint")

    rt.ctx.editor.begin("edit")
    rt.ctx.editor.read("app.py")
    rt.ctx.editor.apply("app.py", "v = 2\n")
    assert (ws / "app.py").read_text(encoding="utf-8") == "v = 2\n"

    monkeypatch.setattr(ui, "confirm", lambda _q: True)
    dispatch(ui, f"/restore {cps[0].id}")
    assert (ws / "app.py").read_text(encoding="utf-8") == "v = 1\n"
    dispatch(ui, "/restore unknown-cp")


def test_export_transcript_redacts_and_respects_safe_mode(make_runtime, ws):
    from codepilot.cli.commands import dispatch
    from codepilot.cli.display import Display
    from codepilot.cli.interface import Interface

    rt_safe, _, _ = make_runtime([], mode="safe")
    rt_safe.conversation.add_user("secret is hf_abcdefghijklmnopqrstuvwxyz0123")
    ui_safe = Interface(rt_safe.settings, Display(), runtime=rt_safe)
    dispatch(ui_safe, "/export transcript.md")
    assert not (ws / "transcript.md").exists()

    rt, _, _ = make_runtime([], mode="developer", default_answer="yes")
    rt.conversation.add_user("secret is hf_abcdefghijklmnopqrstuvwxyz0123")
    rt.conversation.add_assistant(
        __import__("codepilot.providers.base", fromlist=["ChatResponse"]).ChatResponse("acknowledged")
    )
    ui = Interface(rt.settings, Display(), runtime=rt)
    dispatch(ui, "/export transcript.md")
    text = (ws / "transcript.md").read_text(encoding="utf-8")
    assert "acknowledged" in text and "hf_abcdef" not in text and "[REDACTED]" in text


def test_provider_cli_flag_and_config_display(monkeypatch):
    r_missing = runner.invoke(app, ["--provider", "groq"])
    assert r_missing.exit_code == 1 and "groq" in r_missing.output and "GROQ_API_KEY" in r_missing.output

    r_bad = runner.invoke(app, ["--provider", "unknown-prov"])
    assert r_bad.exit_code == 2

    monkeypatch.setenv("CODEPILOT_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_secret_cli_value_1234567890")
    r_cfg = runner.invoke(app, ["config"])
    assert r_cfg.exit_code == 0 and "groq" in r_cfg.output and "GROQ_API_KEY" in r_cfg.output
    assert "gsk_secret_cli" not in r_cfg.output






