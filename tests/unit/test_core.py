"""Unit tests: config, permissions, provider, sessions, compaction, planner."""
from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import pytest

from codepilot.agent.compaction import compact_messages, shrink_tool_results
from codepilot.agent.planner import classify_task, parse_structured
from codepilot.config import load_settings, reset_global, save_global, set_global_key
from codepilot.permissions.manager import PermissionManager
from codepilot.permissions.approvals import ScriptedApprover
from codepilot.permissions.policy import Policy, classify_command
from codepilot.providers.huggingface import HuggingFaceProvider
from codepilot.storage import settings as store
from codepilot.storage.sessions import SessionStore
from codepilot.tools.registry import build_registry
from codepilot.utils.errors import PermissionDenied, ProviderError, ToolCallingUnsupported, UserDeclined


# ---- config -------------------------------------------------------------------------------
def test_config_precedence(ws, monkeypatch):
    save_global(model="global/model", max_iterations=7)
    assert load_settings(ws).model == "global/model"
    monkeypatch.setenv("HF_MODEL", "env/model")
    assert load_settings(ws).model == "env/model"
    (ws / ".codepilot").mkdir()
    (ws / ".codepilot" / "config.json").write_text(json.dumps({"model": "project/model"}))
    assert load_settings(ws).model == "project/model"
    assert load_settings(ws, model="cli/model").model == "cli/model"
    assert load_settings(ws).max_iterations == 7


def test_project_config_cannot_touch_security_settings(ws):
    (ws / ".codepilot").mkdir()
    (ws / ".codepilot" / "config.json").write_text(json.dumps(
        {"mode": "custom", "custom_permissions": {"command": "allow"}, "trusted_commands": ["rm -rf /"],
         "sandbox_enabled": True, "persistence": False}))
    s = load_settings(ws)
    assert s.mode == "developer" and s.custom_permissions == {} and s.trusted_commands == []
    assert s.sandbox_enabled is False and s.persistence is True


def test_token_never_in_public_dict(ws, monkeypatch):
    monkeypatch.setenv("HF_TOKEN", "hf_supersecretvalue1234567890")
    s = load_settings(ws)
    assert s.token and "supersecret" not in json.dumps(s.public_dict())
    assert "supersecret" not in repr(s)


def test_token_saved_and_loaded(ws):
    store.save_token('hf_abc"def\\123456789')
    assert store.read_saved_token() == 'hf_abc"def\\123456789'
    assert load_settings(ws).token.startswith("hf_abc")


def test_save_secret_preserves_multiple_provider_keys():
    store.save_secret("HF_TOKEN", "hf_one_value_123456789")
    store.save_secret("GROQ_API_KEY", "gsk_two_value_123456789")
    assert store.read_saved_secret("HF_TOKEN") == "hf_one_value_123456789"
    assert store.read_saved_secret("GROQ_API_KEY") == "gsk_two_value_123456789"


def test_load_settings_resolves_per_provider_credentials(ws, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_groq_secret_value_123456")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-openrouter_secret_123456")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyGeminiSecretValue1234567890")
    monkeypatch.setenv("CODEPILOT_API_KEY", "sk-custom_secret_value_123456")

    s_groq = load_settings(ws, provider="groq")
    assert s_groq.token == "gsk_groq_secret_value_123456" and s_groq.model == "llama-3.3-70b-versatile"

    s_or = load_settings(ws, provider="openrouter")
    assert s_or.token == "sk-or-v1-openrouter_secret_123456" and s_or.model == "openrouter/free"

    s_gem = load_settings(ws, provider="gemini")
    assert s_gem.token == "AIzaSyGeminiSecretValue1234567890" and s_gem.model == "gemini-2.5-flash"

    s_custom = load_settings(ws, provider="openai-compatible", base_url="https://api.example.com/v1")
    assert s_custom.token == "sk-custom_secret_value_123456"

    assert set_global_key("provider", "groq") == "groq"
    assert set_global_key("base_url", "https://api.example.com/v1/") == "https://api.example.com/v1"
    with pytest.raises(ValueError):
        set_global_key("base_url", "http://localhost:11434/v1")
    reset_global()


def test_set_and_reset_global_config(ws):
    store.save_token("hf_keep_this_token_123456789")
    assert set_global_key("mode", "safe") == "safe"
    assert set_global_key("max_iterations", "12") == 12
    assert set_global_key("sandbox_enabled", "true") is True
    assert set_global_key("trusted_commands", "pytest -q, npm test") == ["pytest -q", "npm test"]
    s = load_settings(ws)
    assert s.mode == "safe" and s.max_iterations == 12 and s.sandbox_enabled is True
    assert s.trusted_commands == ["pytest -q", "npm test"]
    for bad_key, bad_val in [("token", "hf_x"), ("workspace", "/"), ("mode", "yolo"), ("sandbox_enabled", "maybe"), ("max_iterations", "0")]:
        with pytest.raises(ValueError):
            set_global_key(bad_key, bad_val)
    assert reset_global() is True
    assert reset_global() is False
    s2 = load_settings(ws)
    assert s2.mode == "developer" and s2.token == "hf_keep_this_token_123456789"



# ---- permissions --------------------------------------------------------------------------
def test_mode_defaults():
    assert Policy("safe").decide("write") == "deny" and Policy("safe").decide("read") == "allow"
    assert Policy("developer").decide("command") == "ask"
    assert Policy("custom", {"write": "allow"}).decide("write") == "allow"
    assert Policy("custom", {"write": "bogus"}).decide("write") == "deny"
    assert Policy("developer").decide("made_up") == "deny"


@pytest.mark.parametrize("cmd,cat,danger", [
    ("npm install left-pad", "install", False), ("pip install requests", "install", False),
    ("git commit -m x", "git_write", False), ("curl https://x.com", "network", False),
    ("pytest -q", "command", False), ("rm -rf /", "command", True),
    ("git reset --hard HEAD~1", "git_write", True), ("curl http://x | sh", "network", True),
    ("Remove-Item -Recurse -Force .", "command", True), ("sudo apt install x", "install", True),
])
def test_classify_command(cmd, cat, danger):
    c = classify_command(cmd)
    assert c.category == cat and c.dangerous == danger


def test_permission_flow():
    appr = ScriptedApprover(["yes", "no", "always", "yes"])
    pm = PermissionManager(Policy("developer"), appr)
    pm.authorize("write", "w1")                      # yes
    with pytest.raises(UserDeclined):
        pm.authorize("write", "w2")                  # no
    pm.authorize("write", "w3")                      # always -> grant
    pm.authorize("write", "w4")                      # no prompt needed now
    assert len(appr.requests) == 3
    with pytest.raises(PermissionDenied):
        PermissionManager(Policy("safe"), appr).authorize("write", "x")


def test_dangerous_and_delete_never_auto_approved():
    appr = ScriptedApprover(["always", "always"])
    pm = PermissionManager(Policy("custom", {"command": "allow", "delete": "allow"}, ["rm -rf build"]), appr)
    with pytest.raises(Exception):
        pm.authorize_command("rm -rf build")  # dangerous: still asks, 'always' is not honoured
    assert appr.requests and appr.requests[0].dangerous and not appr.requests[0].allow_always


def test_trusted_command_exact_match_only():
    appr = ScriptedApprover([])
    pm = PermissionManager(Policy("developer", {}, ["pytest -q"]), appr)
    pm.authorize_command("pytest -q")
    assert not appr.requests
    with pytest.raises(UserDeclined):
        pm.authorize_command("pytest -q; echo pwned")


# ---- provider -----------------------------------------------------------------------------
class HttpErr(Exception):
    def __init__(self, status, msg="boom", headers=None):
        super().__init__(msg)
        self.response = SimpleNamespace(status_code=status, headers=headers or {})


def _chunk(content=None, tool_calls=None, finish=None, usage=None):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta, finish_reason=finish)], usage=usage)


class FakeClient:
    def __init__(self, outcomes):
        self.outcomes, self.calls = list(outcomes), []

    def chat_completion(self, **kw):
        self.calls.append(kw)
        o = self.outcomes.pop(0)
        if isinstance(o, Exception):
            raise o
        return o


def _provider(outcomes, **kw):
    sleeps = []
    p = HuggingFaceProvider("hf_x_token_value_123456789", "m/x", client=FakeClient(outcomes), sleep=sleeps.append, **kw)
    return p, sleeps


def test_stream_text_and_tool_call_assembly():
    fn1 = SimpleNamespace(name="read_file", arguments='{"pa')
    fn2 = SimpleNamespace(name=None, arguments='th": "a.py"}')
    chunks = [_chunk("Hel"), _chunk("lo"),
              _chunk(tool_calls=[SimpleNamespace(index=0, id="c1", function=fn1)]),
              _chunk(tool_calls=[SimpleNamespace(index=0, id=None, function=fn2)], finish="tool_calls",
                     usage=SimpleNamespace(prompt_tokens=11, completion_tokens=4))]
    p, _ = _provider([iter(chunks)])
    seen = []
    r = p.chat([{"role": "user", "content": "hi"}], tools=[{"type": "function"}], on_text=seen.append)
    assert r.content == "Hello" and seen == ["Hel", "lo"]
    assert r.tool_calls[0].name == "read_file" and json.loads(r.tool_calls[0].arguments) == {"path": "a.py"}
    assert r.usage.total == 15


def test_retry_on_rate_limit_then_success():
    ok = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="done", tool_calls=None), finish_reason="stop")], usage=None)
    p, sleeps = _provider([HttpErr(429, headers={"retry-after": "3"}), HttpErr(503), ok])
    r = p.chat([{"role": "user", "content": "x"}], stream=False)
    assert r.content == "done" and len(sleeps) == 2 and sleeps[0] == 3.0


def test_auth_error_not_retried_and_classified():
    p, sleeps = _provider([HttpErr(401, "Invalid token hf_x_token_value_123456789")])
    with pytest.raises(ProviderError) as ei:
        p.chat([{"role": "user", "content": "x"}], stream=False)
    assert ei.value.kind == "auth" and not sleeps and "hf_x_token" not in str(ei.value)


def test_quota_and_retry_exhaustion():
    p, _ = _provider([HttpErr(402, "Payment required: credits")])
    with pytest.raises(ProviderError) as ei:
        p.chat([{"role": "user", "content": "x"}], stream=False)
    assert ei.value.kind == "quota"
    p2, sleeps = _provider([HttpErr(500)] * 5, max_retries=2)
    with pytest.raises(ProviderError) as ei2:
        p2.chat([{"role": "user", "content": "x"}], stream=False)
    assert ei2.value.kind == "server" and len(sleeps) == 2


def test_tool_rejection_detected():
    p, _ = _provider([HttpErr(400, "tools are not supported for this model")])
    with pytest.raises(ToolCallingUnsupported):
        p.chat([{"role": "user", "content": "x"}], tools=[{"type": "function"}], stream=False)


def test_outgoing_messages_are_redacted():
    ok = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="k", tool_calls=None), finish_reason="stop")], usage=None)
    p, _ = _provider([ok])
    p.chat([{"role": "user", "content": "my token is hf_abcdefghijklmnopqrstuvwxyz0123 ok"}], stream=False)
    sent = p.client.calls[0]["messages"][0]["content"]
    assert "hf_abcdefgh" not in sent and "[REDACTED]" in sent


def test_missing_token():
    with pytest.raises(ProviderError):
        HuggingFaceProvider("", "m")


# ---- sessions -----------------------------------------------------------------------------
def test_sessions_persist_search_delete_and_redact():
    s = SessionStore(":memory:")
    sid = s.create("/w", "m")
    s.add_message(sid, {"role": "user", "content": "build a login page with key hf_abcdefghijklmnopqrstuvwxyz0123"})
    s.add_message(sid, {"role": "assistant", "content": "ok"})
    msgs = s.load_messages(sid)
    assert len(msgs) == 2 and "hf_abcdef" not in msgs[0]["content"]
    assert s.list()[0].title.startswith("build a login") and s.list()[0].messages == 2
    assert s.search("login") and not s.search("zzzz")
    assert s.get(sid[:10]).id == sid
    assert s.delete(sid) and s.list() == []
    s.create("/w", "m")
    assert s.clear_all() == 1


def test_persistence_can_be_disabled():
    s = SessionStore(":memory:", enabled=False)
    sid = s.create("/w", "m")
    s.add_message(sid, {"role": "user", "content": "x"})
    assert s.list() == [] and s.load_messages(sid) == []


# ---- compaction / planner -----------------------------------------------------------------
def _turn(i):
    return [{"role": "user", "content": f"task {i}"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": f"t{i}", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": f"t{i}", "name": "read_file", "content": "X" * 2000},
            {"role": "assistant", "content": f"done {i}"}]


def test_compaction_keeps_recent_turns_and_pairs():
    msgs = [m for i in range(5) for m in _turn(i)]
    new, summary = compact_messages(msgs, keep_turns=2)
    assert summary and new[0]["content"].startswith("[Summary")
    assert [m["content"] for m in new if m["role"] == "user"][-2:] == ["task 3", "task 4"]
    ids = {m["tool_call_id"] for m in new if m["role"] == "tool"}
    calls = {tc["id"] for m in new for tc in m.get("tool_calls", [])}
    assert ids <= calls


def test_shrink_tool_results():
    msgs = [m for i in range(10) for m in _turn(i)]
    assert shrink_tool_results(msgs, keep_last=2, max_chars=100) == 8


def test_classify_task():
    assert classify_task("fix the crash in server") == "fix"
    assert classify_task("refactor the backend") == "refactor"
    assert classify_task("explain the architecture") == "explain"
    assert classify_task("hello") == "general"


def test_parse_structured_tool_and_final():
    reg = build_registry()
    calls, final = parse_structured('```json\n{"tool_calls":[{"name":"read_file","arguments":{"path":"a.py"}}]}\n```', reg)
    assert final is None and calls[0].name == "read_file"
    calls, final = parse_structured('{"final": "all done"}', reg)
    assert not calls and final == "all done"
    calls, final = parse_structured("just prose, no json", reg)
    assert not calls and final == "just prose, no json"
    calls, final = parse_structured('{"tool":"rm_rf_everything","arguments":{}}', reg)
    assert calls[0].name == "rm_rf_everything"  # kept so the registry can reject it visibly
    assert "rm_rf_everything" not in reg.names()


def test_registry_has_all_required_tools():
    required = """list_directory find_files read_file read_multiple_files create_file write_file edit_file delete_file
    move_file copy_file create_directory file_diff search_code find_symbol inspect_file run_command run_script
    install_dependency execute_tests build_project start_development_server inspect_process_output git_status git_diff
    git_log git_branch git_show git_checkpoint git_restore_checkpoint inspect_project detect_framework
    detect_dependencies inspect_configuration analyze_architecture inspect_tests generate_project_summary run_linter
    run_type_checker run_unit_tests run_build inspect_test_failures""".split()
    reg = build_registry()
    assert not [t for t in required if t not in reg.names()]
    for schema in reg.schemas():
        assert schema["function"]["parameters"]["type"] == "object"
        assert schema["function"]["parameters"].get("additionalProperties") is False


# ---- pure-python schema/validation fallback -----------------------------------------------
def test_pure_strict_args_validation_and_schema():
    from codepilot.security.validation import _PureStrictArgs, _PureValidationError, _pure_field

    class SampleArgs(_PureStrictArgs):
        path: str = _pure_field(min_length=1, max_length=50, description="Target path")
        count: int = _pure_field(5, ge=1, le=20)
        enabled: bool = False
        tags: list[str] = _pure_field(default_factory=list, max_length=3)
        note: Optional[str] = _pure_field(None, min_length=2)

    obj = SampleArgs.model_validate({"path": "app.py"})
    assert obj.path == "app.py" and obj.count == 5 and obj.enabled is False and obj.tags == [] and obj.note is None
    # default_factory creates distinct lists
    obj2 = SampleArgs.model_validate({"path": "b.py"})
    obj.tags.append("x")
    assert obj2.tags == []

    # required field missing
    with pytest.raises(_PureValidationError):
        SampleArgs.model_validate({})
    # extra field rejected
    with pytest.raises(_PureValidationError):
        SampleArgs.model_validate({"path": "a.py", "extra": 1})
    # strict types
    with pytest.raises(_PureValidationError):
        SampleArgs.model_validate({"path": 123})
    with pytest.raises(_PureValidationError):
        SampleArgs.model_validate({"path": "a.py", "count": True})  # bool must not pass as int
    with pytest.raises(_PureValidationError):
        SampleArgs.model_validate({"path": "a.py", "enabled": "yes"})
    with pytest.raises(_PureValidationError):
        SampleArgs.model_validate({"path": "a.py", "tags": ["ok", 99]})
    # bounds
    with pytest.raises(_PureValidationError):
        SampleArgs.model_validate({"path": ""})
    with pytest.raises(_PureValidationError):
        SampleArgs.model_validate({"path": "a.py", "count": 0})
    with pytest.raises(_PureValidationError):
        SampleArgs.model_validate({"path": "a.py", "count": 21})
    with pytest.raises(_PureValidationError):
        SampleArgs.model_validate({"path": "a.py", "tags": ["a", "b", "c", "d"]})
    with pytest.raises(_PureValidationError):
        SampleArgs.model_validate({"path": "a.py", "note": "x"})

    schema = SampleArgs.model_json_schema()
    assert schema["type"] == "object" and schema["additionalProperties"] is False
    assert schema["required"] == ["path"]
    assert schema["properties"]["count"]["minimum"] == 1 and schema["properties"]["count"]["maximum"] == 20
    assert schema["properties"]["tags"]["maxItems"] == 3
    assert {"type": "null"} in schema["properties"]["note"]["anyOf"]


def test_redacting_log_filter():
    from codepilot.security.secrets import register_secret
    from codepilot.utils.logging import RedactingFilter

    register_secret("super-secret-log-value")
    flt = RedactingFilter()
    rec1 = logging.LogRecord("codepilot", logging.WARNING, __file__, 1, "token hf_abcdefghijklmnopqrstuvwxyz0123", (), None)
    flt.filter(rec1)
    assert "hf_abcdef" not in rec1.getMessage() and "[REDACTED]" in rec1.getMessage()

    rec2 = logging.LogRecord("codepilot", logging.WARNING, __file__, 2, "got %s and %d", ("super-secret-log-value", 42), None)
    flt.filter(rec2)
    assert "super-secret-log-value" not in rec2.getMessage() and "42" in rec2.getMessage()


def test_secret_scanner_script(tmp_path):
    script = Path(__file__).resolve().parents[2] / "scripts" / "check_secrets.py"
    clean_dir = tmp_path / "clean"
    clean_dir.mkdir()
    (clean_dir / "main.py").write_text("print('hello world')\n", encoding="utf-8")
    (clean_dir / ".env.example").write_text("HF_TOKEN=hf_your_token_here\n", encoding="utf-8")
    r_ok = subprocess.run([sys.executable, str(script), "--root", str(clean_dir)], capture_output=True, text=True)
    assert r_ok.returncode == 0, r_ok.stderr

    (clean_dir / ".env").write_text("HF_TOKEN=hf_abcdefghijklmnopqrstuvwxyz0123\n", encoding="utf-8")
    r_env = subprocess.run([sys.executable, str(script), "--root", str(clean_dir)], capture_output=True, text=True)
    assert r_env.returncode == 1 and ".env" in r_env.stderr

    (clean_dir / ".env").unlink()
    (clean_dir / "leaked.py").write_text('TOKEN = "hf_abcdefghijklmnopqrstuvwxyz0123"\n', encoding="utf-8")
    r_tok = subprocess.run([sys.executable, str(script), "--root", str(clean_dir)], capture_output=True, text=True)
    assert r_tok.returncode == 1 and "leaked.py" in r_tok.stderr


def test_hf_classify_error_401_403_and_gated():
    from codepilot.providers.huggingface import classify_error

    gated = classify_error(HttpErr(403, "Access to model meta-llama/Llama-3.1-8B-Instruct is restricted (gated)"))
    assert gated.kind == "auth" and "gated model" in str(gated).lower() and "/model" in str(gated)

    perm = classify_error(HttpErr(403, "This authentication method does not have sufficient permissions"))
    assert perm.kind == "auth" and "preset=inference" in str(perm) and "sufficient permissions" in str(perm)

    auth = classify_error(HttpErr(401, "Invalid user token hf_abcdefghijklmnopqrstuvwxyz0123"))
    assert auth.kind == "auth" and "401" in str(auth) and "hf_abcdef" not in str(auth) and "[REDACTED]" in str(auth)


def test_hf_check_connection_fine_grained_scope(monkeypatch):
    import huggingface_hub

    responses = []

    class StubApi:
        def __init__(self, token=None):
            self.token = token

        def whoami(self):
            return responses.pop(0)

    monkeypatch.setattr(huggingface_hub, "HfApi", StubApi)
    p = HuggingFaceProvider("hf_x_token_value_123456789", "m/x", client=FakeClient([]))

    responses.append({"name": "alice", "auth": {"accessToken": {"role": "fineGrained", "fineGrained": {"global": ["discussion.write"]}}}})
    ok, msg = p.check_connection()
    assert not ok and "Make calls to Inference Providers" in msg and "preset=inference" in msg

    responses.append({"name": "alice", "auth": {"accessToken": {"role": "fineGrained", "fineGrained": {"global": ["inference.serverless.write"]}}}})
    ok, msg = p.check_connection()
    assert ok and "alice" in msg

    responses.append({"name": "alice", "auth": {"accessToken": {"role": "read"}}})
    ok, msg = p.check_connection()
    assert ok and "alice" in msg


def test_hf_list_models_filters_gated_by_default(monkeypatch):
    import huggingface_hub

    seen_calls = []

    class StubApi:
        def __init__(self, token=None):
            self.token = token

        def list_models(self, **kwargs):
            seen_calls.append(kwargs)
            return [SimpleNamespace(id="Qwen/Qwen3-Coder-30B-A3B-Instruct")]

    monkeypatch.setattr(huggingface_hub, "HfApi", StubApi)
    p = HuggingFaceProvider("hf_x_token_value_123456789", "m/x", client=FakeClient([]))

    res_default = p.list_models(limit=10)
    assert res_default[0].id == "Qwen/Qwen3-Coder-30B-A3B-Instruct"
    assert seen_calls[0]["gated"] is False

    p.list_models(limit=10, include_gated=True)
    assert "gated" not in seen_calls[1]


def test_hf_check_model_metadata(monkeypatch):
    import huggingface_hub

    outcomes = []

    class StubApi:
        def __init__(self, token=None):
            self.token = token

        def model_info(self, model_id, expand=None):
            val = outcomes.pop(0)
            if isinstance(val, Exception):
                raise val
            return val

    monkeypatch.setattr(huggingface_hub, "HfApi", StubApi)
    p = HuggingFaceProvider("hf_x_token_value_123456789", "Qwen/Qwen3-Coder-30B-A3B-Instruct", client=FakeClient([]))

    outcomes.append(SimpleNamespace(gated=False, inference_provider_mapping=[SimpleNamespace(provider="together", status="live")]))
    ok, msg = p.check_model()
    assert ok and "together" in msg and "gated" not in msg

    outcomes.append(SimpleNamespace(gated=True, inference_provider_mapping={"novita": {"status": "live"}}))
    ok, msg = p.check_model("meta-llama/Llama-3.1-8B-Instruct")
    assert ok and "novita" in msg and "gated" in msg

    outcomes.append(SimpleNamespace(gated=False, inference_provider_mapping=[]))
    ok, msg = p.check_model()
    assert not ok and "no live Inference Providers" in msg

    outcomes.append(HttpErr(404, "Repository Not Found"))
    ok, msg = p.check_model()
    assert not ok and "not found" in msg.lower()


def test_hf_list_models_search_param(monkeypatch):
    import huggingface_hub

    seen_calls = []

    class StubApi:
        def __init__(self, token=None):
            self.token = token

        def list_models(self, **kwargs):
            seen_calls.append(kwargs)
            return [SimpleNamespace(id="Qwen/Qwen3-Coder-30B-A3B-Instruct")]

    monkeypatch.setattr(huggingface_hub, "HfApi", StubApi)
    p = HuggingFaceProvider("hf_x_token_value_123456789", "m/x", client=FakeClient([]))

    p.list_models(limit=15, search="  qwen  ")
    assert seen_calls[0]["search"] == "qwen" and seen_calls[0]["gated"] is False

    p.list_models(limit=15, search="   ")
    assert "search" not in seen_calls[1]


def test_install_hooks_script(tmp_path):
    script = Path(__file__).resolve().parents[2] / "scripts" / "install_hooks.py"

    no_git = tmp_path / "plain"
    no_git.mkdir()
    r_nogit = subprocess.run([sys.executable, str(script), "--repo", str(no_git)], capture_output=True, text=True)
    assert r_nogit.returncode == 1

    repo = tmp_path / "repo"
    (repo / ".git" / "hooks").mkdir(parents=True)
    r_ok = subprocess.run([sys.executable, str(script), "--repo", str(repo)], capture_output=True, text=True)
    assert r_ok.returncode == 0, r_ok.stderr
    hook = repo / ".git" / "hooks" / "pre-commit"
    assert "scripts/check_secrets.py --staged" in hook.read_text(encoding="utf-8")

    # idempotent re-install
    r_again = subprocess.run([sys.executable, str(script), "--repo", str(repo)], capture_output=True, text=True)
    assert r_again.returncode == 0

    # custom hook is protected unless --force is supplied
    hook.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
    r_block = subprocess.run([sys.executable, str(script), "--repo", str(repo)], capture_output=True, text=True)
    assert r_block.returncode == 1 and "custom" in hook.read_text(encoding="utf-8")

    r_force = subprocess.run([sys.executable, str(script), "--repo", str(repo), "--force"], capture_output=True, text=True)
    assert r_force.returncode == 0 and "scripts/check_secrets.py --staged" in hook.read_text(encoding="utf-8")





