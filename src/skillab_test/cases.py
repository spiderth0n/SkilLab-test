"""cases.yaml: test cases (prompt + expectations) and trigger cases for a skill."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

CHECK_KEYS = (
    "uses_skill",
    "calls_script",
    "reads_resource",
    "asks_confirmation",
    "output_contains",
    "output_matches",
    "max_steps",
    "judge",
)
NOT_ALLOWED_IN_EXPECT_NOT = {"max_steps", "judge"}
DEFAULT_KEYS = {"models", "runs", "judge", "max_steps", "user_reply"}


class CaseError(ValueError):
    """A cases.yaml / triggers.yaml that cannot be used."""


@dataclass
class Case:
    id: str
    prompt: str
    expect: dict = field(default_factory=dict)
    expect_not: dict = field(default_factory=dict)
    user_reply: str = "yes"
    runs: int | None = None
    step_limit: int = 12
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "prompt": self.prompt,
            "expect": self.expect,
            "expect_not": self.expect_not,
            "user_reply": self.user_reply,
            "tags": self.tags,
        }


@dataclass
class TriggerCase:
    id: str
    prompt: str
    expect_skill: str | bool | None


@dataclass
class CaseFile:
    cases: list[Case] = field(default_factory=list)
    triggers: list[TriggerCase] = field(default_factory=list)
    defaults: dict = field(default_factory=dict)
    path: Path | None = None


def _check_block(block, where: str, negative: bool) -> dict:
    if block is None:
        return {}
    if not isinstance(block, dict):
        raise CaseError(f"{where} must be a mapping of checks")
    unknown = set(block) - set(CHECK_KEYS)
    if unknown:
        raise CaseError(f"{where}: unknown check(s) {sorted(unknown)}; known: {', '.join(CHECK_KEYS)}")
    if negative:
        bad = NOT_ALLOWED_IN_EXPECT_NOT & set(block)
        if bad:
            raise CaseError(f"{where}: {sorted(bad)} cannot be used in expect_not")
    if "max_steps" in block and (not isinstance(block["max_steps"], int) or isinstance(block["max_steps"], bool)):
        raise CaseError(f"{where}: max_steps must be an integer")
    return dict(block)


def parse_cases(data, path: Path | None = None) -> CaseFile:
    if data is None:
        data = {}
    if isinstance(data, list):
        data = {"cases": data}
    if not isinstance(data, dict):
        raise CaseError("cases file must be a mapping with 'cases' and/or 'triggers'")
    defaults = dict(data.get("defaults") or {})
    unknown = set(defaults) - DEFAULT_KEYS
    if unknown:
        raise CaseError(f"defaults: unknown key(s) {sorted(unknown)}")
    if isinstance(defaults.get("models"), str):
        defaults["models"] = [defaults["models"]]

    cases: list[Case] = []
    seen: set[str] = set()
    for i, raw in enumerate(data.get("cases") or [], start=1):
        if not isinstance(raw, dict) or not str(raw.get("prompt") or "").strip():
            raise CaseError(f"case #{i} needs a 'prompt'")
        cid = str(raw.get("id") or f"case-{i}")
        if cid in seen:
            raise CaseError(f"duplicate case id '{cid}'")
        seen.add(cid)
        expect = _check_block(raw.get("expect"), f"case '{cid}' expect", negative=False)
        expect_not = _check_block(raw.get("expect_not"), f"case '{cid}' expect_not", negative=True)
        if not expect and not expect_not:
            raise CaseError(f"case '{cid}' has no expect or expect_not checks")
        cases.append(
            Case(
                id=cid,
                prompt=str(raw["prompt"]),
                expect=expect,
                expect_not=expect_not,
                user_reply=str(raw.get("user_reply", defaults.get("user_reply", "yes"))),
                runs=raw.get("runs"),
                step_limit=int(raw.get("step_limit", defaults.get("max_steps", 12))),
                tags=list(raw.get("tags") or []),
            )
        )

    triggers: list[TriggerCase] = []
    for i, raw in enumerate(data.get("triggers") or [], start=1):
        if not isinstance(raw, dict) or not str(raw.get("prompt") or "").strip():
            raise CaseError(f"trigger #{i} needs a 'prompt'")
        if "expect_skill" not in raw:
            raise CaseError(f"trigger #{i} needs 'expect_skill' (a skill name, true, false or null)")
        tid = str(raw.get("id") or f"trigger-{i}")
        triggers.append(TriggerCase(id=tid, prompt=str(raw["prompt"]), expect_skill=raw["expect_skill"]))
    return CaseFile(cases=cases, triggers=triggers, defaults=defaults, path=path)


def load_cases(path: str | Path) -> CaseFile:
    p = Path(path).expanduser()
    if p.is_dir():
        for name in ("cases.yaml", "cases.yml", "triggers.yaml", "triggers.yml"):
            if (p / name).is_file():
                p = p / name
                break
        else:
            raise CaseError(f"no cases.yaml in {p}")
    if not p.is_file():
        raise CaseError(f"cases file not found: {p}")
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise CaseError(f"{p}: invalid YAML: {exc}") from exc
    return parse_cases(data, p)
