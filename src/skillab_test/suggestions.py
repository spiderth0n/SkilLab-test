"""Short 'what next?' suggestions returned after every command (CLI, HTTP API, MCP and chat).

Suggestions are plain sentences that the chat mode can also parse, so a user (or a calling agent) can
just pick one: "rerun failed cases", "compare with baseline", "explain case pdf-text"...
"""

from __future__ import annotations

from .textutil import stems, top_keywords

MAX = 5


IMPLIES_SKILL = ("calls_script", "reads_resource")


def _skill_missed(entry: dict, skill_name: str) -> bool:
    """The case needed the skill (uses_skill true/name, or a script/resource of it) but the agent never loaded it."""
    exp = entry.get("expect", {})
    needs = exp.get("uses_skill") not in (None, False) or any(k in exp for k in IMPLIES_SKILL) or exp.get("asks_confirmation") is True
    if not needs:
        return False
    for a in entry.get("attempts", []):
        used = [s["arguments"].get("name", "").lower() for s in a["trace"]["steps"] if s["type"] == "tool" and s["tool"] == "use_skill" and s["ok"]]
        if skill_name.lower() not in used:
            return True
    return False


def suggest_description(description: str, missed_prompts: list[str], negative_prompts: list[str]) -> str | None:
    """A tighter description that names the words users actually say, minus words from prompts that must not trigger."""
    if not missed_prompts:
        return None
    exclude = set()
    for p in negative_prompts:
        exclude |= stems(p)
    have = stems(description)
    words = [w for w in top_keywords(missed_prompts, exclude=exclude, limit=8) if w not in have][:6]
    if not words:
        return None
    base = description.strip().rstrip(".")
    listed = ", ".join(words[:-1]) + (" or " if len(words) > 1 else "") + words[-1]
    return f"{base}. Use when the user mentions {listed}."


def description_hint(result: dict) -> str | None:
    if result.get("kind") != "cases":
        return None
    skill = result.get("skill", {})
    missed, negative = [], []
    for e in result.get("cases", []):
        if _skill_missed(e, skill.get("name", "")):
            missed.append(e["prompt"])
        if e.get("expect", {}).get("uses_skill") is False or e.get("expect_not", {}).get("uses_skill"):
            negative.append(e["prompt"])
    for t in result.get("triggers", []):
        if t["expected"] is None:
            negative.append(t["prompt"])
        elif t["pass_rate"] < 1.0:
            missed.append(t["prompt"])
    return suggest_description(skill.get("description", ""), missed, negative)


def trigger_description_hints(result: dict) -> list[tuple[str, str]]:
    out = []
    descs = {s["name"]: s["description"] for s in result.get("skills", [])}
    negative = [t["prompt"] for t in result.get("triggers", []) if t["expected"] is None]
    for name, desc in descs.items():
        missed = [t["prompt"] for t in result.get("triggers", []) if t["expected"] == name and t["pass_rate"] < 1.0]
        others = negative + [t["prompt"] for t in result.get("triggers", []) if t["expected"] not in (None, name)]
        hint = suggest_description(desc, missed, others)
        if hint:
            out.append((name, hint))
    return out


def has_negative_case(result: dict) -> bool:
    if any(t["expected"] is None for t in result.get("triggers", [])):
        return True
    return any(e.get("expect", {}).get("uses_skill") is False or e.get("expect_not", {}).get("uses_skill") for e in result.get("cases", []))


def for_result(result: dict, baseline_exists: bool = False) -> list[str]:
    out: list[str] = []
    failing = [e for e in result.get("cases", []) if e["pass_rate"] < 1.0]
    failing_triggers = [t for t in result.get("triggers", []) if t["pass_rate"] < 1.0]
    if failing:
        ids = list(dict.fromkeys(e["id"] for e in failing))
        out.append(f"explain case {ids[0]}")
        out.append("rerun failed cases: " + ",".join(ids))
    if result.get("kind") == "cases":
        hint = description_hint(result)
        if hint:
            out.append(f"tighten description: {hint}")
    else:
        for name, hint in trigger_description_hints(result)[:2]:
            out.append(f"tighten description of {name}: {hint}")
    if failing_triggers and result.get("kind") == "cases" and not failing:
        out.append(f"explain trigger {failing_triggers[0]['id']}")
    if not has_negative_case(result):
        out.append("add a negative trigger case (a prompt that must NOT use the skill)")
    out.append("compare with baseline" if baseline_exists else "save this run as baseline")
    if all(m.split(":")[0] == "fake" for m in result.get("models", [])):
        out.append("test on grok and claude (needs XAI_API_KEY / ANTHROPIC_API_KEY)")
    if not failing and not failing_triggers:
        out.append("open the report")
    return out[:MAX]


def for_compare(diff: dict) -> list[str]:
    out = []
    regressed = [r for r in diff["rows"] if r["status"] == "regressed"]
    if regressed:
        out.append(f"explain case {regressed[0]['id']}")
        out.append("rerun failed cases: " + ",".join(dict.fromkeys(r["id"] for r in regressed)))
        out.append("undo the last SKILL.md edit, or tighten the description")
    else:
        out.append("save this run as baseline")
    if any(r["status"] == "new" for r in diff["rows"]):
        out.append("save this run as baseline to start tracking the new cases")
    out.append("open the report")
    return list(dict.fromkeys(out))[:MAX]


def for_list(runs: list[dict]) -> list[str]:
    if not runs:
        return ["test a skill: skillab-test test ./my-skill", "create a skill: skillab-test init my-skill", "run the demo: skillab-test demo"]
    out = [f"explain the latest run of {runs[0]['skill']}", "compare with baseline", "open the report"]
    if len(runs) > 1:
        out.append(f"compare {runs[0]['run_id']} with {runs[1]['run_id']}")
    return out[:MAX]


def for_lint(warnings: list[str], skill_path: str) -> list[str]:
    out = []
    if any("description" in w for w in warnings):
        out.append("tighten the description, then run trigger tests")
    if any("cases.yaml" in w for w in warnings):
        out.append(f"create cases: skillab-test init {skill_path}")
    out.append(f"test {skill_path}")
    return out[:MAX]


def starters() -> list[str]:
    return ["test ./examples/csv-stats", "run trigger tests on ./examples", "list results", "help"]
