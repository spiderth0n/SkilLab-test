"""Run a skill's cases (and trigger cases) across models and build a result document."""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .agent import run_agent
from .cases import Case, CaseFile, TriggerCase, load_cases
from .checks import evaluate, first_failing_step
from .judge import make_judge
from .providers import model_label, resolve_provider
from .skill import Skill, discover_skills, load_skill

SCHEMA = "skillab-test/result@1"


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _run_id(name: str, now: datetime) -> str:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in name)[:40] or "run"
    return f"{now:%Y%m%dT%H%M%SZ}-{safe}-{secrets.token_hex(2)}"


def _select(cases: list[Case], only) -> list[Case]:
    if not only:
        return cases
    wanted = [str(x).strip() for x in (only.split(",") if isinstance(only, str) else only) if str(x).strip()]
    out = []
    for w in wanted:
        if w.isdigit() and 1 <= int(w) <= len(cases):
            c = cases[int(w) - 1]
        else:
            c = next((c for c in cases if c.id == w), None)
        if c is None:
            raise ValueError(f"no case '{w}' (ids: {', '.join(c.id for c in cases)})")
        if c not in out:
            out.append(c)
    return out


def _expected_skill(t: TriggerCase, skill_name: str | None) -> str | None:
    if t.expect_skill is True:
        return skill_name
    if t.expect_skill in (False, None, "none", "null", ""):
        return None
    return str(t.expect_skill)


def summarize(result: dict) -> dict:
    entries = result.get("cases", []) + result.get("triggers", [])
    total = len(entries)
    passed = sum(1 for e in entries if e["pass_rate"] >= 1.0)
    by_model: dict[str, dict] = {}
    for e in entries:
        m = by_model.setdefault(e["model"], {"entries": 0, "passed": 0, "attempts": 0, "attempts_passed": 0})
        m["entries"] += 1
        m["passed"] += 1 if e["pass_rate"] >= 1.0 else 0
        m["attempts"] += e["runs"]
        m["attempts_passed"] += e["passed"]
    for m in by_model.values():
        m["pass_rate"] = round(m["attempts_passed"] / m["attempts"], 4) if m["attempts"] else 0.0
    attempts = sum(e["runs"] for e in entries)
    ok_attempts = sum(e["passed"] for e in entries)
    return {
        "total": total,
        "passed": passed,
        "failed": total - passed,
        "pass_rate": round(ok_attempts / attempts, 4) if attempts else 0.0,
        "by_model": by_model,
    }


def _trigger_entries(triggers, pool, providers, runs, skill_name, execute) -> list[dict]:
    out = []
    for label, provider in providers.items():
        for t in triggers:
            expected = _expected_skill(t, skill_name)
            attempts = []
            for _ in range(runs):
                trace = run_agent(provider, pool, t.prompt, max_steps=3, execute=execute, stop_on_skill=True)
                selected = trace.used_skills[0] if trace.used_skills else None
                ok = (selected or "").lower() == (expected or "").lower() and not trace.error
                attempts.append({"passed": ok, "selected": selected, "error": trace.error, "trace": trace.to_dict()})
            n_ok = sum(a["passed"] for a in attempts)
            out.append(
                {
                    "id": t.id,
                    "prompt": t.prompt,
                    "model": label,
                    "expected": expected,
                    "runs": runs,
                    "passed": n_ok,
                    "pass_rate": round(n_ok / runs, 4),
                    "attempts": attempts,
                }
            )
    return out


def run_tests(
    skill_path: str | Path,
    *,
    models: list[str] | None = None,
    runs: int | None = None,
    only=None,
    judge: str | None = None,
    execute: bool = True,
    with_skills: list[str | Path] | None = None,
    cases_path: str | Path | None = None,
    include_triggers: bool = True,
    progress: Callable[[str], None] | None = None,
) -> dict:
    """Run every case in a skill's cases.yaml on each model and return a result dict (JSON-serialisable)."""
    skill = load_skill(skill_path)
    cf: CaseFile = load_cases(cases_path or skill.path)
    models = list(models or cf.defaults.get("models") or ["fake"])
    runs = int(runs or cf.defaults.get("runs") or 1)
    judge_spec = judge if judge is not None else cf.defaults.get("judge")
    providers = {model_label(m): resolve_provider(m) for m in models}
    judge_obj = make_judge(judge_spec)
    pool: list[Skill] = [skill]
    for extra in with_skills or []:
        pool += [s for s in discover_skills(extra) if s.name != skill.name]
    cases = _select(cf.cases, only)
    now = _now()
    entries = []
    for label, provider in providers.items():
        for case in cases:
            n = int(case.runs or runs)
            attempts = []
            for i in range(n):
                if progress:
                    progress(f"[{label}] {case.id} ({i + 1}/{n})")
                trace = run_agent(provider, pool, case.prompt, user_reply=case.user_reply, max_steps=case.step_limit, execute=execute)
                checks = evaluate(case, trace, skill.name, judge_obj)
                ok = all(c.passed for c in checks)
                attempts.append(
                    {
                        "passed": ok,
                        "checks": [c.to_dict() for c in checks],
                        "first_failing_step": None if ok else first_failing_step(checks),
                        "trace": trace.to_dict(),
                        "error": trace.error,
                    }
                )
            n_ok = sum(a["passed"] for a in attempts)
            entries.append(
                {
                    "id": case.id,
                    "prompt": case.prompt,
                    "model": label,
                    "runs": n,
                    "passed": n_ok,
                    "pass_rate": round(n_ok / n, 4),
                    "expect": case.expect,
                    "expect_not": case.expect_not,
                    "attempts": attempts,
                }
            )
    triggers = []
    if include_triggers and not only and cf.triggers:
        triggers = _trigger_entries(cf.triggers, pool, providers, runs, skill.name, execute)
    result = {
        "schema": SCHEMA,
        "tool_version": __version__,
        "kind": "cases",
        "run_id": _run_id(skill.name, now),
        "created_at": now.isoformat().replace("+00:00", "Z"),
        "created_ns": time.time_ns(),
        "skill": {**skill.summary(), "cases_file": str(cf.path.as_posix()) if cf.path else None},
        "pool": [s.name for s in pool],
        "models": list(providers),
        "judge": getattr(judge_obj, "name", None),
        "executed_scripts": execute,
        "cases": entries,
        "triggers": triggers,
    }
    result["summary"] = summarize(result)
    return result


def run_trigger_tests(
    skills_root: str | Path,
    cases_path: str | Path | None = None,
    *,
    models: list[str] | None = None,
    runs: int | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict:
    """Give the agent every skill under skills_root and check which one (or none) it picks for each prompt."""
    root = Path(skills_root)
    pool = discover_skills(root)
    if not pool:
        raise ValueError(f"no skills found under {root}")
    cf = load_cases(cases_path or (root / "triggers.yaml"))
    if not cf.triggers:
        raise ValueError(f"{cf.path} has no 'triggers' list")
    models = list(models or cf.defaults.get("models") or ["fake"])
    runs = int(runs or cf.defaults.get("runs") or 1)
    providers = {model_label(m): resolve_provider(m) for m in models}
    if progress:
        progress(f"trigger testing {len(cf.triggers)} prompts against {len(pool)} skills")
    now = _now()
    entries = _trigger_entries(cf.triggers, pool, providers, runs, None, False)
    result = {
        "schema": SCHEMA,
        "tool_version": __version__,
        "kind": "trigger",
        "run_id": _run_id("trigger-" + root.resolve().name, now),
        "created_at": now.isoformat().replace("+00:00", "Z"),
        "created_ns": time.time_ns(),
        "skill": {"name": root.resolve().name, "description": "trigger test", "path": root.as_posix(), "files": [], "cases_file": str(cf.path.as_posix())},
        "pool": [s.name for s in pool],
        "skills": [{"name": s.name, "description": s.description} for s in pool],
        "models": list(providers),
        "judge": None,
        "executed_scripts": False,
        "cases": [],
        "triggers": entries,
    }
    result["summary"] = summarize(result)
    return result


def failing_entries(result: dict) -> list[dict]:
    return [e for e in result.get("cases", []) + result.get("triggers", []) if e["pass_rate"] < 1.0]
