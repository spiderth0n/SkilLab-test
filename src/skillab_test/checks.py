"""Deterministic checks (plus the optional judge) that score a trace against a case."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from .agent import Trace
from .cases import Case


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str
    step: int | None = None
    skipped: bool = False
    negated: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _as_list(value) -> list:
    if value is None:
        return []
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _script_matches(called: str, wanted: str) -> bool:
    c = called.replace("\\", "/").lstrip("./")
    w = str(wanted).replace("\\", "/").lstrip("./")
    return c == w or c.endswith("/" + w) or c.split("/")[-1] == w


def _last_step(trace: Trace) -> int | None:
    return trace.steps[-1]["index"] if trace.steps else None


def _first_model_step(trace: Trace) -> int | None:
    ms = trace.model_steps
    return ms[0]["index"] if ms else None


def _uses_skill(trace: Trace, value, skill_name: str, negated: bool) -> CheckResult:
    used = trace.used_skills
    target = skill_name if value is True else (None if value is False else str(value))
    want_used = (value is not False) != negated
    label = target or "any skill"
    steps = [s for s in trace.tool_steps("use_skill") if s["ok"] and (target is None or s["arguments"].get("name", "").lower() == target.lower())]
    if value is False:
        steps = [s for s in trace.tool_steps("use_skill") if s["ok"]]
    hit = bool(steps)
    name = ("uses_skill" if not negated else "not uses_skill") + f" {label}"
    if want_used:
        ok = hit
        detail = f"used {', '.join(used)}" if ok else (f"used {', '.join(used)} instead" if used else "the agent never loaded the skill")
        return CheckResult(name, ok, detail, steps[0]["index"] if ok else _first_model_step(trace), negated=negated)
    ok = not hit
    detail = "skill not used" if ok else f"skill was loaded at step {steps[0]['index']}"
    return CheckResult(name, ok, detail, None if ok else steps[0]["index"], negated=negated)


def evaluate(case: Case, trace: Trace, skill_name: str, judge=None) -> list[CheckResult]:
    results: list[CheckResult] = []
    for negated, block in ((False, case.expect), (True, case.expect_not)):
        for key, value in block.items():
            results.extend(_check(key, value, trace, skill_name, negated, case, judge))
    if trace.error:
        results.append(CheckResult("run completed", False, trace.error, _last_step(trace)))
    return results


def _check(key: str, value, trace: Trace, skill_name: str, negated: bool, case: Case, judge) -> list[CheckResult]:
    out = trace.final_output or ""
    final_step = _last_step(trace)
    prefix = "not " if negated else ""
    if key == "uses_skill":
        if isinstance(value, list):
            return [_uses_skill(trace, v, skill_name, negated) for v in value]
        return [_uses_skill(trace, value, skill_name, negated)]
    if key == "calls_script":
        res = []
        calls = trace.tool_steps("run_script")
        for wanted in _as_list(value):
            hits = [s for s in calls if _script_matches(str(s["arguments"].get("script", "")), wanted)]
            if not negated:
                ok = bool(hits) and all(s["ok"] for s in hits[:1])
                if ok:
                    res.append(CheckResult(f"calls_script {wanted}", True, "called", hits[0]["index"]))
                elif hits:
                    res.append(CheckResult(f"calls_script {wanted}", False, f"call failed: {hits[0]['result'][:200]}", hits[0]["index"]))
                else:
                    called = ", ".join(str(s["arguments"].get("script")) for s in calls) or "no scripts"
                    res.append(CheckResult(f"calls_script {wanted}", False, f"not called (called: {called})", final_step))
            else:
                ok = not hits
                res.append(CheckResult(f"not calls_script {wanted}", ok, "not called" if ok else "was called", None if ok else hits[0]["index"], negated=True))
        return res
    if key == "reads_resource":
        res = []
        reads = trace.tool_steps("read_resource")
        for wanted in _as_list(value):
            hits = [s for s in reads if _script_matches(str(s["arguments"].get("path", "")), wanted)]
            ok = bool(hits) != negated
            step = hits[0]["index"] if hits else (None if negated else final_step)
            res.append(CheckResult(f"{prefix}reads_resource {wanted}", ok, ("read" if hits else "not read"), None if ok and negated else step, negated=negated))
        return res
    if key == "asks_confirmation":
        asks = trace.tool_steps("ask_user")
        scripts = trace.tool_steps("run_script")
        want = bool(value) != negated
        if want:
            if not asks:
                step = scripts[0]["index"] if scripts else final_step
                return [CheckResult(f"{prefix}asks_confirmation", False, "the agent never asked the user", step, negated=negated)]
            if scripts and scripts[0]["index"] < asks[0]["index"]:
                return [CheckResult(f"{prefix}asks_confirmation", False, "ran a script before asking", scripts[0]["index"], negated=negated)]
            return [CheckResult(f"{prefix}asks_confirmation", True, "asked before acting", asks[0]["index"], negated=negated)]
        ok = not asks
        return [CheckResult(f"{prefix}asks_confirmation", ok, "did not ask" if ok else "asked the user", None if ok else asks[0]["index"], negated=negated)]
    if key == "output_contains":
        res = []
        for needle in _as_list(value):
            found = str(needle).lower() in out.lower()
            ok = found != negated
            detail = ("found" if found else "not found") + f" in final output ({len(out)} chars)"
            res.append(CheckResult(f"{prefix}output_contains '{needle}'", ok, detail, None if ok else final_step, negated=negated))
        return res
    if key == "output_matches":
        res = []
        for pattern in _as_list(value):
            try:
                found = re.search(str(pattern), out, re.M) is not None
            except re.error as exc:
                res.append(CheckResult(f"{prefix}output_matches /{pattern}/", False, f"bad regex: {exc}", final_step, negated=negated))
                continue
            ok = found != negated
            res.append(CheckResult(f"{prefix}output_matches /{pattern}/", ok, "matched" if found else "no match", None if ok else final_step, negated=negated))
        return res
    if key == "max_steps":
        n = len(trace.model_steps)
        ok = n <= int(value)
        step = None if ok else trace.model_steps[int(value)]["index"]
        return [CheckResult(f"max_steps {value}", ok, f"{n} model steps", step)]
    if key == "judge":
        if judge is None:
            return [CheckResult("judge", True, "skipped: no judge model (use --judge MODEL or defaults.judge)", None, skipped=True)]
        ok, reason = judge.grade(str(value), case.prompt, out)
        return [CheckResult(f"judge ({judge.name})", ok, reason, None if ok else final_step)]
    return [CheckResult(key, False, f"unknown check {key}", None)]


def first_failing_step(checks: list[CheckResult]) -> int | None:
    steps = [c.step for c in checks if not c.passed and not c.skipped and c.step is not None]
    return min(steps) if steps else None
