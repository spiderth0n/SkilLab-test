from __future__ import annotations

import json
from xml.etree import ElementTree as ET

import pytest
from conftest import EXAMPLES, make_skill

from skillab_test import store
from skillab_test.baseline import compare, default_baseline_path, save_baseline
from skillab_test.report import junit_xml, write_report
from skillab_test.runner import run_tests, run_trigger_tests, summarize


@pytest.mark.parametrize("skill,passed,total", [("csv-stats", 5, 5), ("safe-cleanup", 3, 3), ("commit-msg", 2, 2), ("pdf-helper", 1, 3)])
def test_examples(skill, passed, total):
    r = run_tests(EXAMPLES / skill)
    assert (r["summary"]["passed"], r["summary"]["total"]) == (passed, total)
    assert r["schema"] == "skillab-test/result@1" and r["models"] == ["fake"]
    json.dumps(r)


def test_pdf_helper_first_failing_step():
    r = run_tests(EXAMPLES / "pdf-helper")
    e = r["cases"][0]
    assert e["attempts"][0]["first_failing_step"] == 1
    assert any(c["name"].startswith("uses_skill") and not c["passed"] for c in e["attempts"][0]["checks"])


def test_only_runs_and_models():
    r = run_tests(EXAMPLES / "csv-stats", only="2,summarize-sales", runs=3, models=["fake", "mock"])
    assert [(e["id"], e["model"]) for e in r["cases"]] == [("max-amount", "fake"), ("summarize-sales", "fake"), ("max-amount", "mock"), ("summarize-sales", "mock")]
    assert all(e["runs"] == 3 and e["pass_rate"] == 1.0 for e in r["cases"])
    assert r["triggers"] == []
    with pytest.raises(ValueError, match="no case"):
        run_tests(EXAMPLES / "csv-stats", only="nope")


def test_distractor_skills_are_offered(tmp_path):
    rival = make_skill(tmp_path, "sales-report", "Summarize monthly sales numbers into a sales report. Use for sales summaries.")
    r = run_tests(EXAMPLES / "csv-stats", with_skills=[rival, EXAMPLES], only="summarize-sales")
    assert r["pool"][0] == "csv-stats" and "sales-report" in r["pool"] and "pdf-helper" in r["pool"]
    assert r["cases"][0]["pass_rate"] == 1.0


def test_trigger_tests():
    r = run_trigger_tests(EXAMPLES)
    assert r["kind"] == "trigger"
    by_id = {t["id"]: t for t in r["triggers"]}
    assert by_id["pdf"]["pass_rate"] == 0.0 and by_id["pdf"]["attempts"][0]["selected"] is None
    assert by_id["csv"]["attempts"][0]["selected"] == "csv-stats"
    assert r["summary"]["failed"] == 1
    with pytest.raises(ValueError):
        run_trigger_tests(EXAMPLES / "csv-stats" / "data")


def test_summarize_rates():
    s = summarize({"cases": [{"model": "a", "runs": 2, "passed": 1, "pass_rate": 0.5}], "triggers": [{"model": "a", "runs": 1, "passed": 1, "pass_rate": 1.0}]})
    assert s["passed"] == 1 and s["total"] == 2 and s["pass_rate"] == pytest.approx(0.6667, abs=1e-3)


def test_store_roundtrip(tmp_path):
    home = tmp_path / "h"
    r1 = run_tests(EXAMPLES / "commit-msg")
    r2 = run_tests(EXAMPLES / "csv-stats")
    r2["created_at"] = "2999-01-01T00:00:00Z"
    store.save_result(r1, home)
    store.save_result(r2, home)
    runs = store.list_results(home)
    assert runs[0]["run_id"] == r2["run_id"] and len(runs) == 2
    assert store.load_result("latest", home)["run_id"] == r2["run_id"]
    assert store.load_result(r1["run_id"][:22], home, skill="commit-msg")["run_id"] == r1["run_id"]
    assert store.list_results(home, skill="commit-msg")[0]["skill"] == "commit-msg"
    with pytest.raises(FileNotFoundError):
        store.load_result("zzz", home)
    with pytest.raises(FileNotFoundError):
        store.load_result("latest", tmp_path / "empty")


def test_compare_statuses(tmp_path):
    base = run_tests(EXAMPLES / "csv-stats")
    cur = json.loads(json.dumps(base))
    cur["cases"][0]["pass_rate"] = 0.0
    cur["cases"][1]["pass_rate"] = 0.9
    cur["cases"].pop()
    cur["triggers"].append({**cur["triggers"][0], "id": "brand-new"})
    d = compare(cur, base)
    st = {r["id"]: r["status"] for r in d["rows"]}
    assert st["summarize-sales"] == "regressed" and st["unrelated-question"] == "removed" and st["brand-new"] == "new"
    assert d["summary"]["regression"]
    assert compare(cur, base, tolerance=1.0)["summary"]["regression"] is False
    p = save_baseline(base, default_baseline_path("csv-stats", tmp_path))
    assert p.name == "csv-stats.json" and p.parent.name == "baselines"


def test_junit_xml():
    xml = junit_xml(run_tests(EXAMPLES / "pdf-helper"))
    root = ET.fromstring(xml.split("\n", 1)[1])
    suite = root.find("testsuite")
    assert suite.get("tests") == "3" and suite.get("failures") == "2"
    fail = suite.find("testcase/failure")
    assert "uses_skill" in fail.text


def test_write_report(tmp_path):
    r = run_tests(EXAMPLES / "pdf-helper")
    r["skill"]["description"] = "<" + "/script><b>x"
    idx = write_report([r], tmp_path / "rep", [compare(r, r)])
    out = idx.parent
    for f in ("index.html", "app.js", "style.css", "sw.js", "manifest.webmanifest", "data.js", "icons/icon-192.png", "icons/icon-512.png", "icons/icon.svg"):
        assert (out / f).is_file(), f
    data = (out / "data.js").read_text(encoding="utf-8")
    assert data.startswith("window.SKILLAB_DATA = ") and "<" + "/script>" not in data
    payload = json.loads(data[len("window.SKILLAB_DATA = ") : -2])
    assert payload["runs"][0]["run_id"] == r["run_id"] and payload["diffs"]


def test_dashboard_html_is_well_formed():
    from importlib import resources

    html = (resources.files("skillab_test") / "web" / "index.html").read_text(encoding="utf-8")
    assert '<script src="data.js"></script>' in html and '<script src="app.js"></script>' in html
    assert 'rel="manifest"' in html and 'name="viewport"' in html
    css = (resources.files("skillab_test") / "web" / "style.css").read_text(encoding="utf-8")
    assert "[hidden]" in css and "@media" in css
    sw = (resources.files("skillab_test") / "web" / "sw.js").read_text(encoding="utf-8")
    for name in ("index.html", "style.css", "app.js", "manifest.webmanifest", "icons/icon-192.png"):
        assert name in sw
