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


# --------------------------------------------------------------------------- golden set

golden_app = typer.Typer(no_args_is_help=True, help="Golden-set evals: rubric-score skills against a real model, keep a baseline, gate new skills.")
app.add_typer(golden_app, name="golden")


def _gen_opts(golden: dict | None, seed, temperature, num_ctx, max_tokens) -> dict:
    from .golden import DEFAULT_GEN

    gen = {**DEFAULT_GEN, **((golden or {}).get("generation") or {})}
    for k, v in (("seed", seed), ("temperature", temperature), ("num_ctx", num_ctx), ("max_tokens", max_tokens)):
        if v is not None:
            gen[k] = v
    return gen


def _print_summary(res: dict) -> None:
    s = res["summary"]
    typer.echo(f"golden score: {s['score']:.1f} / 100   model {res['model'].get('label')}   judge {res['judge'].get('label')}")
    for t, v in s["tiers"].items():
        typer.echo(f"  {t:<13} {v['score']:5.1f}  ({v['skills']} skills)")
    for sid, sc in s["skills"].items():
        typer.echo(f"    {sid:<36} {sc:5.1f}")
    jc = res.get("judge_controls")
    if jc:
        typer.echo(f"  judge negative control: {jc['false_passes']}/{jc['judge_criteria']} false passes")


@golden_app.command("validate")
def golden_validate(golden: str = typer.Option(None, "--golden"), rubrics: str = typer.Option(None, "--rubrics", help="Rubric folder (default: from golden.yaml)"),
                    skill: list[str] = typer.Option(None, "--skill", help="Only these skill ids (each must have a rubric)")) -> None:
    """Check golden.yaml and rubric files; with --skill, check that each named skill has a usable rubric."""
    from .golden import GoldenError, find_skill_dir, load_golden, load_rubric, resolve_golden_path, rubric_path, validate_rubric

    g = load_golden(resolve_golden_path(golden))
    rdir = rubrics or g["_rubrics"]
    ids = list(skill) if skill else [s["id"] for s in g["skills"]]
    bad = 0
    for sid in ids:
        p = rubric_path(rdir, sid)
        if not p.is_file():
            typer.echo(f"FAIL {sid}: no rubric at {p} (scaffold one: skillab-test golden init <skill-folder> --out {p})")
            bad += 1
            continue
        try:
            r = load_rubric(p)
            find_skill_dir(g["_skills_root"], r.skill, r.path)
            probs = validate_rubric(r)
        except GoldenError as exc:
            probs = [str(exc)]
        if r.skill != sid:
            probs.append(f"rubric says skill '{r.skill}', expected '{sid}'")
        typer.echo(("FAIL " if probs else "ok   ") + sid + (": " + "; ".join(probs) if probs else ""))
        bad += bool(probs)
    raise typer.Exit(1 if bad else 0)


@golden_app.command("run")
def golden_run(golden: str = typer.Option(None, "--golden"), model: str = typer.Option(None, "--model", "-m", help="Default: model in golden.yaml"),
               judge: str = typer.Option(None, "--judge", help="Judge model (default: same as --model; 'fake' offline)"),
               skill: list[str] = typer.Option(None, "--skill", help="Only these skill ids (default: the whole golden set)"),
               rubrics: str = typer.Option(None, "--rubrics"), out: str = typer.Option("golden-results.json", "--out"),
               seed: int = typer.Option(None, "--seed"), temperature: float = typer.Option(None, "--temperature"),
               num_ctx: int = typer.Option(None, "--num-ctx"), max_tokens: int = typer.Option(None, "--max-tokens"),
               samples: int = typer.Option(None, "--samples", help="Replies per input (seeds seed, seed+1, ...); scores are means")) -> None:
    """Run skills against the model and score every output with its rubric. Writes the full results JSON."""
    from .golden import find_skill_dir, golden_pairs, load_golden, load_rubric, resolve_golden_path, rubric_path, run_rubrics, stderr_log

    g = load_golden(resolve_golden_path(golden))
    if rubrics:
        g["_rubrics"] = str(Path(rubrics).resolve())
    if skill and any(s not in [x["id"] for x in g["skills"]] for s in skill):
        pairs = []
        for sid in skill:
            r = load_rubric(rubric_path(g["_rubrics"], sid))
            pairs.append((r, find_skill_dir(g["_skills_root"], r.skill, r.path)))
    else:
        pairs = golden_pairs(g, list(skill) if skill else None)
    gen = _gen_opts(g, seed, temperature, num_ctx, max_tokens)
    if samples:
        gen["samples"] = samples
    res = run_rubrics(pairs, model or g.get("model") or "fake", judge, gen, log=stderr_log)
    Path(out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    _print_summary(res)
    typer.echo(f"results: {out}")
    typer.echo(suggestions_block([f"skillab-test golden score {out}", f"skillab-test golden baseline {out}", "skillab-test golden gate --skill <id>"]))


@golden_app.command("score")
def golden_score(results: str = typer.Argument("golden-results.json"), as_json: bool = typer.Option(False, "--json"),
                 rescore: bool = typer.Option(False, "--rescore", help="Re-check deterministic criteria from the stored outputs and rubrics (judge verdicts are kept)"),
                 golden: str = typer.Option(None, "--golden")) -> None:
    """Print the score breakdown of a results file (optionally re-scoring deterministic checks)."""
    from .golden import check, load_golden, load_rubric, resolve_golden_path, rubric_path, summarize

    res = json.loads(Path(results).read_text(encoding="utf-8"))
    if rescore:
        g = load_golden(resolve_golden_path(golden))
        for s in res["skills"]:
            r = load_rubric(rubric_path(g["_rubrics"], s["skill"]))
            crit = {c.id: c for c in r.criteria}
            for e in s["inputs"]:
                smps = e.get("samples") or [e]
                for smp in smps:
                    got = tot = 0.0
                    for c in smp["checks"]:
                        if c["kind"] != "judge" and c["id"] in crit:
                            c["passed"], c["detail"] = check(crit[c["id"]], smp["output"], e["prompt"], None)
                        tot += c["weight"]
                        got += c["weight"] if c["passed"] else 0
                    smp["score"] = round(100 * got / tot, 2) if tot else 0.0
                e["score"] = round(sum(x["score"] for x in smps) / len(smps), 2)
            s["score"] = round(sum(e["score"] for e in s["inputs"]) / len(s["inputs"]), 2)
        res["summary"] = summarize(res["skills"])
    if as_json:
        typer.echo(json.dumps(res["summary"], indent=2))
    else:
        _print_summary(res)


@golden_app.command("baseline")
def golden_baseline(results: str = typer.Argument("golden-results.json"), golden: str = typer.Option(None, "--golden"),
                    out: str = typer.Option(None, "--out", help="Default: the baseline path in golden.yaml")) -> None:
    """Turn a full golden-set results file into baseline.json (score, breakdown, model digest, threshold)."""
    from .golden import load_golden, make_baseline, resolve_golden_path

    g = load_golden(resolve_golden_path(golden))
    res = json.loads(Path(results).read_text(encoding="utf-8"))
    missing = {s["id"] for s in g["skills"]} - set(res["summary"]["skills"])
    if missing:
        typer.echo(f"results are missing golden skills: {sorted(missing)}")
        raise typer.Exit(1)
    b = make_baseline(res, g)
    target = Path(out or g["_baseline"])
    target.write_text(json.dumps(b, indent=2) + "\n", encoding="utf-8")
    typer.echo(f"baseline {b['score']:.1f} / 100, ship threshold {b['threshold']['value']:.1f} ({b['threshold']['rule']}) -> {target}")


@golden_app.command("gate")
def golden_gate(skill: list[str] = typer.Option(..., "--skill", help="Skill id(s) to gate; each needs <rubrics>/<id>.yaml"),
                golden: str = typer.Option(None, "--golden"), baseline: str = typer.Option(None, "--baseline"),
                model: str = typer.Option(None, "--model", "-m", help="Default: the baseline's model"), judge: str = typer.Option(None, "--judge"),
                out: str = typer.Option("golden-gate.json", "--out"), as_json: bool = typer.Option(False, "--json")) -> None:
    """Score new or changed skills and fail (exit 1) unless each meets the baseline's ship threshold."""
    from .golden import GoldenError, find_skill_dir, gate, load_golden, load_rubric, resolve_golden_path, rubric_path, run_rubrics, stderr_log, validate_rubric

    g = load_golden(resolve_golden_path(golden))
    b = json.loads(Path(baseline or g["_baseline"]).read_text(encoding="utf-8"))
    pairs, problems = [], []
    for sid in skill:
        p = rubric_path(g["_rubrics"], sid)
        try:
            r = load_rubric(p)
            probs = validate_rubric(r)
            if probs:
                raise GoldenError("; ".join(probs))
            pairs.append((r, find_skill_dir(g["_skills_root"], r.skill, r.path)))
        except (GoldenError, OSError) as exc:
            problems.append(f"{sid}: {exc if p.is_file() else f'no rubric at {p}'}")
    if problems:
        for pr in problems:
            typer.echo(f"FAIL {pr}")
        raise typer.Exit(1)
    spec = model or g.get("model") or b["model"]["label"]
    res = run_rubrics(pairs, spec, judge, b.get("generation") or g.get("generation"), controls=False, log=stderr_log)
    if res["model"].get("digest") and b["model"].get("digest") and res["model"]["digest"] != b["model"]["digest"]:
        typer.echo(f"warning: model digest {res['model']['digest'][:12]} differs from the baseline's {b['model']['digest'][:12]}")
    verdict = gate(res, b)
    res["gate"] = verdict
    Path(out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    if as_json:
        typer.echo(json.dumps(verdict, indent=2))
    else:
        typer.echo(f"ship threshold {verdict['threshold']:.1f} (baseline {b['score']:.1f}, {b['model'].get('label')})")
        for v in verdict["skills"]:
            typer.echo(("PASS " if v["passed"] else "FAIL ") + f"{v['skill']}: {v['score']:.1f}" + ("" if v["passed"] else "  " + "; ".join(v["reasons"])))
    raise typer.Exit(0 if verdict["passed"] else 1)


@golden_app.command("init")
def golden_init(skill_dir: str = typer.Argument(..., help="Skill folder"), out: str = typer.Option(None, "--out", help="Write here (default: print)")) -> None:
    """Scaffold a rubric for a skill from its skill.yaml and SKILL.md. Review it before relying on it."""
    from .golden import scaffold_rubric

    text = scaffold_rubric(skill_dir)
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(text, encoding="utf-8")
        typer.echo(f"wrote {out}: replace the input with a realistic request and sharpen the criteria")
    else:
        typer.echo(text)


def run() -> None:  # entry point
    try:
        app()
    except BrokenPipeError:  # pragma: no cover
        sys.exit(0)


if __name__ == "__main__":
    run()
