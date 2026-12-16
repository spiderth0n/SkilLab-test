"""The offline demo: test every example skill, run trigger tests, then show a before/after for a vague description."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path

from .baseline import compare
from .report import write_report
from .service import Service
from .skill import discover_skills
from .suggestions import description_hint


def tighten_copy(skill_dir: Path, new_description: str, dest_root: Path) -> Path:
    dest = dest_root / skill_dir.name
    shutil.copytree(skill_dir, dest, ignore=shutil.ignore_patterns("__pycache__"))
    md = dest / "SKILL.md"
    text = md.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^description:.*$", lambda _m: "description: " + json.dumps(new_description), text, count=1)
    md.write_text(text, encoding="utf-8")
    return dest


def build_demo(examples: str | Path, out: str | Path) -> dict:
    examples, out = Path(examples), Path(out)
    with tempfile.TemporaryDirectory(prefix="skillab-demo-") as tmp:
        svc = Service(home=Path(tmp) / "home", root=examples.parent)
        runs, diffs, story = [], [], None
        for skill in discover_skills(examples):
            if not (skill.path / "cases.yaml").is_file():
                continue
            env = svc.test(str(skill.path), full=True, save=False)
            if not env["ok"]:
                raise RuntimeError(env["error"])
            runs.append(env["data"]["result"])
        if (examples / "triggers.yaml").is_file():
            env = svc.trigger(str(examples), full=True, save=False)
            if env["ok"]:
                runs.append(env["data"]["result"])
        for before in [r for r in runs if r["kind"] == "cases" and r["summary"]["failed"]]:
            hint = description_hint(before)
            if not hint:
                continue
            copy = tighten_copy(Path(before["skill"]["path"]), hint, Path(tmp) / "tightened")
            env = svc.test(str(copy), full=True, save=False)
            after = env["data"]["result"]
            after["label"] = "after tightening the description"
            before["label"] = "before (original description)"
            diff = compare(after, before)
            diffs.append(diff)
            runs.insert(runs.index(before) + 1, after)
            story = {"skill": before["skill"]["name"], "new_description": hint, "before": before["summary"]["pass_rate"], "after": after["summary"]["pass_rate"]}
            break
        index = write_report(runs, out, diffs, title="SkilLab-test demo (offline fake model)")
    return {"index": index.as_posix(), "runs": len(runs), "story": story}
