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


