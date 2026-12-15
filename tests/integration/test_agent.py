"""Integration tests: full agent loops against a scripted (mocked) provider."""
from __future__ import annotations

import sys

import pytest

from codepilot.agent.state import Outcome
from codepilot.utils.errors import ProviderError, ToolCallingUnsupported

from conftest import FakeProvider, pycmd, reply, tc


def test_multi_tool_multi_file_task_with_verification(make_runtime, ws):
    (ws / "app.py").write_text("def add(a, b):\n    return a - b\n")
    (ws / "test_app.py").write_text("from app import add\nassert add(1, 2) == 3\n")
    verify = pycmd("import app; assert app.add(1,2)==3; print('verified')")
    script = [
        reply("Plan: 1. read app.py 2. fix add 3. add helper 4. verify", [tc("read_file", path="app.py")]),
        reply("", [tc("edit_file", path="app.py", old_string="a - b", new_string="a + b"),
                   tc("create_file", path="util.py", content="VERSION = 1\n")]),
        reply("", [tc("run_command", command=verify)]),
        reply("Fixed add() and added util.py; verification script passed."),
    ]
    rt, prov, appr = make_runtime(script, default_answer="yes")
    state = rt.run("fix the bug in add")
    assert state.outcome == Outcome.COMPLETED, state.reason
    assert (ws / "app.py").read_text() == "def add(a, b):\n    return a + b\n"
    assert (ws / "util.py").exists()
    assert sorted(state.files_changed) == ["app.py", "util.py"]
    assert "verified" in prov.calls[-1]["messages"][-1]["content"]          # real output reached the model
    assert state.tool_calls == 4 and state.iterations == 4
    assert {r.category for r in appr.requests} == {"write", "command"}
    assert "exit 0" in state.report and "Files changed: app.py, util.py" in state.report
    # undo the whole task
    rep = rt.ctx.editor.undo()
    assert rep.complete and (ws / "app.py").read_text().endswith("a - b\n") and not (ws / "util.py").exists()


def test_failed_command_recovery(make_runtime, ws):
    bad = pycmd("import sys; print('boom'); sys.exit(3)")
    good = pycmd("print('ok')")
    script = [reply("", [tc("run_command", command=bad)]),
              reply("", [tc("run_command", command=good)]),
              reply("Second attempt worked.")]
    rt, prov, _ = make_runtime(script, default_answer="yes")
    state = rt.run("run the thing")
    tool_msgs = [m for m in prov.calls[1]["messages"] if m["role"] == "tool"]
    assert "exit code 3" in tool_msgs[0]["content"] and "boom" in tool_msgs[0]["content"]
    assert state.outcome == Outcome.COMPLETED and state.errors == 1


def test_declined_approval_blocks_and_is_reported(make_runtime, ws):
    script = [reply("", [tc("create_file", path="x.py", content="1\n")]),
              reply("I could not create the file because you declined.")]
    rt, _, appr = make_runtime(script, default_answer="no")
    state = rt.run("create x.py")
    assert not (ws / "x.py").exists()
    assert state.outcome == Outcome.BLOCKED_APPROVAL and "Declined" in state.report


def test_safe_mode_previews_but_never_writes_or_executes(make_runtime, ws):
    marker = ws / "ran.txt"
    script = [reply("", [tc("create_file", path="n.py", content="print(1)\n"),
                         tc("run_command", command=pycmd(f"open(r'{marker}','w').write('x')"))]),
              reply("Here is what I would do.")]
    rt, prov, appr = make_runtime(script, mode="safe", default_answer="yes")
    state = rt.run("make n.py")
    assert not (ws / "n.py").exists() and not marker.exists() and not appr.requests
    tool_msgs = [m["content"] for m in prov.calls[1]["messages"] if m["role"] == "tool"]
    assert "+print(1)" in tool_msgs[0]            # preview shown
    assert state.outcome == Outcome.BLOCKED_APPROVAL


def test_loop_detection_stops_runaway_agent(make_runtime, ws):
    (ws / "a.txt").write_text("hi")
    same = lambda: reply("", [tc("write_file", path="../escape.txt", content="x")])  # noqa: E731
    rt, _, _ = make_runtime([same() for _ in range(10)], default_answer="yes")
    state = rt.run("loop forever")
    assert state.outcome == Outcome.PARTIAL and "loop detected" in state.reason and state.iterations <= 3


def test_duplicate_read_calls_are_short_circuited(make_runtime, ws):
    (ws / "a.txt").write_text("hi")
    script = [reply("", [tc("read_file", path="a.txt")]), reply("", [tc("read_file", path="a.txt")]),
              reply("done")]
    rt, prov, _ = make_runtime(script)
    rt.run("read it")
    assert "Duplicate call" in [m for m in prov.calls[2]["messages"] if m["role"] == "tool"][-1]["content"]


def test_iteration_and_tool_limits(make_runtime, ws):
    script = [reply("", [tc("list_directory", path=".", max_entries=i + 1)]) for i in range(10)]
    rt, _, _ = make_runtime(script, max_iterations=3)
    state = rt.run("explore")
    assert state.outcome == Outcome.PARTIAL and "iteration limit" in state.reason and state.iterations == 3
    script = [reply("", [tc("list_directory", path=".", max_entries=i + 1) for i in range(5)])] * 3
    rt2, _, _ = make_runtime(list(script), max_tool_calls=2)
    s2 = rt2.run("explore")
    assert s2.tool_calls == 2 and "tool-call limit" in s2.reason


def test_unknown_tool_is_rejected_and_reported_to_model(make_runtime):
    script = [reply("", [tc("format_disk", drive="C")]), reply("sorry")]
    rt, prov, _ = make_runtime(script)
    state = rt.run("do it")
    msg = [m for m in prov.calls[1]["messages"] if m["role"] == "tool"][0]["content"]
    assert "Unknown or unavailable tool" in msg and state.errors == 1


def test_provider_errors_map_to_blocked_provider(make_runtime):
    rt, _, _ = make_runtime([ProviderError("bad token", "auth")])
    s = rt.run("hello")
    assert s.outcome == Outcome.BLOCKED_PROVIDER
    rt2, _, _ = make_runtime([ProviderError("down", "server")])
    assert rt2.run("hello").outcome == Outcome.FAILED


def test_fallback_structured_protocol_when_tools_unsupported(make_runtime, ws):
    (ws / "a.txt").write_text("content-xyz")
    script = [ToolCallingUnsupported(),
              reply('{"tool_calls":[{"name":"read_file","arguments":{"path":"a.txt"}}]}'),
              reply('{"final": "The file says content-xyz."}')]
    rt, prov, _ = make_runtime(script)
    state = rt.run("what is in a.txt?")
    assert state.outcome == Outcome.COMPLETED and state.final_text == "The file says content-xyz."
    assert prov.calls[1]["tools"] is None                                   # no native tools sent
    assert "Tool protocol" in prov.calls[1]["messages"][0]["content"]
    assert "content-xyz" in prov.calls[2]["messages"][-1]["content"]
    assert rt.native_tools is False
    roles = [m["role"] for m in prov.calls[2]["messages"][1:]]
    assert all(a != b for a, b in zip(roles, roles[1:]))                    # strict alternation


def test_fallback_text_is_never_executed(make_runtime, ws):
    marker = ws / "pwned.txt"
    script = [ToolCallingUnsupported(), reply(f'run this: {pycmd(f"open(r{chr(39)}{marker}{chr(39)},{chr(39)}w{chr(39)})")}')]
    rt, _, appr = make_runtime(script, default_answer="yes")
    state = rt.run("hello")
    assert not marker.exists() and not appr.requests and state.outcome == Outcome.COMPLETED


def test_read_only_tasks_cannot_use_write_tools(make_runtime, ws):
    script = [reply("", [tc("create_file", path="z.txt", content="x")]), reply("ok")]
    rt, prov, appr = make_runtime(script, default_answer="yes")
    rt.run("/plan something", read_only=True)
    assert not (ws / "z.txt").exists() and not appr.requests
    assert all(t["function"]["name"] != "create_file" for t in prov.calls[0]["tools"])


def test_verification_nudge_when_files_changed_without_checks(make_runtime, ws):
    script = [reply("", [tc("create_file", path="a.py", content="1\n")]), reply("All done!"),
              reply("Nothing was verified; I only created a.py.")]
    rt, prov, _ = make_runtime(script, default_answer="yes")
    state = rt.run("create a.py")
    assert "no verification" in prov.calls[2]["messages"][-1]["content"]
    assert "Verification: NOT run" in state.report


def test_context_compaction_during_long_task(make_runtime, ws):
    (ws / "big.txt").write_text("line\n" * 5000)
    script = [reply("", [tc("read_file", path="big.txt", start_line=i * 100 + 1, end_line=i * 100 + 100)]) for i in range(6)]
    script.append(reply("done reading"))
    rt, prov, _ = make_runtime(script, context_tokens=900)
    state = rt.run("read big.txt in chunks")
    assert state.outcome == Outcome.COMPLETED
    assert any("compacted" in m.get("content", "") or m.get("content", "").startswith("[Summary") for m in prov.calls[-1]["messages"])


def test_cancellation(make_runtime, ws):
    rt, prov, _ = make_runtime([reply("")])
    rt.ctx.cancel.set()
    orig = rt.ctx.cancel.clear
    rt.ctx.cancel.clear = lambda: None   # simulate a cancel that arrives right after the task starts
    state = rt.run("x")
    rt.ctx.cancel.clear = orig
    assert state.outcome == Outcome.CANCELLED and not prov.calls


def test_session_persistence_and_resume(ws, tmp_path):
    from codepilot.agent.orchestrator import build_runtime
    from codepilot.config import load_settings
    from codepilot.storage.sessions import SessionStore
    from codepilot.permissions.approvals import ScriptedApprover
    s = load_settings(ws, persistence=True)
    s.token = "hf_x_token_value_123456789"
    db = tmp_path / "s.sqlite3"
    store = SessionStore(db)
    rt = build_runtime(s, approver=ScriptedApprover(), provider=FakeProvider([reply("first answer")]), store=store)
    rt.run("hello there")
    sid = rt.session_id
    rt2 = build_runtime(s, approver=ScriptedApprover(), provider=FakeProvider([reply("second")]), store=store, resume_session=sid)
    assert any(m["content"] == "first answer" for m in rt2.conversation.messages if m["role"] == "assistant")
    rt2.run("and again")
    assert len(store.load_messages(sid)) >= 4


def test_dev_server_lifecycle(make_runtime, ws):
    code = "import time; print('server up', flush=True); time.sleep(30)"
    script = [reply("", [tc("start_development_server", command=pycmd(code), wait_seconds=2)]), reply("started")]
    rt, prov, _ = make_runtime(script, default_answer="yes")
    try:
        rt.run("start the server")
        out = [m for m in prov.calls[1]["messages"] if m["role"] == "tool"][0]["content"]
        assert "server up" in out and "proc-" in out
        pid = rt.ctx.processes.list()[0].id
        res = rt.registry.execute("inspect_process_output", '{"process_id": "%s", "stop": true}' % pid, rt.ctx)
        assert res.ok and "running" in res.output
    finally:
        rt.ctx.processes.stop_all()


def test_command_timeout_enforced(make_runtime, ws):
    rt, _, _ = make_runtime([], default_answer="yes")
    res = rt.registry.execute("run_command", '{"command": %s, "timeout": 1}' % __import__("json").dumps(pycmd("import time; time.sleep(20)")), rt.ctx)
    assert not res.ok and "TIMED OUT" in res.output


def test_execute_tests_detects_pytest(make_runtime, ws):
    (ws / "tests").mkdir()
    (ws / "tests" / "test_ok.py").write_text("def test_ok():\n    assert 1 + 1 == 2\n")
    (ws / "pytest.ini").write_text("[pytest]\n")
    (ws / "requirements.txt").write_text("pytest\n")
    rt, _, _ = make_runtime([], default_answer="yes")
    from codepilot.tools import testing
    cmds = testing.detect_commands(rt.ctx)
    assert "pytest" in cmds["test"]
    # run with the interpreter that has pytest installed
    res = rt.registry.execute("run_command", __import__("json").dumps({"command": pycmd("import pytest,sys; sys.exit(pytest.main([r'-q', r'tests']))")}), rt.ctx)
    assert res.ok, res.output


def test_cumulative_session_counters(make_runtime, ws):
    (ws / "a.txt").write_text("hi", encoding="utf-8")
    script = [
        reply("", [tc("read_file", path="a.txt")]),
        reply("read it"),
        reply("second answer"),
    ]
    rt, _, _ = make_runtime(script)
    rt.run("read a.txt")
    rt.run("say hello")
    assert rt.tasks_run == 2 and rt.total_tool_calls == 1
    assert rt.total_prompt_tokens == 30 and rt.total_completion_tokens == 15

