"""Result outputs: JSON, JUnit XML, and a static HTML dashboard (an installable, offline-capable PWA)."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from xml.etree import ElementTree as ET


def write_json(result: dict, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return p


def junit_xml(result: dict) -> str:
    """One <testsuite> per model; each case/trigger is a <testcase>. Failures list the failing checks."""
    suites = ET.Element("testsuites", name=f"skillab-test {result.get('skill', {}).get('name', '')}")
    skill = result.get("skill", {}).get("name", "skill")
    for model in result.get("models", []):
        entries = [e for e in result.get("cases", []) + result.get("triggers", []) if e["model"] == model]
        failures = sum(1 for e in entries if e["pass_rate"] < 1.0)
        suite = ET.SubElement(suites, "testsuite", name=f"{skill}[{model}]", tests=str(len(entries)), failures=str(failures), errors="0")
        for e in entries:
            kind = "trigger" if "expected" in e else "case"
            tc = ET.SubElement(suite, "testcase", classname=f"{skill}.{kind}", name=f"{e['id']} [{model}]")
            if e["pass_rate"] < 1.0:
                lines = [f"pass rate {e['passed']}/{e['runs']}"]
                for a in e["attempts"]:
                    if a["passed"]:
                        continue
                    if kind == "trigger":
                        lines.append(f"expected skill {e['expected']!r}, selected {a.get('selected')!r}")
                    for c in a.get("checks", []):
                        if not c["passed"] and not c.get("skipped"):
                            lines.append(f"step {c['step']}: {c['name']} - {c['detail']}")
                    if a.get("error"):
                        lines.append(f"error: {a['error']}")
                    break
                fail = ET.SubElement(tc, "failure", message=lines[1] if len(lines) > 1 else lines[0])
                fail.text = "\n".join(lines)
    ET.indent(suites)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(suites, encoding="unicode") + "\n"


def write_junit(result: dict, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(junit_xml(result), encoding="utf-8")
    return p


def _copy_web(out: Path) -> None:
    src = resources.files("skillab_test") / "web"

    def walk(node, dest: Path) -> None:
        dest.mkdir(parents=True, exist_ok=True)
        for child in node.iterdir():
            if child.is_dir():
                walk(child, dest / child.name)
            elif child.name != "data.js":
                with resources.as_file(child) as f:
                    shutil.copyfile(f, dest / child.name)

    walk(src, out)


def write_report(runs: list[dict], out: str | Path, diffs: list[dict] | None = None, title: str = "SkilLab-test report") -> Path:
    """Write a self-contained dashboard folder. Open index.html directly or serve it; it works offline."""
    out = Path(out)
    _copy_web(out)
    data = {
        "title": title,
        "generated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "runs": runs,
        "diffs": diffs or [],
    }
    payload = json.dumps(data).replace("</", "<\\/")
    (out / "data.js").write_text("window.SKILLAB_DATA = " + payload + ";\n", encoding="utf-8")
    return out / "index.html"
