from __future__ import annotations

from pathlib import Path

from conftest import EXAMPLES, REPO, make_skill

from skillab_test import suggestions as sg
from skillab_test.runner import run_tests
from skillab_test.service import Service


def test_suggest_description_skips_negative_words():
    d = sg.suggest_description("Helps with documents.", ["Extract text from a.pdf", "pages in b.pdf"], ["Write text poems"])
    assert d == "Helps with documents. Use when the user mentions pdf, extract or pages."
    assert sg.suggest_description("x", [], []) is None


def test_for_result_failing_and_passing():
    bad = sg.for_result(run_tests(EXAMPLES / "pdf-helper"))
    assert bad[0] == "explain case extract-text"
    assert bad[1] == "rerun failed cases: extract-text,page-count"
    assert any(s.startswith("tighten description: Helps with documents. Use when") for s in bad)
    good = sg.for_result(run_tests(EXAMPLES / "csv-stats"), baseline_exists=True)
    assert "compare with baseline" in good and "open the report" in good


def test_negative_case_suggestion(tmp_path):
    d = make_skill(tmp_path, "greeter", "Greets people warmly by name. Use when asked to greet someone.",
                   cases="cases:\n  - prompt: please greet people named Ann warmly\n    expect: {uses_skill: true}\n")
    s = sg.for_result(run_tests(d))
    assert any(x.startswith("add a negative trigger case") for x in s)


def test_compare_and_list_suggestions():
    assert sg.for_compare({"rows": [{"id": "a", "status": "regressed"}]})[0] == "explain case a"
    assert sg.for_compare({"rows": [{"id": "a", "status": "same"}]})[0] == "save this run as baseline"
    assert "skillab-test demo" in " ".join(sg.for_list([]))
    assert sg.for_lint(["description is very short"], "x")[0].startswith("tighten")


def test_every_action_returns_suggestions(svc: Service, tmp_path):
    envs = [
        svc.list_skills(),
        svc.results(),
        svc.suggest(),
        svc.test("csv-stats"),
        svc.test("pdf"),
        svc.explain(),
        svc.explain(case="2"),
        svc.save_baseline(),
        svc.compare(),
        svc.trigger("examples"),
        svc.get_result("latest"),
        svc.lint("pdf-helper"),
        svc.report(out=str(tmp_path / "rep")),
        svc.chat("help"),
        svc.test("does-not-exist"),
        svc.compare(baseline=str(tmp_path / "missing.json")),
    ]
    for env in envs:
        assert set(env) >= {"ok", "action", "data", "suggestions", "error"}
        assert env["suggestions"], env["action"]
    assert envs[-2]["ok"] is False and "cannot find skill" in envs[-2]["error"]


def test_failed_only_and_explain(svc: Service):
    svc.test("pdf-helper")
    env = svc.test("pdf-helper", failed_only=True)
    assert [e["id"] for e in env["data"]["entries"]] == ["extract-text", "page-count"]
    ex = svc.explain(case="1")
    assert ex["data"]["id"] == "extract-text" and ex["data"]["first_failing_step"] == 1
    assert "never loaded the skill" in ex["data"]["advice"]
    assert ex["data"]["trace_outline"][0].startswith("#1 model: answer:")
    assert svc.explain(case="nope")["ok"] is False
    svc.test("csv-stats")
    assert svc.test("csv-stats", failed_only=True)["data"]["message"] == "the last run had no failing cases"


def test_baseline_flow_and_regression(svc: Service, tmp_path):
    assert svc.compare()["ok"] is False
    svc.test("csv-stats")
    saved = svc.save_baseline()
    assert Path(saved["data"]["saved_to"]).is_file()
    assert svc.compare()["data"]["summary"]["regression"] is False
    env = svc.test("csv-stats", baseline="auto")
    assert env["data"]["diff"]["summary"]["same"] == 5
    assert svc.test("csv-stats", baseline=str(tmp_path / "none.json"))["ok"] is False


def test_find_skill_and_trigger_explain(svc: Service):
    assert svc.find_skill("pdf").name == "pdf-helper"
    assert svc.find_skill("examples/csv-stats").name == "csv-stats"
    svc.trigger("examples")
    ex = svc.explain(case="pdf")
    assert ex["data"]["kind"] == "trigger" and ex["data"]["selected"] is None
    assert "picked the wrong skill" in ex["data"]["advice"]


def test_report_and_junit(svc: Service, tmp_path):
    env = svc.test("commit-msg", junit=str(tmp_path / "j.xml"))
    assert Path(env["data"]["junit"]).is_file()
    rep = svc.report(out=str(tmp_path / "r"))
    assert rep["ok"] and Path(rep["data"]["index"]).is_file()
    empty = Service(home=tmp_path / "nothing", root=REPO)
    assert empty.report(out=str(tmp_path / "r2"))["ok"] is False
