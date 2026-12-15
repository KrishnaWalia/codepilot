"""Unit tests: file tools, editing engine, undo, git checkpoints, context engine."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from codepilot.context.project import detect_project
from codepilot.context.scanner import scan_workspace
from codepilot.context.selector import select_relevant
from codepilot.context.symbols import extract_symbols
from codepilot.security.workspace import WorkspaceGuard

from conftest import reply, tc


def run_tool(rt, tool_name, /, **args):
    return rt.registry.execute(tool_name, json.dumps(args), rt.ctx)


@pytest.fixture
def rt(make_runtime):
    runtime, _, appr = make_runtime([], default_answer="yes")
    runtime.ctx.editor.begin("test")
    return runtime


def test_create_read_edit_write_delete(rt, ws):
    assert run_tool(rt, "create_file", path="src/a.py", content="x = 1\nprint(x)\n").ok
    assert (ws / "src" / "a.py").read_text() == "x = 1\nprint(x)\n"
    assert not run_tool(rt, "create_file", path="src/a.py", content="again").ok   # exists
    assert run_tool(rt, "read_file", path="src/a.py").ok
    r = run_tool(rt, "edit_file", path="src/a.py", old_string="x = 1", new_string="x = 2")
    assert r.ok, r.output
    assert "x = 2" in (ws / "src" / "a.py").read_text()
    assert run_tool(rt, "write_file", path="src/a.py", content="y = 3\n").ok
    assert run_tool(rt, "delete_file", path="src/a.py").ok and not (ws / "src" / "a.py").exists()


def test_edit_requires_unique_match_and_prior_read(rt, ws):
    (ws / "b.txt").write_text("aa\naa\n")
    r = run_tool(rt, "edit_file", path="b.txt", old_string="aa", new_string="bb")
    assert not r.ok and r.kind == "conflict"                       # not read yet
    run_tool(rt, "read_file", path="b.txt")
    r = run_tool(rt, "edit_file", path="b.txt", old_string="aa", new_string="bb")
    assert not r.ok and "matches 2" in r.output
    assert run_tool(rt, "edit_file", path="b.txt", old_string="aa", new_string="bb", replace_all=True).ok
    assert (ws / "b.txt").read_text() == "bb\nbb\n"


def test_conflict_detection_never_overwrites_user_edit(rt, ws):
    (ws / "c.txt").write_text("original\n")
    run_tool(rt, "read_file", path="c.txt")
    (ws / "c.txt").write_text("user changed this\n")               # user edits after the read
    r = run_tool(rt, "write_file", path="c.txt", content="model version\n")
    assert not r.ok and r.kind == "conflict"
    assert (ws / "c.txt").read_text() == "user changed this\n"


def test_crlf_and_utf8_bom_preserved(rt, ws):
    (ws / "w.txt").write_bytes(b"\xef\xbb\xbfone\r\ntwo\r\n")
    run_tool(rt, "read_file", path="w.txt")
    assert run_tool(rt, "edit_file", path="w.txt", old_string="two", new_string="three").ok
    assert (ws / "w.txt").read_bytes() == b"\xef\xbb\xbfone\r\nthree\r\n"


def test_binary_refused(rt, ws):
    (ws / "bin.dat").write_bytes(b"\x00\x01\x02binary")
    assert not run_tool(rt, "read_file", path="bin.dat").ok


def test_move_copy_and_diff(rt, ws):
    (ws / "m.txt").write_text("hello\n")
    assert run_tool(rt, "copy_file", source="m.txt", destination="n.txt").ok
    assert run_tool(rt, "move_file", source="m.txt", destination="o.txt").ok
    assert not (ws / "m.txt").exists() and (ws / "o.txt").exists() and (ws / "n.txt").exists()
    d = run_tool(rt, "file_diff", path="n.txt", new_content="hello\nworld\n")
    assert "+world" in d.output


def test_undo_restores_only_codepilot_changes(rt, ws):
    (ws / "keep.txt").write_text("v1\n")
    (ws / "user.txt").write_text("mine\n")
    run_tool(rt, "read_file", path="keep.txt")
    run_tool(rt, "write_file", path="keep.txt", content="v2\n")
    run_tool(rt, "create_file", path="new.txt", content="n\n")
    (ws / "user.txt").write_text("mine, edited\n")                  # unrelated user change
    rep = rt.ctx.editor.undo()
    assert set(rep.restored) == {"keep.txt", "new.txt"} and rep.complete
    assert (ws / "keep.txt").read_text() == "v1\n" and not (ws / "new.txt").exists()
    assert (ws / "user.txt").read_text() == "mine, edited\n"


def test_undo_skips_files_user_changed_afterwards(rt, ws):
    (ws / "f.txt").write_text("a\n")
    run_tool(rt, "read_file", path="f.txt")
    run_tool(rt, "write_file", path="f.txt", content="b\n")
    (ws / "f.txt").write_text("user work\n")
    rep = rt.ctx.editor.undo()
    assert rep.conflicts == ["f.txt"] and (ws / "f.txt").read_text() == "user work\n"
    rep2 = rt.ctx.editor.undo(force=True)
    assert rep2.restored == ["f.txt"] and (ws / "f.txt").read_text() == "a\n"


def test_search_and_symbols(rt, ws):
    (ws / "pkg").mkdir()
    (ws / "pkg" / "svc.py").write_text("class UserService:\n    def create_user(self):\n        return 1\n\ndef helper():\n    pass\n")
    (ws / "ui.tsx").write_text("export const LoginForm = () => { return null }\nexport function Page() {}\n")
    assert "svc.py:2" in run_tool(rt, "search_code", pattern="create_user").output
    assert "svc.py:1" in run_tool(rt, "find_symbol", name="userservice").output
    assert "LoginForm" in run_tool(rt, "find_symbol", name="login").output
    assert "class UserService" in run_tool(rt, "inspect_file", path="pkg/svc.py").output
    names = [s.name for s in extract_symbols("pkg/svc.py", (ws / "pkg" / "svc.py").read_text())]
    assert "UserService.create_user" in names


def test_list_and_find_hide_sensitive(rt, ws):
    (ws / ".env").write_text("SECRET=1")
    (ws / "a.py").write_text("")
    out = run_tool(rt, "list_directory", path=".").output
    assert "a.py" in out and ".env" not in out.replace("sensitive entries", "")
    assert ".env" not in run_tool(rt, "find_files", pattern="*").output


# ---- git ------------------------------------------------------------------------------------
pytestmark_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _git(ws, *a):
    subprocess.run(["git", "-C", str(ws), *a], check=True, capture_output=True)


@pytestmark_git
def test_git_tools_and_checkpoint_restore(make_runtime, ws):
    _git(ws, "init")
    _git(ws, "config", "user.email", "t@t")
    _git(ws, "config", "user.name", "t")
    (ws / "a.txt").write_text("1\n")
    (ws / "u.txt").write_text("user\n")
    _git(ws, "add", ".")
    _git(ws, "commit", "-m", "init")
    rt, _, _ = make_runtime([], default_answer="yes")
    rt.ctx.editor.begin("pre")
    assert "a.txt" not in run_tool(rt, "git_status").output
    (ws / "u.txt").write_text("user edit (uncommitted)\n")
    cp = run_tool(rt, "git_checkpoint", label="before work")
    assert cp.ok and "refs/codepilot/checkpoints/" in cp.output
    cp_id = cp.output.split()[2]
    run_tool(rt, "read_file", path="a.txt")
    run_tool(rt, "write_file", path="a.txt", content="2\n")
    assert "a.txt" in run_tool(rt, "git_diff").output
    assert "init" in run_tool(rt, "git_log").output
    res = run_tool(rt, "git_restore_checkpoint", checkpoint_id=cp_id)
    assert res.ok, res.output
    assert (ws / "a.txt").read_text() == "1\n"
    assert (ws / "u.txt").read_text() == "user edit (uncommitted)\n"      # unrelated work untouched
    assert not run_tool(rt, "git_show", revision="--output=/tmp/x").ok     # option injection rejected


def test_git_tools_on_non_repo(rt):
    assert not run_tool(rt, "git_status").ok


# ---- context --------------------------------------------------------------------------------
def test_project_detection_nextjs_prisma(ws):
    (ws / "package.json").write_text(json.dumps({
        "dependencies": {"next": "14", "react": "18", "@prisma/client": "5"},
        "devDependencies": {"typescript": "5"}, "scripts": {"dev": "next dev", "build": "next build", "test": "jest"}}))
    (ws / "pnpm-lock.yaml").write_text("")
    (ws / "prisma").mkdir()
    (ws / "prisma" / "schema.prisma").write_text("datasource db { provider = \"postgresql\" }")
    (ws / "app" / "api" / "login").mkdir(parents=True)
    (ws / "app" / "api" / "login" / "route.ts").write_text("export async function POST() {}")
    (ws / "components").mkdir()
    (ws / "components" / "LoginForm.tsx").write_text("export default function LoginForm() {}")
    (ws / ".env").write_text("DATABASE_URL=postgres://u:p@h/db")
    info = detect_project(WorkspaceGuard(ws))
    assert {"Next.js", "React", "Prisma", "TypeScript"} <= set(info.frameworks)
    assert info.package_managers[0] == "pnpm" and "Prisma" in info.database
    assert "/api/login" in info.api_routes and ".env" in info.env_files
    assert info.scripts["build"] == "next build" and "TypeScript" in info.languages
    assert "postgres" not in info.summary()          # .env contents are never read


def test_project_detection_python_fastapi(ws):
    (ws / "requirements.txt").write_text("fastapi\npytest\n")
    (ws / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n@app.get('/health')\ndef h(): return 1\n")
    (ws / "tests").mkdir()
    (ws / "tests" / "test_x.py").write_text("def test_x(): pass\n")
    info = detect_project(WorkspaceGuard(ws))
    assert "FastAPI" in info.frameworks and "main.py" in info.entry_points and "tests" in info.test_dirs
    assert any("/health" in r for r in info.api_routes)


def test_selector_finds_relevant_files_and_follows_imports(ws):
    (ws / "auth").mkdir()
    (ws / "auth" / "login.py").write_text("from .tokens import make_token\ndef login_user(): return make_token()\n")
    (ws / "auth" / "tokens.py").write_text("def make_token(): return 'x'\n")
    (ws / "billing.py").write_text("def invoice(): pass\n")
    guard = WorkspaceGuard(ws)
    sel = select_relevant(guard, scan_workspace(guard), "fix the login user bug")
    paths = [s.path for s in sel]
    assert paths[0] == "auth/login.py" and "auth/tokens.py" in paths and "billing.py" not in paths[:2]


def test_scanner_skips_ignored_and_sensitive(ws):
    (ws / "node_modules" / "x").mkdir(parents=True)
    (ws / "node_modules" / "x" / "i.js").write_text("")
    (ws / "id_rsa").write_text("KEY")
    (ws / "ok.py").write_text("")
    scan = scan_workspace(WorkspaceGuard(ws))
    assert [f.rel for f in scan.files] == ["ok.py"] and scan.sensitive_skipped == 1


def test_project_detection_rust_go_sql_and_scripts(ws):
    (ws / "Cargo.toml").write_text('[package]\nname = "demo"\n[dependencies]\nserde = "1.0"\ntokio = { version = "1", features = ["full"] }\n', encoding="utf-8")
    (ws / "go.mod").write_text("module example.com/app\n\nrequire (\n\tgithub.com/gin-gonic/gin v1.9.1\n)\n", encoding="utf-8")
    (ws / "pyproject.toml").write_text('[project]\nname = "x"\ndependencies = ["httpx>=0.27", "pydantic>=2.0"]\n[project.scripts]\ncli = "x:main"\n', encoding="utf-8")
    (ws / "requirements.txt").write_text("# comment\nrequests==2.32.0\n-r dev.txt\n", encoding="utf-8")
    (ws / "schema.sql").write_text("CREATE TABLE users (id INT);\n", encoding="utf-8")
    (ws / "start.bat").write_text("@echo off\n", encoding="utf-8")

    info = detect_project(WorkspaceGuard(ws))
    assert {"Rust (Cargo)", "Go modules"} <= set(info.frameworks)
    assert set(info.dependencies["Cargo.toml"]) == {"serde", "tokio"}
    assert info.dependencies["go.mod"] == ["github.com/gin-gonic/gin"]
    assert set(info.dependencies["pyproject.toml"]) == {"httpx", "pydantic"}
    assert info.dependencies["requirements.txt"] == ["requests"]
    assert info.scripts["cli"] == "x:main" and info.scripts["start.bat"] == "script file"
    assert any("schema.sql" in d for d in info.database)


def test_edit_near_match_hint(rt, ws):
    (ws / "hint.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    run_tool(rt, "read_file", path="hint.py")
    r = run_tool(rt, "edit_file", path="hint.py", old_string="      return 'hi'", new_string="    return 'bye'")
    assert not r.ok and r.kind == "error" and "line(s): 2" in r.output
    assert (ws / "hint.py").read_text(encoding="utf-8") == "def greet():\n    return 'hi'\n"


