"""One core behind every interface. The CLI, Python library users, the HTTP API, the MCP server and chat
all call Service methods, and every method returns the same envelope:

    {"ok": bool, "action": str, "data": {...}, "suggestions": [str, ...], "error": str | None}
"""

from __future__ import annotations

from pathlib import Path

from . import baseline as bl
from . import store
from . import suggestions as sg
from .cases import CaseError
from .providers import ProviderError
from .report import write_junit, write_report
from .runner import failing_entries, run_tests, run_trigger_tests
from .skill import SkillError, discover_skills, lint_skill, load_skill

USER_ERRORS = (SkillError, CaseError, ProviderError, FileNotFoundError, ValueError)


def envelope(action: str, data=None, suggestions=None, ok: bool = True, error: str | None = None) -> dict:
    return {"ok": ok, "action": action, "data": data if data is not None else {}, "suggestions": list(suggestions or []), "error": error}


def brief_entry(e: dict) -> dict:
    kind = "trigger" if "expected" in e else "case"
    out = {
        "id": e["id"],
        "kind": kind,
        "model": e["model"],
        "prompt": e["prompt"],
        "runs": e["runs"],
        "passed": e["passed"],
        "pass_rate": e["pass_rate"],
        "status": "pass" if e["pass_rate"] >= 1.0 else ("flaky" if e["passed"] else "fail"),
    }
    bad = next((a for a in e["attempts"] if not a["passed"]), None)
    if kind == "trigger":
        out["expected"] = e["expected"]
        out["selected"] = [a.get("selected") for a in e["attempts"]]
    if bad is not None:
        out["first_failing_step"] = bad.get("first_failing_step")
        out["failed_checks"] = [f"{c['name']}: {c['detail']}" for c in bad.get("checks", []) if not c["passed"] and not c.get("skipped")]
        if kind == "trigger":
            out["failed_checks"] = [f"expected {e['expected'] or 'no skill'}, agent picked {bad.get('selected') or 'no skill'}"]
        if bad.get("error"):
            out["error"] = bad["error"]
    return out


def brief_result(result: dict) -> dict:
    return {
        "run_id": result["run_id"],
        "kind": result["kind"],
        "skill": result["skill"]["name"],
        "models": result["models"],
        "created_at": result["created_at"],
        "summary": result["summary"],
        "entries": [brief_entry(e) for e in result.get("cases", []) + result.get("triggers", [])],
    }


def _advice(entry: dict, failed: list[dict], result: dict, attempt: dict | None = None) -> str:
    names = " ".join(c["name"] for c in failed)
    if attempt is not None and "expected" not in entry and sg._skill_missed({**entry, "attempts": [attempt]}, result["skill"]["name"]):
        names = "uses_skill " + names
    if "expected" in entry:
        return (
            "The agent picked the wrong skill (or none). Agents choose from the name and description only, so make the "
            "description name what users actually say, and add negative trigger cases for look-alike prompts."
        )
    if "uses_skill" in names and "not uses_skill" not in names:
        hint = sg.description_hint(result)
        return "The agent never loaded the skill, so its description did not match the prompt." + (f" Try: {hint}" if hint else "")
    if "not uses_skill" in names:
        return "The skill fired on a prompt it should ignore. Narrow the description (say when NOT to use it)."
    if "calls_script" in names:
        return "Name the script explicitly in the instructions (e.g. 'Run scripts/x.py <file>') and say when to run it."
    if "asks_confirmation" in names:
        return "Add an explicit rule such as 'Always ask the user to confirm before deleting anything', near the top."
    if "output" in names:
        return "The final answer missed required content. Say exactly what the answer must include, or add an 'Example output' section."
    if "judge" in names:
        return "The judge was not satisfied; read its reason and make the expected answer explicit in the instructions."
    if "run completed" in names:
        return "The run did not finish (provider error or step limit). Check API keys, the model name, or raise step_limit."
    return "Read the trace around the failing step."


class Service:
    def __init__(self, home: str | Path | None = None, root: str | Path | None = None):
        self.home = Path(home) if home else store.home()
        self.root = Path(root) if root else Path.cwd()
        self.last_result: dict | None = None
        self._chat_sessions: dict = {}

    # ------------------------------------------------------------------ helpers
    def known_skills(self) -> list:
        seen, out = set(), []
        for base in (self.root, self.root / "skills", self.root / "examples"):
            try:
                found = discover_skills(base)
            except SkillError:
                continue
            for s in found:
                key = s.path.resolve()
                if key not in seen:
                    seen.add(key)
                    out.append(s)
        return out

    def find_skill(self, ref: str | Path) -> Path:
        p = Path(ref).expanduser()
        if not p.is_absolute():
            p = self.root / p
        if (p / "SKILL.md").is_file() or (p.is_file() and p.name.upper() == "SKILL.MD"):
            return p
        name = str(ref).strip().lower()
        skills = self.known_skills()
        for s in skills:
            if s.name.lower() == name:
                return s.path
        partial = [s for s in skills if name and (name in s.name.lower() or s.name.lower() in name)]
        if len(partial) == 1:
            return partial[0].path
        names = ", ".join(s.name for s in skills) or "none found"
        raise SkillError(f"cannot find skill '{ref}' (known: {names})")

    def _has_baseline(self, skill_name: str) -> bool:
        return bl.default_baseline_path(skill_name, self.home).is_file()

    def _load(self, ref: str = "latest") -> dict:
        if ref in ("latest", "last") and self.last_result is not None:
            return self.last_result
        return store.load_result(ref, self.home)

    # ------------------------------------------------------------------ actions
    def test(
        self,
        skill: str,
        models: list[str] | None = None,
        runs: int | None = None,
        only=None,
        judge: str | None = None,
        execute: bool = True,
        with_skills: list[str] | None = None,
        baseline: str | None = None,
        failed_only: bool = False,
        save: bool = True,
        junit: str | None = None,
        full: bool = False,
        progress=None,
    ) -> dict:
        try:
            path = self.find_skill(skill)
            name = load_skill(path).name
            if failed_only:
                prev = store.load_result("latest", self.home, skill=name)
                only = [e["id"] for e in failing_entries(prev) if "expected" not in e] or None
                if not only:
                    return envelope("test", {"message": "the last run had no failing cases"}, sg.for_result(prev, self._has_baseline(name)))
            result = run_tests(path, models=models, runs=runs, only=only, judge=judge, execute=execute, with_skills=with_skills, progress=progress)
        except USER_ERRORS as exc:
            return envelope("test", ok=False, error=str(exc), suggestions=["list skills", "create a skill: skillab-test init my-skill", "help"])
        self.last_result = result
        data = brief_result(result)
        result["suggestions"] = sg.for_result(result, baseline_exists=self._has_baseline(name))
        if save:
            data["saved_to"] = store.save_result(result, self.home).as_posix()
        if junit:
            data["junit"] = write_junit(result, junit).as_posix()
        bpath = Path(baseline) if baseline and baseline != "auto" else bl.default_baseline_path(name, self.home)
        if baseline and bpath.is_file():
            diff = bl.compare(result, bl.load_baseline(bpath))
            data["diff"] = diff
        elif baseline and baseline != "auto":
            return envelope("test", data, ok=False, error=f"baseline not found: {bpath}", suggestions=["save this run as baseline"])
        if full:
            data["result"] = result
        sugg = sg.for_result(result, baseline_exists=bpath.is_file())
        if data.get("diff", {}).get("summary", {}).get("regression"):
            sugg = sg.for_compare(data["diff"]) + sugg
        return envelope("test", data, list(dict.fromkeys(sugg))[: sg.MAX])

    def trigger(self, skills: str = ".", cases: str | None = None, models: list[str] | None = None, runs: int | None = None, save: bool = True, full: bool = False) -> dict:
        try:
            root = Path(skills)
            if not root.is_absolute():
                root = self.root / root
            result = run_trigger_tests(root, cases, models=models, runs=runs)
        except USER_ERRORS as exc:
            return envelope("trigger", ok=False, error=str(exc), suggestions=["write a triggers.yaml (see README)", "help"])
        self.last_result = result
        data = brief_result(result)
        result["suggestions"] = sg.for_result(result, self._has_baseline(result["skill"]["name"]))
        if save:
            data["saved_to"] = store.save_result(result, self.home).as_posix()
        if full:
            data["result"] = result
        return envelope("trigger", data, sg.for_result(result, self._has_baseline(result["skill"]["name"])))

    def results(self, limit: int = 20, skill: str | None = None) -> dict:
        runs = store.list_results(self.home, limit=limit, skill=skill)
        return envelope("results", {"runs": runs, "home": self.home.as_posix()}, sg.for_list(runs))

    def get_result(self, ref: str = "latest", full: bool = False) -> dict:
        try:
            result = self._load(ref)
        except (FileNotFoundError, ValueError) as exc:
            return envelope("result", ok=False, error=str(exc), suggestions=sg.for_list([]))
        data = result if full else brief_result(result)
        return envelope("result", data, sg.for_result(result, self._has_baseline(result["skill"]["name"])))

    def explain(self, ref: str = "latest", case: str | int | None = None) -> dict:
        try:
            result = self._load(ref)
        except (FileNotFoundError, ValueError) as exc:
            return envelope("explain", ok=False, error=str(exc), suggestions=sg.for_list([]))
        entries = result.get("cases", []) + result.get("triggers", [])
        ids = list(dict.fromkeys(e["id"] for e in entries))
        target = None
        if case is None or str(case).strip() == "":
            target = next((e for e in entries if e["pass_rate"] < 1.0), None)
            if target is None:
                return envelope("explain", {"message": "every case passed in this run"}, sg.for_result(result, self._has_baseline(result["skill"]["name"])))
        else:
            c = str(case).strip().lstrip("#")
            cid = ids[int(c) - 1] if c.isdigit() and 1 <= int(c) <= len(ids) else c
            matches = [e for e in entries if e["id"] == cid] or [e for e in entries if cid.lower() in e["id"].lower()]
            if not matches:
                return envelope("explain", ok=False, error=f"no case '{case}' in run {result['run_id']} (cases: {', '.join(ids)})", suggestions=[f"explain case {ids[0]}"] if ids else [])
            target = next((e for e in matches if e["pass_rate"] < 1.0), matches[0])
        attempt = next((a for a in target["attempts"] if not a["passed"]), target["attempts"][0])
        failed = [c for c in attempt.get("checks", []) if not c["passed"] and not c.get("skipped")]
        steps = attempt["trace"]["steps"]
        outline = []
        for s in steps:
            if s["type"] == "model":
                calls = ", ".join(tc["name"] + "(" + ", ".join(f"{k}={v!r}" for k, v in tc["arguments"].items()) + ")" for tc in s["tool_calls"])
                outline.append(f"#{s['index']} model: " + (calls or ("answer: " + s["text"][:160].replace("\n", " "))))
            else:
                outline.append(f"#{s['index']} tool {s['tool']}: " + ("ok" if s["ok"] else "error") + " - " + s["result"][:120].replace("\n", " "))
        data = {
            "run_id": result["run_id"],
            "id": target["id"],
            "kind": "trigger" if "expected" in target else "case",
            "model": target["model"],
            "prompt": target["prompt"],
            "status": brief_entry(target)["status"],
            "pass_rate": target["pass_rate"],
            "first_failing_step": attempt.get("first_failing_step"),
            "failed_checks": [f"step {c['step']}: {c['name']} - {c['detail']}" for c in failed],
            "trace_outline": outline,
            "final_output": attempt["trace"].get("final_output", ""),
            "advice": _advice(target, failed, result, attempt) if target["pass_rate"] < 1.0 else "This case passed.",
        }
        if "expected" in target:
            data["expected"] = target["expected"]
            data["selected"] = attempt.get("selected")
            data["failed_checks"] = [f"expected {target['expected'] or 'no skill'}, agent picked {attempt.get('selected') or 'no skill'}"] if target["pass_rate"] < 1.0 else []
        sugg = []
        hint = sg.description_hint(result)
        if hint and target["pass_rate"] < 1.0:
            sugg.append(f"tighten description: {hint}")
        sugg += [i for i in sg.for_result(result, self._has_baseline(result["skill"]["name"])) if not i.startswith("explain case " + target["id"])]
        return envelope("explain", data, list(dict.fromkeys(sugg))[: sg.MAX])

    def save_baseline(self, ref: str = "latest", path: str | None = None) -> dict:
        try:
            result = self._load(ref)
        except (FileNotFoundError, ValueError) as exc:
            return envelope("baseline", ok=False, error=str(exc), suggestions=sg.for_list([]))
        target = Path(path) if path else bl.default_baseline_path(result["skill"]["name"], self.home)
        bl.save_baseline(result, target)
        return envelope(
            "baseline",
            {"saved_to": target.as_posix(), "run_id": result["run_id"], "pass_rate": result["summary"]["pass_rate"]},
            ["edit the skill, then test again and compare with baseline", "open the report"],
        )

    def compare(self, current: str = "latest", baseline: str | None = None, tolerance: float = 0.0) -> dict:
        try:
            cur = self._load(current)
            if baseline and Path(baseline).suffix == ".json" and Path(baseline).is_file():
                base = bl.load_baseline(baseline)
            elif baseline:
                base = store.load_result(baseline, self.home)
            else:
                p = bl.default_baseline_path(cur["skill"]["name"], self.home)
                if not p.is_file():
                    return envelope("compare", ok=False, error=f"no baseline for {cur['skill']['name']} yet ({p.as_posix()})", suggestions=["save this run as baseline"])
                base = bl.load_baseline(p)
        except (FileNotFoundError, ValueError) as exc:
            return envelope("compare", ok=False, error=str(exc), suggestions=sg.for_list([]))
        diff = bl.compare(cur, base, tolerance)
        return envelope("compare", diff, sg.for_compare(diff))

    def report(self, refs: list[str] | None = None, out: str = "skillab-report", baseline: str | None = None) -> dict:
        try:
            if refs:
                runs = [self._load(r) for r in refs]
            else:
                briefs = store.list_results(self.home, limit=20)
                runs = [store.load_result(b["path"]) for b in briefs]
                if not runs and self.last_result:
                    runs = [self.last_result]
            if not runs:
                raise FileNotFoundError("no runs to report; test a skill first")
            diffs = []
            for r in runs[:1] if baseline is None else runs:
                p = Path(baseline) if baseline else bl.default_baseline_path(r["skill"]["name"], self.home)
                if p.is_file():
                    diffs.append(bl.compare(r, bl.load_baseline(p)))
        except (FileNotFoundError, ValueError) as exc:
            return envelope("report", ok=False, error=str(exc), suggestions=sg.for_list([]))
        index = write_report(runs, out, diffs)
        return envelope("report", {"index": index.as_posix(), "runs": len(runs)}, [f"open {index.as_posix()} in a browser", "serve it: skillab-test serve"])

    def lint(self, skill: str) -> dict:
        try:
            path = self.find_skill(skill)
            s = load_skill(path)
        except USER_ERRORS as exc:
            return envelope("lint", ok=False, error=str(exc), suggestions=["create a skill: skillab-test init my-skill"])
        warnings = lint_skill(s)
        return envelope("lint", {"skill": s.summary(), "warnings": warnings}, sg.for_lint(warnings, path.as_posix()))

    def suggest(self, ref: str = "latest") -> dict:
        try:
            result = self._load(ref)
        except (FileNotFoundError, ValueError):
            return envelope("suggest", {"message": "no runs yet"}, sg.starters())
        return envelope("suggest", {"run_id": result["run_id"]}, sg.for_result(result, self._has_baseline(result["skill"]["name"])))

    def list_skills(self) -> dict:
        skills = [{"name": s.name, "description": s.description, "path": s.path.as_posix()} for s in self.known_skills()]
        if not skills:
            return envelope("skills", {"skills": []}, ["create a skill: skillab-test init my-skill", "help"])
        return envelope("skills", {"skills": skills}, [f"test {skills[0]['name']}", "run trigger tests on ./examples", "help"])

    def chat(self, message: str, session: str = "default") -> dict:
        from .chat import ChatSession

        cs = self._chat_sessions.get(session)
        if cs is None:
            cs = self._chat_sessions[session] = ChatSession(self)
        reply = cs.handle(message)
        return envelope("chat", {"reply": reply.text, "intent": reply.intent, "result": reply.data}, reply.suggestions, ok=reply.ok)
