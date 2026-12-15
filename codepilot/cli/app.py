"""Typer application: `codepilot` and its subcommands."""
from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from .. import __version__
from ..config import DEFAULT_MODEL, load_settings, provider_env_var, reset_global, save_global, set_global_key
from ..providers.registry import PROVIDER_PRESETS, PROVIDERS, create_provider
from ..storage import settings as store
from ..storage.sessions import SessionStore
from ..utils.errors import CodePilotError, ProviderError
from ..utils.logging import configure_logging
from .display import Display

configure_logging()

app = typer.Typer(add_completion=False, help="CodePilot - an autonomous AI coding agent for your terminal "
                  "(remote AI inference; no local models).", context_settings={"help_option_names": ["-h", "--help"]})
console = Console()


def _version(value: bool) -> None:
    if value:
        console.print(f"CodePilot {__version__}")
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(False, "--version", "-V", callback=_version, is_eager=True, help="Show version."),
    provider: Optional[str] = typer.Option(None, "--provider", help="AI provider: groq | openrouter | gemini | huggingface | openai-compatible."),
    model: Optional[str] = typer.Option(None, "--model", "-m", help="Model id to use (overrides config)."),
    mode: Optional[str] = typer.Option(None, "--mode", help="Permission mode: safe | developer | custom."),
    workspace: Optional[Path] = typer.Option(None, "--workspace", "-w", help="Project directory (default: cwd)."),
    resume: Optional[str] = typer.Option(None, "--resume", "-r", help="Resume a saved session by id."),
    prompt: Optional[str] = typer.Option(None, "--prompt", "-p", help="Run one task non-interactively and exit."),
    no_history: bool = typer.Option(False, "--no-history", help="Do not persist this session."),
) -> None:
    if ctx.invoked_subcommand is not None:
        ctx.obj = {"model": model, "workspace": workspace, "provider": provider}
        return
    if provider and provider not in PROVIDERS:
        console.print(f"[red]--provider must be one of: {', '.join(PROVIDERS)}[/]")
        raise typer.Exit(2)
    if mode and mode not in ("safe", "developer", "custom"):
        console.print("[red]--mode must be safe, developer or custom[/]")
        raise typer.Exit(2)
    settings = load_settings(workspace or Path.cwd(), provider=provider, model=model, mode=mode,
                             persistence=False if no_history else None)
    if not settings.token:
        env_var = provider_env_var(settings.provider)
        console.print(f"[yellow]No API key configured for provider '{settings.provider}'.[/] "
                      f"Run [bold]codepilot setup[/bold] (or set {env_var}).")
        raise typer.Exit(1)
    from .interface import Interface
    try:
        ui = Interface(settings, Display(console), resume=resume)
    except (ProviderError, KeyError, CodePilotError) as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)
    if prompt:
        ui.run_task(prompt)
        ui.shutdown()
        return
    ui.repl()


@app.command()
def setup() -> None:
    """Configure your remote AI provider, API key, and default model."""
    console.print("[bold cyan]CodePilot setup[/]\n"
                  "CodePilot sends prompts and selected workspace context to a remote API provider.\n"
                  "No model is downloaded or run locally.\n")
    pt = Table(title="Remote AI Providers")
    pt.add_column("#")
    pt.add_column("Provider")
    pt.add_column("Notes")
    for idx, pname in enumerate(PROVIDERS, 1):
        pt.add_row(str(idx), pname, PROVIDER_PRESETS[pname]["note"])
    console.print(pt)
    p_choice = typer.prompt("Pick a provider number or name", default="1").strip()
    if p_choice.isdigit() and 1 <= int(p_choice) <= len(PROVIDERS):
        chosen_provider = PROVIDERS[int(p_choice) - 1]
    elif p_choice in PROVIDER_PRESETS:
        chosen_provider = p_choice
    else:
        console.print(f"[red]Unknown provider '{p_choice}'.[/]")
        raise typer.Exit(2)

    preset = PROVIDER_PRESETS[chosen_provider]
    base_url = str(preset["base_url"])
    if chosen_provider == "openai-compatible":
        from ..providers.openai_compat import validate_remote_base_url
        while True:
            raw_url = typer.prompt("Remote OpenAI-compatible HTTPS base URL (e.g. https://api.example.com/v1)").strip()
            try:
                base_url = validate_remote_base_url(raw_url)
                break
            except ValueError as exc:
                console.print(f"[red]{exc}[/]")

    env_var = str(preset["env_var"])
    if preset["signup_url"]:
        console.print(f"\nGet an API key for [bold]{chosen_provider}[/] at: {preset['signup_url']}\n")
    env_token = os.environ.get(env_var, "").strip()
    if env_token and typer.confirm(f"Use {env_var} from the environment?", default=False):
        token = env_token
    else:
        token = typer.prompt(f"{chosen_provider} API key ({env_var}, input hidden)", hide_input=True).strip()
    if not token:
        console.print("[red]No API key entered.[/]")
        raise typer.Exit(1)

    default_model = str(preset["default_model"] or DEFAULT_MODEL)
    provider_obj = create_provider(chosen_provider, token=token, model=default_model, base_url=base_url)
    ok, msg = provider_obj.check_connection()
    if ok:
        console.print(f"[green]{msg}[/]")
    else:
        console.print(f"[yellow]Could not validate the key right now:[/] {msg}")
        if not typer.confirm("Save it anyway?", default=False):
            raise typer.Exit(1)

    try:
        found = provider_obj.list_models(15)
    except ProviderError:
        found = []
    if found:
        t = Table(title=f"Available models on {chosen_provider}")
        t.add_column("#")
        t.add_column("Model")
        for i, m in enumerate(found, 1):
            t.add_row(str(i), m.id)
        console.print(t)
    suggested = found[0].id if found else default_model
    choice = typer.prompt("Pick a number, or type a model id", default=suggested)
    model = found[int(choice) - 1].id if choice.isdigit() and 1 <= int(choice) <= len(found) else choice.strip()

    path = store.save_secret(env_var, token)
    save_global(provider=chosen_provider, model=model, base_url=base_url if chosen_provider == "openai-compatible" else "")
    console.print(f"[green]Saved.[/] Credential ({env_var}) stored in {path} "
                  "(restrictive permissions where supported). "
                  f"Provider: [bold]{chosen_provider}[/], Model: [bold]{model}[/]\n"
                  "Never commit this file. Run [bold]codepilot[/bold] in a project folder.")


@app.command()
def init(workspace: Optional[Path] = typer.Option(None, "--workspace", "-w")) -> None:
    """Analyze the current project and save its context summary."""
    from ..context.project import project_summary
    from ..security.workspace import WorkspaceGuard
    guard = WorkspaceGuard(workspace or Path.cwd())
    _, summary = project_summary(guard)
    console.print(summary, markup=False, highlight=False)
    out = guard.root / ".codepilot"
    out.mkdir(exist_ok=True)
    (out / "project_summary.md").write_text(summary, encoding="utf-8")
    console.print("[dim]Saved .codepilot/project_summary.md (add .codepilot/ to .gitignore).[/dim]")


@app.command()
def models(
    limit: int = typer.Option(25, "--limit", "-n", help="Maximum number of models to list."),
    search: Optional[str] = typer.Option(None, "--search", "-s", help="Filter models by search query."),
    include_gated: bool = typer.Option(False, "--include-gated", help="Include gated models requiring license approval."),
) -> None:
    """Show the configured model and discoverable hosted models."""
    settings = load_settings(Path.cwd())
    console.print(f"Configured model: [bold]{settings.model}[/]")
    if not settings.token:
        console.print("[yellow]No token; run `codepilot setup` to discover models.[/]")
        raise typer.Exit(1)
    from ..providers.registry import ModelRegistry
    provider = create_provider(settings.provider, token=settings.token, model=settings.model, base_url=settings.base_url)
    try:
        try:
            raw = provider.list_models(limit, include_gated=include_gated, search=search)
        except TypeError:
            raw = provider.list_models(limit)
        found = ModelRegistry(store.data_dir() / "model_capabilities.json").merge(raw)
    except ProviderError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)
    t = Table(title=f"{settings.provider}: text-generation models")
    for col in ("Model", "Tool calling (observed)", "Availability"):
        t.add_column(col)
    for m in found:
        t.add_row(m.id, m.tool_calling, m.availability)
    console.print(t)
    console.print("[dim]Capabilities are only shown once observed in real use; 'unknown' is not a negative.[/dim]")


@app.command()
def config() -> None:
    """Show effective configuration (secrets are never displayed)."""
    s = load_settings(Path.cwd())
    t = Table(title="CodePilot configuration")
    t.add_column("Setting")
    t.add_column("Value")
    for k, v in s.public_dict().items():
        t.add_row(k, str(v))
    console.print(t)
    env_var = provider_env_var(s.provider)
    src = "none"
    for var in ([env_var, "CODEPILOT_API_KEY"] if s.provider == "openai-compatible" else [env_var]):
        if os.environ.get(var):
            src = f"environment ({var})"
            break
        if store.read_saved_secret(var):
            src = f"saved file ({var})"
            break
    console.print(f"Token source: {src}")
    console.print(f"Global config: {store.global_config_path()}\nData dir: {store.data_dir()}\n"
                  f"Project config (allow-listed keys only): {store.project_config_path(Path.cwd())}")


@app.command("config-set")
def config_set(
    key: str = typer.Argument(..., help="Global configuration key (e.g. mode, model, max_iterations)."),
    value: str = typer.Argument(..., help="New value."),
) -> None:
    """Set a persistent global configuration option (cannot modify API tokens)."""
    try:
        coerced = set_global_key(key, value)
    except ValueError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(2)
    console.print(f"[green]Updated {key} = {coerced!r}[/] in {store.global_config_path()}")


@app.command("config-reset")
def config_reset(yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation prompt.")) -> None:
    """Reset global configuration to defaults (keeps your saved HF token)."""
    if not yes and not typer.confirm("Reset global configuration to built-in defaults?", default=False):
        raise typer.Exit()
    removed = reset_global()
    console.print("[green]Global configuration reset to defaults.[/]" if removed else "[dim]Already using defaults.[/dim]")


@app.command()
def doctor(offline: bool = typer.Option(False, "--offline", help="Skip the network check.")) -> None:
    """Check installation, dependencies, configuration and connectivity."""
    rows: list[tuple[str, str, str]] = []

    def add(name: str, ok: bool | None, detail: str) -> None:
        rows.append((name, {True: "[green]OK[/]", False: "[red]FAIL[/]", None: "[yellow]INFO[/]"}[ok], detail))

    add("Python", sys.version_info >= (3, 12), f"{platform.python_version()} on {platform.system()}")
    for mod in ("typer", "rich", "huggingface_hub", "pydantic", "dotenv", "platformdirs"):
        add(f"package {mod}", importlib.util.find_spec(mod) is not None, "")
    from ..security.validation import VALIDATOR_BACKEND
    add(
        "schema validator",
        None,
        "pure-python fallback (pydantic native extension unavailable)"
        if VALIDATOR_BACKEND == "pure-python"
        else VALIDATOR_BACKEND,
    )
    add("git", shutil.which("git") is not None, shutil.which("git") or "not found (Git features disabled)")
    add("ripgrep", None, shutil.which("rg") or "not found (Python search fallback is used)")
    add("docker (optional sandbox)", None, shutil.which("docker") or "not found (optional)")
    local_ai = [m for m in ("torch", "tensorflow", "transformers", "llama_cpp") if importlib.util.find_spec(m)]
    add("local AI libraries", None, ("present in env but unused: " + ", ".join(local_ai)) if local_ai
        else "none installed (all inference is remote)")
    s = load_settings(Path.cwd())
    env_var = provider_env_var(s.provider)
    add("provider", None, s.provider + (f" ({s.base_url})" if s.base_url else ""))
    add(f"{s.provider} API key ({env_var})", bool(s.token), "configured" if s.token else "missing - run `codepilot setup`")
    add("model", None, s.model)
    try:
        store.config_dir()
        store.data_dir()
        add("storage dirs writable", True, str(store.data_dir()))
    except OSError as exc:
        add("storage dirs writable", False, str(exc))
    if s.token and not offline:
        provider_obj = create_provider(s.provider, token=s.token, model=s.model, base_url=s.base_url)
        ok, msg = provider_obj.check_connection()
        add(f"{s.provider} API", ok, msg)
        if ok:
            m_ok, m_msg = provider_obj.check_model()
            add("model availability", m_ok, m_msg)
    t = Table(title="codepilot doctor")
    for col in ("Check", "Status", "Details"):
        t.add_column(col)
    for r in rows:
        t.add_row(*r)
    console.print(t)
    if any("FAIL" in r[1] for r in rows):
        raise typer.Exit(1)


@app.command()
def history(
    limit: int = typer.Option(20, "--limit", "-n"),
    search: Optional[str] = typer.Option(None, "--search", "-s"),
    delete: Optional[str] = typer.Option(None, "--delete", "-d", help="Delete a saved session by id or prefix."),
) -> None:
    """List, search, or delete saved sessions."""
    sessions = SessionStore(store.data_dir() / "sessions.sqlite3")
    try:
        if delete:
            info = sessions.get(delete.strip())
            if info is None:
                console.print(f"[red]Session not found: {delete}[/]")
                raise typer.Exit(1)
            sessions.delete(info.id)
            console.print(f"[green]Deleted session {info.id}[/]")
            return
        if search:
            for sid, role, snip in sessions.search(search):
                console.print(f"[cyan]{sid}[/] {role}: {snip}", highlight=False)
            return
        t = Table(title="Saved sessions")
        for col in ("ID", "Updated", "Msgs", "Workspace", "Title"):
            t.add_column(col)
        import time
        for s in sessions.list(limit):
            t.add_row(s.id, time.strftime("%Y-%m-%d %H:%M", time.localtime(s.updated_at)), str(s.messages), s.workspace, s.title)
        console.print(t)
    finally:
        sessions.close()


@app.command("history-clear")
def history_clear(yes: bool = typer.Option(False, "--yes", "-y")) -> None:
    """Delete all locally saved conversation history."""
    if not yes and not typer.confirm("Delete ALL saved sessions?", default=False):
        raise typer.Exit()
    sessions = SessionStore(store.data_dir() / "sessions.sqlite3")
    console.print(f"Deleted {sessions.clear_all()} session(s).")
