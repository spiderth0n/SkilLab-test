"""Regenerate examples/baselines/*.json (used by the action self-test in CI).

- csv-stats.json: the current run (all passing), so CI checks "no regression".
- pdf-helper-tightened.json: pdf-helper with the suggested, tighter description (all passing). Testing the
  original vague skill against it MUST report a regression, which proves the gate works.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from skillab_test.demo import tighten_copy
from skillab_test.runner import run_tests
from skillab_test.suggestions import description_hint

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "examples" / "baselines"


def relative(result: dict, skill_path: str) -> dict:
    result["skill"]["path"] = skill_path
    result["skill"]["cases_file"] = skill_path + "/cases.yaml"
    return result


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    csv = relative(run_tests(ROOT / "examples" / "csv-stats"), "examples/csv-stats")
    (OUT / "csv-stats.json").write_text(json.dumps(csv, indent=2) + "\n", encoding="utf-8")
    before = run_tests(ROOT / "examples" / "pdf-helper")
    hint = description_hint(before)
    with tempfile.TemporaryDirectory() as tmp:
        copy = tighten_copy(ROOT / "examples" / "pdf-helper", hint, Path(tmp))
        after = relative(run_tests(copy), "examples/pdf-helper")
    after["label"] = "pdf-helper with description: " + hint
    (OUT / "pdf-helper-tightened.json").write_text(json.dumps(after, indent=2) + "\n", encoding="utf-8")
    print(f"wrote csv-stats.json ({csv['summary']['pass_rate']}) and pdf-helper-tightened.json ({after['summary']['pass_rate']})")


if __name__ == "__main__":
    main()
