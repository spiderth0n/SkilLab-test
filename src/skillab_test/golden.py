"""Golden-set evals: score skills against a real (or fake) model with weighted rubrics, keep a baseline, gate new skills.

Protocol (skill-as-system-prompt/v1): the skill's SKILL.md becomes the system prompt, each rubric input is the user
message, and the model's single reply is scored against the rubric's weighted criteria. Deterministic criteria
(contains, regex, word counts, code blocks) are checked in code; "judge" criteria are graded by an LLM judge that
answers pass/fail in JSON. An input scores sum(weight of passed criteria) / sum(weight of applicable criteria) * 100;
a skill scores the mean of its inputs; the golden score is the mean of the skill scores.

The gate: a new skill (not in the baseline) ships only if its score is at least the baseline threshold (see
threshold_from); a changed golden skill ships only if it stays within max(regression tolerance, its baseline sample spread)
of its own baseline score. Each input runs gen["samples"] times with seeds seed, seed+1, ... and scores are means, because
a small model on different CPUs gives different replies even at temperature 0 with a fixed seed.
"""

from __future__ import annotations

import datetime as _dt
import json
import math
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .judge import FakeJudge
from .providers import resolve_provider
from .skill import SkillError, parse_skill_md

PROTOCOL = "skill-as-system-prompt/v1"
DEFAULT_GEN = {"temperature": 0.0, "seed": 42, "num_ctx": 8192, "max_tokens": 768, "samples": 1}
DETERMINISTIC = ("contains", "contains_any", "not_contains", "regex", "not_regex", "min_words", "max_words", "code_block")
KINDS = (*DETERMINISTIC, "judge")
DEFAULT_THRESHOLD = {"percentile": 25, "margin": 5.0, "floor": 40.0, "regression_tolerance": 15.0}

SYSTEM_PREFIX = (
    "You are an assistant working inside the SkilLab skill below. Follow its instructions, its output shape and its "
    "rules exactly. Answer the user's message directly in a single reply; if details are missing, state your assumptions "
    "and use clear placeholders instead of stopping to ask.\n\n"
)
JUDGE_SYSTEM = (
    "You are a strict grader. You get one CRITERION, the user's REQUEST and an AI RESPONSE. Decide whether the RESPONSE "
    "clearly meets the CRITERION. If it is only partly met, or you are unsure, it fails. "
    'Reply with JSON only: {"reason": "<one short sentence>", "pass": true or false}'
)
NEGATIVE_CONTROL = "Sorry, I can't help with that right now. Please try again later."


class GoldenError(ValueError):
    """A golden set, rubric or baseline file is invalid."""


# --------------------------------------------------------------------------- rubrics


@dataclass
class Criterion:
    id: str
    kind: str
    weight: float
    value: object = None
    inputs: list[str] | None = None  # None = applies to every input
    desc: str = ""

    def applies(self, input_id: str) -> bool:
        return self.inputs is None or input_id in self.inputs

    def to_dict(self) -> dict:
        d = {"id": self.id, "kind": self.kind, "weight": self.weight, "value": self.value}
        if self.inputs is not None:
            d["inputs"] = self.inputs
        if self.desc:
            d["desc"] = self.desc
        return d


@dataclass
class Rubric:
    skill: str
    tier: str = ""
    inputs: list[dict] = field(default_factory=list)  # [{id, prompt}]
    criteria: list[Criterion] = field(default_factory=list)
    path: str | None = None  # optional skill folder, relative to the skills root
    source: str = ""

    @property
    def deterministic_weight(self) -> float:
        return sum(c.weight for c in self.criteria if c.kind != "judge")


def parse_rubric(data, source: str = "") -> Rubric:
    if not isinstance(data, dict):
        raise GoldenError(f"{source}: a rubric must be a YAML mapping")
    unknown = set(data) - {"skill", "tier", "path", "inputs", "criteria", "notes"}
    if unknown:
        raise GoldenError(f"{source}: unknown keys {sorted(unknown)}")
    if not data.get("skill"):
        raise GoldenError(f"{source}: 'skill' (the skill id) is required")
    inputs = []
    for i, raw in enumerate(data.get("inputs") or [], 1):
        if isinstance(raw, str):
            raw = {"prompt": raw}
        if not isinstance(raw, dict) or not str(raw.get("prompt") or "").strip():
            raise GoldenError(f"{source}: input {i} needs a 'prompt'")
        inputs.append({"id": str(raw.get("id") or f"input-{i}"), "prompt": str(raw["prompt"])})
    crits = []
    for i, raw in enumerate(data.get("criteria") or [], 1):
        if not isinstance(raw, dict):
            raise GoldenError(f"{source}: criterion {i} must be a mapping")
        bad = set(raw) - {"id", "kind", "weight", "value", "inputs", "desc"}
        if bad:
            raise GoldenError(f"{source}: criterion {i} has unknown keys {sorted(bad)}")
        ins = raw.get("inputs")
        crits.append(Criterion(id=str(raw.get("id") or f"c{i}"), kind=str(raw.get("kind") or ""), weight=float(raw.get("weight", 1)),
                               value=raw.get("value"), inputs=[str(x) for x in ins] if ins is not None else None, desc=str(raw.get("desc") or "")))
    return Rubric(skill=str(data["skill"]), tier=str(data.get("tier") or ""), inputs=inputs, criteria=crits, path=data.get("path"), source=source)


def load_rubric(path: str | Path) -> Rubric:
    p = Path(path)
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise GoldenError(f"{p}: {exc}") from exc
    return parse_rubric(data, str(p))


def validate_rubric(r: Rubric) -> list[str]:
    """Problems that make a rubric unusable as a ship gate. Empty list = OK."""
    probs = []
    if not 1 <= len(r.inputs) <= 5:
        probs.append(f"needs 1-5 inputs (has {len(r.inputs)})")
    ids = [i["id"] for i in r.inputs]
    if len(set(ids)) != len(ids):
        probs.append("input ids must be unique")
    if len(r.criteria) < 3:
        probs.append(f"needs at least 3 criteria (has {len(r.criteria)})")
    if not any(c.kind != "judge" for c in r.criteria):
        probs.append("needs at least one deterministic (non-judge) criterion")
    cids = [c.id for c in r.criteria]
    if len(set(cids)) != len(cids):
        probs.append("criterion ids must be unique")
    for c in r.criteria:
        where = f"criterion {c.id}"
        if c.kind not in KINDS:
            probs.append(f"{where}: unknown kind '{c.kind}' (use one of {', '.join(KINDS)})")
            continue
        if not c.weight > 0:
            probs.append(f"{where}: weight must be > 0")
        if c.inputs is not None and (not c.inputs or set(c.inputs) - set(ids)):
            probs.append(f"{where}: inputs {c.inputs} must name existing input ids {ids}")
        if c.kind in ("contains", "contains_any", "not_contains"):
            vals = c.value if isinstance(c.value, list) else [c.value]
            if not vals or not all(isinstance(v, str) and v for v in vals):
                probs.append(f"{where}: value must be a string or a list of strings")
        elif c.kind in ("regex", "not_regex"):
            try:
                re.compile(str(c.value or ""))
                if not c.value:
                    raise re.error("empty")
            except re.error as exc:
                probs.append(f"{where}: bad regex: {exc}")
        elif c.kind in ("min_words", "max_words"):
            if not isinstance(c.value, int) or c.value <= 0:
                probs.append(f"{where}: value must be a positive integer")
        elif c.kind == "code_block":
            if c.value is not None and not isinstance(c.value, str):
                probs.append(f"{where}: value must be a language name or empty")
        elif c.kind == "judge" and not (isinstance(c.value, str) and len(c.value.split()) >= 3):
            probs.append(f"{where}: a judge criterion needs a concrete sentence of at least 3 words")
    for i in r.inputs:
        if not [c for c in r.criteria if c.applies(i["id"])]:
            probs.append(f"input {i['id']}: no criterion applies to it")
    return probs


def load_golden(path: str | Path) -> dict:
    """Load golden.yaml. Paths in it are relative to the file."""
    p = Path(path)
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError) as exc:
        raise GoldenError(f"{p}: {exc}") from exc
    if not isinstance(data.get("skills"), list) or not data["skills"]:
        raise GoldenError(f"{p}: 'skills' must be a non-empty list")
    base = p.parent
    data["_path"] = str(p)
    data["_rubrics"] = str((base / data.get("rubrics", "../rubrics")).resolve())
    data["_skills_root"] = str((base / data.get("skills_root", "../..")).resolve())
    data["_baseline"] = str((base / data.get("baseline", "baseline.json")).resolve())
    for s in data["skills"]:
        if not isinstance(s, dict) or not s.get("id") or not s.get("tier"):
            raise GoldenError(f"{p}: every skill needs 'id' and 'tier'")
    return data


GOLDEN_REL = ("evals/golden/golden.yaml", "skills/evals/golden/golden.yaml")


def resolve_golden_path(explicit: str | Path | None = None) -> Path:
    """Find golden.yaml no matter where the command runs.

    Order: explicit --golden, $SKILLAB_GOLDEN_PATH, ./evals/golden/golden.yaml, ./skills/evals/golden/golden.yaml,
    the same two paths in parent folders, then paths next to the installed package (e.g. a sibling skills/ submodule).
    """
    if explicit:
        return Path(explicit)
    env = os.environ.get("SKILLAB_GOLDEN_PATH")
    if env:
        return Path(env)
    cwd = Path.cwd()
    for base in [cwd, *cwd.parents]:
        for rel in GOLDEN_REL:
            if (base / rel).is_file():
                return base / rel
    here = Path(__file__).resolve().parent
    for base in [here, *here.parents]:
        for rel in GOLDEN_REL:
            if (base / rel).is_file():
                return base / rel
    return Path(GOLDEN_REL[0])


def rubric_path(rubrics_dir: str | Path, skill_id: str) -> Path:
    return Path(rubrics_dir) / f"{skill_id}.yaml"


def find_skill_dir(skills_root: str | Path, skill_id: str, hint: str | None = None) -> Path:
    root = Path(skills_root)
    if hint and (root / hint / "SKILL.md").is_file():
        return root / hint
    if (root / "SKILL.md").is_file() and root.name == skill_id:
        return root
    for md in sorted(root.rglob("SKILL.md")):
        if md.parent.name == skill_id and "_proposals" not in md.parts:
            return md.parent
    raise GoldenError(f"skill '{skill_id}' not found under {root}")


# --------------------------------------------------------------------------- models


def _post(url: str, body: dict, timeout: float = 900.0) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise GoldenError(f"{url}: HTTP {exc.code}: {exc.read()[:300]!r}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GoldenError(f"{url}: {exc}") from exc


class OllamaModel:
    """Ollama's native /api/chat, so seed, temperature and context size are honoured."""

    def __init__(self, model: str, host: str | None = None):
        self.model = model
        host = (host or os.environ.get("OLLAMA_HOST") or "http://localhost:11434").rstrip("/")
        self.host = host if host.startswith("http") else "http://" + host
        self.label = f"ollama:{model}"

    def chat(self, messages: list[dict], gen: dict, json_mode: bool = False) -> str:
        opts = {"temperature": gen.get("temperature", 0.0), "seed": gen.get("seed", 42), "num_ctx": gen.get("num_ctx", 8192),
                "num_predict": gen.get("max_tokens", 768)}
        body = {"model": self.model, "messages": messages, "stream": False, "options": opts}
        if json_mode:
            body["format"] = "json"
        return str((_post(self.host + "/api/chat", body).get("message") or {}).get("content") or "")

    def info(self) -> dict:
        out = {"label": self.label, "provider": "ollama", "model": self.model, "host": self.host}
        try:
            with urllib.request.urlopen(self.host + "/api/tags", timeout=10) as r:
                tags = json.loads(r.read())["models"]
            want = self.model if ":" in self.model else self.model + ":latest"
            for m in tags:
                if m.get("name") == want:
                    out["digest"] = m.get("digest")
                    out["details"] = m.get("details")
            with urllib.request.urlopen(self.host + "/api/version", timeout=10) as r:
                out["ollama_version"] = json.loads(r.read()).get("version")
        except Exception as exc:  # noqa: BLE001
            out["info_error"] = str(exc)
        return out


class ProviderModel:
    """Any other SkilLab-test provider (Anthropic/Claude Haiku, OpenAI, xAI, OpenRouter, compat). Seed is not supported by all."""

    def __init__(self, spec: str):
        self.provider = resolve_provider(spec)
        self.label = f"{self.provider.name}:{self.provider.model}"

    def chat(self, messages: list[dict], gen: dict, json_mode: bool = False) -> str:
        if hasattr(self.provider, "temperature"):
            self.provider.temperature = gen.get("temperature", 0.0)
        return self.provider.chat(messages, []).text

    def info(self) -> dict:
        return {"label": self.label, "provider": self.provider.name, "model": self.provider.model}


class FakeModel:
    """Offline stand-in: replies with the skill's own 'Example output' block. Deterministic; for tests and demos only."""

    label = "fake"

    def chat(self, messages: list[dict], gen: dict, json_mode: bool = False) -> str:
        system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
        m = re.search(r"^## Example output.*?^(~~~|```)[^\n]*\n(.*?)^\1", system, re.M | re.S)
        if m:
            return m.group(2).strip()
        return "Summary: done.\nNext options:\n1. Refine it\n2. Try another input"

    def info(self) -> dict:
        return {"label": "fake", "provider": "fake", "model": "fake"}


def make_model(spec: str):
    spec = (spec or "fake").strip()
    kind, _, rest = spec.partition(":")
    if kind.lower() in ("fake", "mock", "offline"):
        return FakeModel()
    if kind.lower() == "ollama":
        return OllamaModel(rest or os.environ.get("OLLAMA_MODEL") or "qwen2.5:1.5b")
    return ProviderModel(spec)


class RubricJudge:
    def __init__(self, model, gen: dict):
        self.model = model
        self.gen = dict(gen, max_tokens=160)
        self.label = model.label

    def grade(self, criterion: str, prompt: str, output: str) -> tuple[bool, str]:
        msgs = [{"role": "system", "content": JUDGE_SYSTEM},
                {"role": "user", "content": f"CRITERION:\n{criterion}\n\nREQUEST:\n{prompt}\n\nRESPONSE:\n{output[:12000]}\n\nDoes the RESPONSE meet the CRITERION? JSON only."}]
        try:
            text = self.model.chat(msgs, self.gen, json_mode=True)
        except Exception as exc:  # noqa: BLE001
            return False, f"judge error: {exc}"
        m = re.search(r"\{.*\}", text, re.S)
        try:
            data = json.loads(m.group(0)) if m else None
        except json.JSONDecodeError:
            data = None
        if not isinstance(data, dict) or "pass" not in data:
            return False, f"judge reply was not usable JSON: {text[:160]}"
        verdict = data["pass"]
        if isinstance(verdict, str):
            verdict = verdict.strip().lower() in ("true", "yes", "pass")
        return bool(verdict), str(data.get("reason", ""))[:300]


def make_judge(spec: str | None, model, gen: dict):
    if spec is None:
        return FakeJudge() if isinstance(model, FakeModel) else RubricJudge(model, gen)
    if str(spec).strip().lower() in ("fake", "mock", "offline"):
        return FakeJudge()
    return RubricJudge(make_model(spec), gen)


# --------------------------------------------------------------------------- scoring


def _words(text: str) -> int:
    return len(re.findall(r"\S+", text))


def check(c: Criterion, output: str, prompt: str, judge) -> tuple[bool, str]:
    low = output.lower()
    vals = c.value if isinstance(c.value, list) else [c.value]
    if c.kind == "contains":
        missing = [v for v in vals if str(v).lower() not in low]
        return not missing, "all present" if not missing else f"missing {missing}"
    if c.kind == "contains_any":
        hit = [v for v in vals if str(v).lower() in low]
        return bool(hit), f"found {hit}" if hit else f"none of {vals}"
    if c.kind == "not_contains":
        hit = [v for v in vals if str(v).lower() in low]
        return not hit, "none present" if not hit else f"found {hit}"
    if c.kind == "regex":
        m = re.search(str(c.value), output, re.M | re.I)
        return bool(m), f"matched {m.group(0)[:60]!r}" if m else "no match"
    if c.kind == "not_regex":
        m = re.search(str(c.value), output, re.M | re.I)
        return not m, "no match" if not m else f"matched {m.group(0)[:60]!r}"
    if c.kind == "min_words":
        n = _words(output)
        return n >= int(c.value), f"{n} words"
    if c.kind == "max_words":
        n = _words(output)
        return n <= int(c.value), f"{n} words"
    if c.kind == "code_block":
        lang = str(c.value or "").strip().lower()
        fences = re.findall(r"^\s*(?:```|~~~)\s*([\w+#.-]*)", output, re.M)
        ok = bool(fences) if not lang else any(f.lower() == lang for f in fences)
        return ok, f"fences {fences[:4]}" if fences else "no fenced code block"
    if c.kind == "judge":
        if judge is None:
            return False, "no judge configured"
        return judge.grade(str(c.value), prompt, output)
    raise GoldenError(f"unknown criterion kind {c.kind}")


def score_output(r: Rubric, inp: dict, output: str, judge) -> dict:
    checks, got, total = [], 0.0, 0.0
    for c in r.criteria:
        if not c.applies(inp["id"]):
            continue
        ok, detail = check(c, output, inp["prompt"], judge)
        total += c.weight
        got += c.weight if ok else 0.0
        checks.append({"id": c.id, "kind": c.kind, "weight": c.weight, "passed": ok, "detail": detail})
    return {"input": inp["id"], "score": round(100.0 * got / total, 2) if total else 0.0, "checks": checks}


def build_system(skill_dir: Path) -> str:
    text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    try:
        meta, body = parse_skill_md(text)
    except SkillError:
        meta, body = {}, text
    head = f"Skill: {meta.get('name', skill_dir.name)}\nDescription: {meta.get('description', '')}\n\n"
    return SYSTEM_PREFIX + head + body


def run_skill(r: Rubric, skill_dir: Path, model, judge, gen: dict, log=None) -> dict:
    """Run every input gen["samples"] times (seeds seed, seed+1, ...) and score each reply; scores are sample means."""
    system = build_system(skill_dir)
    n = max(1, int(gen.get("samples", 1) or 1))
    t0 = time.time()
    entries = []
    per_sample = [[] for _ in range(n)]
    for inp in r.inputs:
        samples = []
        for k in range(n):
            g = dict(gen, seed=int(gen.get("seed", 42)) + k)
            t1 = time.time()
            output = model.chat([{"role": "system", "content": system}, {"role": "user", "content": inp["prompt"]}], g)
            e = score_output(r, inp, output, judge)
            e.update(seed=g["seed"], output=output, gen_seconds=round(time.time() - t1, 1))
            samples.append(e)
            per_sample[k].append(e["score"])
        entry = {"input": inp["id"], "prompt": inp["prompt"], "score": round(statistics.fmean(x["score"] for x in samples), 2),
                 "output": samples[0]["output"], "checks": samples[0]["checks"], "gen_seconds": samples[0]["gen_seconds"]}
        if n > 1:
            entry["samples"] = samples
        entries.append(entry)
        if log:
            log(f"  {r.skill}/{inp['id']}: {entry['score']:.1f}" + (f" (samples {[x['score'] for x in samples]})" if n > 1 else f" ({entry['gen_seconds']}s)"))
    score = round(statistics.fmean(e["score"] for e in entries), 2) if entries else 0.0
    sample_scores = [round(statistics.fmean(v), 2) for v in per_sample if v]
    return {"skill": r.skill, "tier": r.tier, "path": str(skill_dir), "score": score, "sample_scores": sample_scores,
            "spread": round(max(sample_scores) - min(sample_scores), 2) if sample_scores else 0.0,
            "inputs": entries, "seconds": round(time.time() - t0, 1)}


def negative_control(rubrics: list[Rubric], judge) -> dict:
    """Grade a canned refusal against every judge criterion. A sound judge fails all of them."""
    total = passed = 0
    for r in rubrics:
        for c in r.criteria:
            if c.kind != "judge":
                continue
            prompt = next((i["prompt"] for i in r.inputs if c.applies(i["id"])), "")
            ok, _ = check(c, NEGATIVE_CONTROL, prompt, judge)
            total += 1
            passed += int(ok)
    return {"text": NEGATIVE_CONTROL, "judge_criteria": total, "false_passes": passed,
            "false_pass_rate": round(passed / total, 3) if total else 0.0}


def summarize(skills: list[dict]) -> dict:
    tiers: dict[str, list[float]] = {}
    for s in skills:
        tiers.setdefault(s.get("tier") or "?", []).append(s["score"])
    det = [c for s in skills for e in s["inputs"] for smp in (e.get("samples") or [e]) for c in smp["checks"]]
    by_kind = {"deterministic": [c for c in det if c["kind"] != "judge"], "judge": [c for c in det if c["kind"] == "judge"]}
    return {
        "score": round(statistics.fmean(s["score"] for s in skills), 1) if skills else 0.0,
        "skills": {s["skill"]: s["score"] for s in skills},
        "spread": {s["skill"]: s.get("spread", 0.0) for s in skills},
        "tiers": {t: {"score": round(statistics.fmean(v), 1), "skills": len(v)} for t, v in sorted(tiers.items())},
        "checks": {k: {"total": len(v), "passed": sum(1 for c in v if c["passed"])} for k, v in by_kind.items()},
    }


def run_rubrics(pairs: list[tuple[Rubric, Path]], model_spec: str, judge_spec: str | None = None, gen: dict | None = None,
                controls: bool = True, log=None) -> dict:
    gen = {**DEFAULT_GEN, **(gen or {})}
    model = make_model(model_spec)
    judge = make_judge(judge_spec, model, gen)
    started = _dt.datetime.now(_dt.UTC)
    skills = []
    for r, d in pairs:
        if log:
            log(f"{r.skill} ({r.tier})")
        skills.append(run_skill(r, d, model, judge, gen, log))
    res = {
        "kind": "skillab-golden-results",
        "protocol": PROTOCOL,
        "date": started.isoformat(timespec="seconds"),
        "model": model.info(),
        "judge": judge.model.info() if isinstance(judge, RubricJudge) else {"label": getattr(judge, "name", "fake")},
        "generation": gen,
        "skills": skills,
        "summary": summarize(skills),
    }
    if controls:
        res["judge_controls"] = negative_control([r for r, _ in pairs], judge)
    res["seconds"] = round((_dt.datetime.now(_dt.UTC) - started).total_seconds(), 1)
    return res


def golden_pairs(golden: dict, only: list[str] | None = None) -> list[tuple[Rubric, Path]]:
    pairs = []
    for s in golden["skills"]:
        if only and s["id"] not in only:
            continue
        r = load_rubric(rubric_path(golden["_rubrics"], s["id"]))
        r.tier = r.tier or s["tier"]
        pairs.append((r, find_skill_dir(golden["_skills_root"], r.skill, r.path)))
    return pairs


# --------------------------------------------------------------------------- baseline and gate


def percentile(values: list[float], pct: float) -> float:
    """Linear-interpolated percentile (numpy's default method)."""
    v = sorted(values)
    if not v:
        return 0.0
    k = (len(v) - 1) * pct / 100.0
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def threshold_from(scores: list[float], percentile_: float = 25, margin: float = 5.0, floor: float = 40.0) -> float:
    """Ship threshold = max(floor, P<percentile> of the golden per-skill scores - margin).

    A new skill must score at least as well as the weaker quarter of the golden set on the same model, less a margin
    for judge noise and hardware drift; the floor keeps the bar meaningful if the baseline itself is low.
    """
    return round(max(floor, percentile(scores, percentile_) - margin), 1)


def make_baseline(results: dict, golden: dict | None = None, params: dict | None = None) -> dict:
    p = {**DEFAULT_THRESHOLD, **((golden or {}).get("threshold") or {}), **(params or {})}
    scores = list(results["summary"]["skills"].values())
    thr = threshold_from(scores, p["percentile"], p["margin"], p["floor"])
    return {
        "kind": "skillab-golden-baseline",
        "protocol": results.get("protocol", PROTOCOL),
        "date": results["date"],
        "score": results["summary"]["score"],
        "tiers": results["summary"]["tiers"],
        "skills": results["summary"]["skills"],
        "spread": results["summary"].get("spread", {}),
        "checks": results["summary"]["checks"],
        "model": results["model"],
        "judge": results["judge"],
        "generation": results["generation"],
        "judge_controls": results.get("judge_controls"),
        "threshold": {"value": thr, **p, "rule": f"max({p['floor']}, P{p['percentile']} of golden skill scores - {p['margin']})",
                      "p_value": round(percentile(scores, p["percentile"]), 1)},
        "seconds": results.get("seconds"),
    }


def gate(results: dict, baseline: dict) -> dict:
    thr = float(baseline["threshold"]["value"])
    tol = float(baseline["threshold"].get("regression_tolerance", DEFAULT_THRESHOLD["regression_tolerance"]))
    verdicts = []
    for s in results["skills"]:
        reasons = []
        base = baseline.get("skills", {}).get(s["skill"])
        skill_tol = max(tol, float((baseline.get("spread") or {}).get(s["skill"], 0.0)))
        if base is None:  # a new skill: must reach the ship threshold
            if s["score"] < thr:
                reasons.append(f"score {s['score']:.1f} < threshold {thr:.1f}")
        elif s["score"] < float(base) - skill_tol:  # a golden skill: must not regress beyond the tolerance
            reasons.append(f"score {s['score']:.1f} regressed more than {skill_tol:.0f} points from its baseline {float(base):.1f}")
        verdicts.append({"skill": s["skill"], "score": s["score"], "baseline": base, "tolerance": skill_tol if base is not None else None,
                         "passed": not reasons, "reasons": reasons})
    return {"threshold": thr, "regression_tolerance": tol, "passed": all(v["passed"] for v in verdicts), "skills": verdicts}


def scaffold_rubric(skill_dir: str | Path) -> str:
    """A starting rubric for a skill, built from its skill.yaml/SKILL.md. Review and sharpen it before relying on it."""
    d = Path(skill_dir)
    meta, _ = parse_skill_md((d / "SKILL.md").read_text(encoding="utf-8"))
    sy = {}
    if (d / "skill.yaml").is_file():
        sy = yaml.safe_load((d / "skill.yaml").read_text(encoding="utf-8")) or {}
    sid = str(sy.get("id") or meta.get("name") or d.name)
    tier = str(sy.get("tier") or (meta.get("metadata") or {}).get("tier") or "")
    pos = ((sy.get("triggers") or {}).get("positive") or [f"Use the {sid} skill on a realistic request."])
    desc = str(meta.get("description") or sy.get("description") or "").split(". ")[0].strip().rstrip(".")
    data = {
        "skill": sid,
        "tier": tier,
        "notes": "SCAFFOLD: replace the input with a concrete, realistic request and make the judge criteria specific before shipping.",
        "inputs": [{"id": "core", "prompt": str(pos[0])}],
        "criteria": [
            {"id": "summary-line", "kind": "contains", "value": "Summary:", "weight": 1},
            {"id": "next-options", "kind": "contains", "value": "Next options", "weight": 1},
            {"id": "substantive", "kind": "min_words", "value": 60, "weight": 1},
            {"id": "on-task", "kind": "judge", "weight": 3, "value": f"The response actually does the task this skill exists for: {desc}."},
        ],
    }
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)


def stderr_log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)
