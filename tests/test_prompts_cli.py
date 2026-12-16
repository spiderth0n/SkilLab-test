from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import REPO
from typer.testing import CliRunner

from skillab_test import __version__
from skillab_test.cli import app
from skillab_test.prompts import choose, init_skill, wizard
from skillab_test.runner import run_tests

runner = CliRunner()


def feed(*answers):
    it = iter(answers)
    return lambda prompt: next(it)


def test_choose_number_default_free_text_and_retry():
    out = []
    assert choose("Q?", ["a", "b"], input_fn=feed("2"), print_fn=out.append) == (1, "b")
    assert "  1. a  (default)" in out
    assert choose("Q?", ["a", "b"], input_fn=feed(""), print_fn=out.append) == (0, "a")
    assert choose("Q?", ["a", "b"], input_fn=feed("something else"), print_fn=out.append) == (None, "something else")
    assert choose("Q?", ["a", "b"], input_fn=feed("7", "1"), print_fn=out.append) == (0, "a")
    assert choose("Q?", ["a"], input_fn=feed("free", "1"), print_fn=out.append, allow_free_text=False) == (0, "a")


def test_choose_eof_uses_default():
    def eof(_):
        raise EOFError

    assert choose("Q?", ["a", "b"], default=2, input_fn=eof, print_fn=lambda s: None) == (1, "b")


def test_wizard_and_generated_skill_passes(tmp_path):
    info = wizard(tmp_path / "word-count", input_fn=feed("", "2", "1", "", "1", ""), print_fn=lambda s: None)
    assert info["template"] == "script" and len(info["files"]) == 3
    r = run_tests(tmp_path / "word-count")
    assert r["summary"]["failed"] == 0, r["cases"][0]["attempts"][0]["checks"]


def test_wizard_free_text_everywhere(tmp_path):
    info = wizard(
        tmp_path / "x",
        input_fn=feed("tidy-up", "it deletes old logs", "Removes old log files. Use when asked to delete logs.", "Delete old logs now", "Tell me a joke"),
        print_fn=lambda s: None,
    )
    assert info["template"] == "destructive" and info["name"] == "tidy-up"
    text = (tmp_path / "x" / "SKILL.md").read_text(encoding="utf-8")
    assert "Removes old log files" in text and "confirm" in text


def test_init_skill_refuses_overwrite(tmp_path):
    init_skill(tmp_path / "a", "a", "d", "basic", "p", "n")
    with pytest.raises(FileExistsError):
        init_skill(tmp_path / "a", "a", "d", "basic", "p", "n")
    with pytest.raises(ValueError):
        init_skill(tmp_path / "b", "b", "d", "weird", "p", "n")


def test_cli_version_and_help():
    assert __version__ in runner.invoke(app, ["--version"]).output
    assert "test" in runner.invoke(app, ["--help"]).output


def test_cli_test_exit_codes(tmp_path, monkeypatch):
    monkeypatch.chdir(REPO)
    ok = runner.invoke(app, ["test", "examples/csv-stats"])
    assert ok.exit_code == 0 and "PASS" in ok.output and "Next options:" in ok.output
    bad = runner.invoke(app, ["test", "examples/pdf-helper"])
    assert bad.exit_code == 1 and "tighten description" in bad.output
    assert runner.invoke(app, ["test", "examples/pdf-helper", "--fail-on", "never"]).exit_code == 0
    assert runner.invoke(app, ["test", "examples/pdf-helper", "--min-pass-rate", "0.3"]).exit_code == 0
    assert runner.invoke(app, ["test", "examples/pdf-helper", "--min-pass-rate", "0.5"]).exit_code == 1
    assert runner.invoke(app, ["test", "nope"]).exit_code == 2
    assert runner.invoke(app, ["test", "examples/csv-stats", "--fail-on", "maybe"]).exit_code == 2
    assert runner.invoke(app, ["test", "examples/csv-stats", "-m", "grok"]).exit_code == 2


def test_cli_outputs(tmp_path, monkeypatch):
    monkeypatch.chdir(REPO)
    res = runner.invoke(
        app,
        ["test", "examples/commit-msg", "--json", "--junit", str(tmp_path / "j.xml"), "--json-out", str(tmp_path / "r.json"), "--report", str(tmp_path / "rep"), "--save-baseline"],
    )
    env = json.loads(res.output)
    assert env["ok"] and env["suggestions"] and "result" not in env["data"]
    assert (tmp_path / "j.xml").is_file() and (tmp_path / "rep" / "index.html").is_file()
    assert json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))["cases"][0]["attempts"][0]["trace"]["steps"]
    assert Path(env["data"]["baseline"]).is_file()


def test_cli_regression_gate(tmp_path, monkeypatch):
    monkeypatch.chdir(REPO)
    base = tmp_path / "base.json"
    runner.invoke(app, ["test", "examples/csv-stats", "--json-out", str(base)])
    assert runner.invoke(app, ["test", "examples/csv-stats", "--baseline", str(base), "--fail-on", "regression"]).exit_code == 0
    # a failing skill with no regression vs its own baseline passes the regression gate
    pdf = tmp_path / "pdf.json"
    runner.invoke(app, ["test", "examples/pdf-helper", "--json-out", str(pdf)])
    assert runner.invoke(app, ["test", "examples/pdf-helper", "--baseline", str(pdf), "--fail-on", "regression"]).exit_code == 0
    assert runner.invoke(app, ["test", "examples/pdf-helper", "--fail-on", "regression"]).exit_code == 2


def test_cli_regression_detected(tmp_path, monkeypatch):
    monkeypatch.chdir(REPO)
    base = tmp_path / "pdf.json"
    runner.invoke(app, ["test", "examples/pdf-helper", "--json-out", str(base)])
    data = json.loads(base.read_text(encoding="utf-8"))
    for e in data["cases"]:
        e["pass_rate"] = 1.0
    base.write_text(json.dumps(data), encoding="utf-8")
    res = runner.invoke(app, ["test", "examples/pdf-helper", "--baseline", str(base), "--fail-on", "regression"])
    assert res.exit_code == 1 and "REGRESSION" in res.output


def test_cli_other_commands(tmp_path, monkeypatch):
    monkeypatch.chdir(REPO)
    assert runner.invoke(app, ["trigger", "examples"]).exit_code == 1
    assert runner.invoke(app, ["trigger", "examples", "--junit", str(tmp_path / "t.xml")]).exit_code == 1 and (tmp_path / "t.xml").is_file()
    assert runner.invoke(app, ["trigger", "nowhere"]).exit_code == 2
    runner.invoke(app, ["test", "examples/pdf-helper"])
    assert "first failing step" in runner.invoke(app, ["explain", "1"]).output
    assert runner.invoke(app, ["results"]).exit_code == 0
    assert runner.invoke(app, ["show"]).exit_code == 0
    assert runner.invoke(app, ["suggest"]).exit_code == 0
    assert "csv-stats" in runner.invoke(app, ["skills"]).output
    assert runner.invoke(app, ["baseline"]).exit_code == 0
    assert runner.invoke(app, ["compare"]).exit_code == 0
    assert runner.invoke(app, ["report", "--out", str(tmp_path / "rep")]).exit_code == 0
    assert "warning" in runner.invoke(app, ["lint", "examples/pdf-helper"]).output
    assert "page-count" in runner.invoke(app, ["chat", "--once", "why did case 2 fail?"]).output
    chat = runner.invoke(app, ["chat"], input="list skills\n1\nquit\n")
    assert "csv-stats" in chat.output and "Bye!" in chat.output


def test_cli_init_and_demo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    res = runner.invoke(app, ["init", "notes", "--yes", "--template", "script"])
    assert res.exit_code == 0 and (tmp_path / "notes" / "scripts" / "main.py").is_file()
    assert runner.invoke(app, ["init", "notes", "--yes"]).exit_code == 2
    res = runner.invoke(app, ["init", "wiz"], input="\n3\n1\n\n1\n")
    assert res.exit_code == 0 and (tmp_path / "wiz" / "scripts" / "apply.py").is_file()
    res = runner.invoke(app, ["demo", "--examples", str(REPO / "examples"), "--out", str(tmp_path / "demo")])
    assert res.exit_code == 0 and "33% -> 100%" in res.output
    assert (tmp_path / "demo" / "data.js").is_file()
