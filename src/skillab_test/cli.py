"""skillab-test command line (Typer)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import typer

from . import __version__
from .render import render, suggestions_block
from .service import Service

app = typer.Typer(add_completion=False, no_args_is_help=True, help="SkilLab-test: a test bench for AI agent skills (SKILL.md folders).")
STATE: dict = {"home": None}


def _svc() -> Service:
    return Service(home=STATE["home"])


def _out(env: dict, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(env, indent=2))
    else:
        typer.echo(render(env))


def _version(value: bool) -> None:
    if value:
        typer.echo(f"skillab-test {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    home: str = typer.Option(None, "--home", help="Where runs and baselines are stored (default: ./.skillab or $SKILLAB_HOME)"),
    version: bool = typer.Option(False, "--version", callback=_version, is_eager=True, help="Show the version"),
) -> None:
    STATE["home"] = home


@app.command()
def test(
    skill: str = typer.Argument(..., help="Skill folder (with SKILL.md and cases.yaml) or skill name"),
    model: list[str] = typer.Option(None, "--model", "-m", help="fake, grok, claude, gpt, ollama, or provider:model. Repeatable."),
    runs: int = typer.Option(None, "--runs", "-n", help="Attempts per case (pass rate = passed/runs)"),
    only: str = typer.Option(None, "--only", help="Comma-separated case ids or 1-based numbers"),
    failed: bool = typer.Option(False, "--failed", help="Rerun only the cases that failed in the last run"),
    judge: str = typer.Option(None, "--judge", help="Judge model for 'judge' checks (fake or a provider)"),
    no_exec: bool = typer.Option(False, "--no-exec", help="Do not execute skill scripts (record the calls only)"),
    with_skills: list[str] = typer.Option(None, "--with", help="Extra skills (folders) to offer as distractors"),
    baseline: str = typer.Option(None, "--baseline", help="Baseline JSON to compare with, or 'auto' for the saved one"),
    fail_on: str = typer.Option("any", "--fail-on", help="Exit 1 on: any (failing case), regression (vs baseline), never"),
    min_pass_rate: float = typer.Option(None, "--min-pass-rate", help="Exit 1 if the overall pass rate is below this (0-1)"),
    junit: str = typer.Option(None, "--junit", help="Write JUnit XML here"),
    json_out: str = typer.Option(None, "--json-out", help="Write the full result JSON (with traces) here"),
    report: str = typer.Option(None, "--report", help="Write the HTML dashboard to this folder"),
    save_baseline: bool = typer.Option(False, "--save-baseline", help="Also save this run as the skill's baseline"),
    as_json: bool = typer.Option(False, "--json", help="Print the JSON envelope instead of text"),
) -> None:
    """Run a skill's cases on one or more models and score them."""
    svc = _svc()
    if fail_on not in ("any", "regression", "never"):
        typer.echo("--fail-on must be any, regression or never", err=True)
        raise typer.Exit(2)
    progress = None if as_json else (lambda m: typer.echo("  ... " + m, err=True))
    env = svc.test(skill, models=model or None, runs=runs, only=only, judge=judge, execute=not no_exec, with_skills=with_skills or None,
                   baseline=baseline, failed_only=failed, junit=junit, full=True, progress=progress)
    result = env["data"].pop("result", None) if env["ok"] else None
    if result is not None:
        if json_out:
            from .report import write_json

            env["data"]["json"] = write_json(result, json_out).as_posix()
        if report:
            from .report import write_report

            diffs = [env["data"]["diff"]] if env["data"].get("diff") else []
            env["data"]["report"] = write_report([result], report, diffs).as_posix()
        if save_baseline:
            env["data"]["baseline"] = svc.save_baseline("latest")["data"]["saved_to"]
    _out(env, as_json)
    if not env["ok"]:
        raise typer.Exit(2)
    s = env["data"]["summary"]
    failing = s["failed"] > 0
    if min_pass_rate is not None:
        failing = s["pass_rate"] < min_pass_rate
    if fail_on == "regression":
        if "diff" not in env["data"]:
            typer.echo("--fail-on regression needs a baseline (--baseline PATH or a saved one with --baseline auto)", err=True)
            raise typer.Exit(2)
        failing = env["data"]["diff"]["summary"]["regression"] or (min_pass_rate is not None and s["pass_rate"] < min_pass_rate)
    if fail_on != "never" and failing:
        raise typer.Exit(1)


@app.command()
def trigger(
    skills: str = typer.Argument(".", help="Folder containing several skills"),
    cases: str = typer.Option(None, "--cases", help="triggers.yaml (default: <skills>/triggers.yaml)"),
    model: list[str] = typer.Option(None, "--model", "-m"),
    runs: int = typer.Option(None, "--runs", "-n"),
    junit: str = typer.Option(None, "--junit"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Check that the agent picks the right skill (or none) for each prompt."""
    env = _svc().trigger(skills, cases, models=model or None, runs=runs, full=bool(junit))
    if junit and env["ok"]:
        from .report import write_junit

        env["data"]["junit"] = write_junit(env["data"].pop("result"), junit).as_posix()
    _out(env, as_json)
    if not env["ok"]:
        raise typer.Exit(2)
    if env["data"]["summary"]["failed"]:
        raise typer.Exit(1)


@app.command()
def lint(skill: str = typer.Argument(...), as_json: bool = typer.Option(False, "--json")) -> None:
    """Static checks for a skill (description quality, missing scripts, missing cases.yaml)."""
    env = _svc().lint(skill)
    _out(env, as_json)
    if not env["ok"]:
        raise typer.Exit(2)


@app.command()
def init(
    path: str = typer.Argument("my-skill", help="Folder to create"),
    name: str = typer.Option(None, "--name"),
    description: str = typer.Option(None, "--description"),
    template: str = typer.Option(None, "--template", help="basic, script or destructive"),
    yes: bool = typer.Option(False, "--yes", "-y", help="No questions; use flags and defaults"),
) -> None:
    """Create a skill folder with SKILL.md and cases.yaml (interactive wizard with numbered choices)."""
    from .prompts import init_skill, wizard

    target = Path(path)
    try:
        if yes or (name and description and template):
            n = name or target.name
            files = init_skill(
                target, n, description or f"Helps with {n.replace('-', ' ')}. Use when the user asks about {n.replace('-', ' ')}.",
                template or "basic", f"Please use {n.replace('-', ' ')} on my file", "What's the weather like today?",
            )
            info = {"files": [p.as_posix() for p in files]}
        else:
            info = wizard(target)
    except (FileExistsError, ValueError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(2) from exc
    typer.echo("created:\n" + "\n".join(f"  {f}" for f in info["files"]))
    typer.echo(suggestions_block([f"test {target.as_posix()}", f"lint {target.as_posix()}", "edit cases.yaml to add your own cases"]))


@app.command()
def results(limit: int = typer.Option(20, "--limit"), skill: str = typer.Option(None, "--skill"), as_json: bool = typer.Option(False, "--json")) -> None:
    """List saved runs."""
    _out(_svc().results(limit, skill), as_json)


@app.command()
def show(run: str = typer.Argument("latest"), full: bool = typer.Option(False, "--full"), as_json: bool = typer.Option(False, "--json")) -> None:
    """Show one saved run."""
    env = _svc().get_result(run, full=full)
    _out(env, as_json or full)
    if not env["ok"]:
        raise typer.Exit(2)


@app.command()
def explain(case: str = typer.Argument(None, help="Case id or 1-based number (default: first failing)"), run: str = typer.Option("latest", "--run"),
            as_json: bool = typer.Option(False, "--json")) -> None:
    """Explain why a case failed: failing step, trace and advice."""
    env = _svc().explain(run, case)
    _out(env, as_json)
    if not env["ok"]:
        raise typer.Exit(2)


@app.command()
def baseline(run: str = typer.Argument("latest"), out: str = typer.Option(None, "--out", help="Where to write it (default: <home>/baselines/<skill>.json)"),
             as_json: bool = typer.Option(False, "--json")) -> None:
    """Save a run as the baseline for its skill."""
    env = _svc().save_baseline(run, out)
    _out(env, as_json)
    if not env["ok"]:
        raise typer.Exit(2)


@app.command()
def compare(current: str = typer.Argument("latest"), against: str = typer.Option(None, "--baseline", help="Baseline JSON or run id (default: saved baseline)"),
            tolerance: float = typer.Option(0.0, "--tolerance"), as_json: bool = typer.Option(False, "--json")) -> None:
    """Compare a run with a baseline. Exit 1 on regression."""
    env = _svc().compare(current, against, tolerance)
    _out(env, as_json)
    if not env["ok"]:
        raise typer.Exit(2)
    if env["data"]["summary"]["regression"]:
        raise typer.Exit(1)


@app.command()
def report(runs: list[str] = typer.Argument(None, help="Run ids (default: the 20 newest)"), out: str = typer.Option("skillab-report", "--out")) -> None:
    """Write the static HTML dashboard (PWA)."""
    env = _svc().report(runs or None, out)
    _out(env, False)
    if not env["ok"]:
        raise typer.Exit(2)


@app.command()
def suggest(run: str = typer.Argument("latest"), as_json: bool = typer.Option(False, "--json")) -> None:
    """Next options for the latest run."""
    _out(_svc().suggest(run), as_json)


@app.command()
def skills(as_json: bool = typer.Option(False, "--json")) -> None:
    """List skills found in ., ./skills and ./examples."""
    _out(_svc().list_skills(), as_json)


@app.command()
def chat(once: str = typer.Option(None, "--once", help="Handle one message and exit (scriptable)")) -> None:
    """Conversational mode: 'test my pdf skill on grok and claude', 'why did case 3 fail?'..."""
    from .chat import HELP, ChatSession

    session = ChatSession(_svc())
    if once:
        typer.echo(session.handle(once).text)
        return
    typer.echo("SkilLab-test chat. " + HELP.splitlines()[0] + " Type 'help' for examples, 'quit' to leave.")
    typer.echo(suggestions_block(session.suggestions))
    while True:
        try:
            msg = input("\nyou> ")
        except (EOFError, KeyboardInterrupt):
            typer.echo("")
            break
        reply = session.handle(msg)
        typer.echo(reply.text)
        if reply.intent == "quit":
            break


@app.command()
def serve(host: str = typer.Option("127.0.0.1", "--host"), port: int = typer.Option(8787, "--port"), root: str = typer.Option(None, "--root")) -> None:
    """Local HTTP/JSON API (OpenAPI at /openapi.json) and the dashboard at /dashboard/."""
    from .api import make_server

    srv = make_server(Service(home=STATE["home"], root=root), host, port)
    typer.echo(f"SkilLab-test API on http://{host}:{port}  (dashboard /dashboard/, spec /openapi.json)")
    if host not in ("127.0.0.1", "localhost", "::1"):
        typer.echo("warning: listening beyond localhost; set SKILLAB_API_TOKEN to require a bearer token", err=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


@app.command()
def mcp(http: int = typer.Option(None, "--http", help="Serve Streamable HTTP on this port instead of stdio"), host: str = typer.Option("127.0.0.1", "--host"),
        root: str = typer.Option(None, "--root")) -> None:
    """MCP server (stdio by default) exposing run_tests, list_results and more."""
    from .mcp_server import main as mcp_main

    args = ["--host", host] + (["--http", str(http)] if http else []) + (["--root", root] if root else [])
    mcp_main(args)


@app.command()
def demo(examples: str = typer.Option("examples", "--examples"), out: str = typer.Option("skillab-demo", "--out")) -> None:
    """Offline demo: test the example skills with the fake model and build the dashboard."""
    from .demo import build_demo

    info = build_demo(examples, out)
    typer.echo(f"demo dashboard: {info['index']} ({info['runs']} runs)")
    if info["story"]:
        st = info["story"]
        typer.echo(f"{st['skill']}: pass rate {st['before'] * 100:.0f}% -> {st['after'] * 100:.0f}% after tightening the description to:\n  {st['new_description']}")
    typer.echo(suggestions_block([f"open {info['index']}", "skillab-test chat", "skillab-test test examples/pdf-helper"]))


def run() -> None:  # entry point
    try:
        app()
    except BrokenPipeError:  # pragma: no cover
        sys.exit(0)


if __name__ == "__main__":
    run()
