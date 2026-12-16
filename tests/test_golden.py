"""Golden-set evals: rubric parsing, checks, scoring, baseline threshold, gate and the CLI, all offline."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from conftest import EXAMPLES, make_skill
from typer.testing import CliRunner

from skillab_test import golden as G
from skillab_test.cli import app

runner = CliRunner()
GOLDEN = EXAMPLES / "golden" / "golden.yaml"


def crit(kind, value=None, weight=1.0, **kw):
    return G.Criterion(id=kw.pop("id", kind), kind=kind, weight=weight, value=value, **kw)


@pytest.mark.parametrize("kind,value,text,ok", [
    ("contains", ["Summary:", "Next"], "Summary: x\nNext options", True),
    ("contains", "missing", "Summary", False),
    ("contains_any", ["foo", "summary"], "SUMMARY here", True),
    ("not_contains", ["WIP"], "all good", True),
    ("not_contains", ["WIP"], "wip commit", False),
    ("regex", r"^feat(\(\w+\))?: ", "intro\nfeat(auth): add login", True),
    ("not_regex", r"TODO", "done", True),
    ("min_words", 3, "one two", False),
    ("max_words", 3, "one two", True),
    ("code_block", "python", "~~~python\nx=1\n~~~", True),
    ("code_block", "mermaid", "~~~python\nx=1\n~~~", False),
    ("code_block", None, "no fences", False),
])
def test_deterministic_checks(kind, value, text, ok):
    assert G.check(crit(kind, value), text, "p", None)[0] is ok


def test_judge_check_and_score_weights():
    r = G.Rubric(skill="s", inputs=[{"id": "a", "prompt": "p"}, {"id": "b", "prompt": "q"}], criteria=[
        crit("contains", "yes", 3, id="c1"), crit("contains", "no", 1, id="c2"), crit("min_words", 1, 1, id="c3", inputs=["b"])])
    e = G.score_output(r, r.inputs[0], "yes", None)
    assert e["score"] == 75.0 and [c["id"] for c in e["checks"]] == ["c1", "c2"]
    assert G.score_output(r, r.inputs[1], "yes", None)["score"] == 80.0
    assert G.check(crit("judge", "anything at all"), "x", "p", None) == (False, "no judge configured")


class Canned:
    label = "canned:test"

    def __init__(self, reply):
        self.reply = reply

    def chat(self, messages, gen, json_mode=False):
        return self.reply

    def info(self):
        return {"label": self.label}


@pytest.mark.parametrize("reply,ok", [('{"reason": "fine", "pass": true}', True), ('sure {"pass": "false"}', False), ("not json", False), ('{"reason": "x"}', False)])
def test_rubric_judge_parsing(reply, ok):
    assert G.RubricJudge(Canned(reply), G.DEFAULT_GEN).grade("crit", "p", "out")[0] is ok


def test_validate_rubric_reports_problems():
    r = G.parse_rubric({"skill": "s", "inputs": ["p"], "criteria": [{"kind": "judge", "value": "ok"}, {"kind": "bogus"}, {"kind": "regex", "value": "("}]})
    probs = " | ".join(G.validate_rubric(r))
    for needle in ("unknown kind", "bad regex", "at least 3 words"):
        assert needle in probs
    only_judge = G.parse_rubric({"skill": "s", "inputs": ["p"], "criteria": [{"kind": "judge", "value": "says a b c"}] * 3})
    assert any("deterministic" in p for p in G.validate_rubric(only_judge))
    with pytest.raises(G.GoldenError):
        G.parse_rubric({"skill": "s", "typo": 1})


def test_threshold_and_gate():
    assert G.percentile([10, 20, 30, 40, 50], 25) == 20
    assert G.threshold_from([10, 20, 30, 40, 50]) == 40.0  # floor wins
    assert G.threshold_from([80, 90, 100, 70]) == 72.5
    base = {"threshold": {"value": 60.0, "regression_tolerance": 10.0}, "skills": {"old": 90.0}}
    base["skills"]["weak"] = 50.0
    v = G.gate({"skills": [{"skill": "new", "score": 65.0}, {"skill": "old", "score": 75.0}, {"skill": "bad", "score": 30.0},
                           {"skill": "weak", "score": 45.0}]}, base)
    assert [x["passed"] for x in v["skills"]] == [True, False, False, True] and not v["passed"]
    assert "regressed" in v["skills"][1]["reasons"][0]


def test_ollama_model_sends_seed_and_options(monkeypatch):
    seen = {}

    def fake_post(url, body, timeout=900.0):
        seen.update(url=url, body=body)
        return {"message": {"content": "hi"}}

    monkeypatch.setattr(G, "_post", fake_post)
    m = G.make_model("ollama:qwen2.5:1.5b")
    assert m.chat([{"role": "user", "content": "x"}], {"seed": 7, "temperature": 0.0, "num_ctx": 4096, "max_tokens": 10}, json_mode=True) == "hi"
    assert seen["url"].endswith("/api/chat") and seen["body"]["model"] == "qwen2.5:1.5b" and seen["body"]["format"] == "json"
    assert seen["body"]["options"] == {"temperature": 0.0, "seed": 7, "num_ctx": 4096, "num_predict": 10}


def test_fake_model_returns_example_output():
    sys_prompt = "## Example output\n\n~~~text\nSummary: ok\n~~~\n## Next"
    assert G.FakeModel().chat([{"role": "system", "content": sys_prompt}], {}) == "Summary: ok"


def test_cli_validate_run_baseline_gate(tmp_path):
    out, base = tmp_path / "r.json", tmp_path / "b.json"
    assert runner.invoke(app, ["golden", "validate", "--golden", str(GOLDEN)]).exit_code == 0
    res = runner.invoke(app, ["golden", "run", "--golden", str(GOLDEN), "--out", str(out)])
    assert res.exit_code == 0, res.output
    data = json.loads(out.read_text())
    assert data["kind"] == "skillab-golden-results" and set(data["summary"]["skills"]) == {"commit-msg", "csv-stats"}
    assert data["judge_controls"]["false_passes"] == 0
    res = runner.invoke(app, ["golden", "baseline", str(out), "--golden", str(GOLDEN), "--out", str(base)])
    assert res.exit_code == 0, res.output
    b = json.loads(base.read_text())
    assert b["kind"] == "skillab-golden-baseline" and b["threshold"]["value"] >= 40
    assert runner.invoke(app, ["golden", "score", str(out), "--rescore", "--golden", str(GOLDEN)]).exit_code == 0
    # commit-msg is a golden skill: it passes at its own baseline score, and fails once the baseline is far above it
    gate = ["golden", "gate", "--golden", str(GOLDEN), "--baseline", str(base), "--skill", "commit-msg", "--out", str(tmp_path / "g.json")]
    assert runner.invoke(app, gate).exit_code == 0
    b["skills"]["commit-msg"] = 100.0
    base.write_text(json.dumps(b))
    res = runner.invoke(app, gate)
    assert res.exit_code == 1 and "FAIL commit-msg" in res.output
    res = runner.invoke(app, ["golden", "gate", "--golden", str(GOLDEN), "--baseline", str(base), "--skill", "nope"])
    assert res.exit_code == 1 and "no rubric" in res.output


def test_init_scaffold_is_valid(tmp_path):
    d = make_skill(tmp_path, "tidy-notes", "Cleans up meeting notes. Use when notes are messy.")
    res = runner.invoke(app, ["golden", "init", str(d), "--out", str(tmp_path / "r.yaml")])
    assert res.exit_code == 0
    r = G.parse_rubric(yaml.safe_load((tmp_path / "r.yaml").read_text()))
    assert r.skill == "tidy-notes" and G.validate_rubric(r) == []


class Cycling:
    label = "cycling:test"

    def __init__(self, replies):
        self.replies, self.seeds = list(replies), []

    def chat(self, messages, gen, json_mode=False):
        self.seeds.append(gen["seed"])
        return self.replies[(len(self.seeds) - 1) % len(self.replies)]

    def info(self):
        return {"label": self.label}


def test_samples_average_and_spread_widen_tolerance(tmp_path):
    d = make_skill(tmp_path, "s", "A skill for tests.")
    r = G.Rubric(skill="s", inputs=[{"id": "a", "prompt": "p"}], criteria=[crit("contains", "yes", id="c1"), crit("contains", "ok", id="c2")])
    m = Cycling(["yes ok", "yes", "nothing"])
    out = G.run_skill(r, d, m, None, dict(G.DEFAULT_GEN, seed=10, samples=3))
    assert m.seeds == [10, 11, 12]
    assert out["sample_scores"] == [100.0, 50.0, 0.0] and out["score"] == 50.0 and out["spread"] == 100.0
    assert len(out["inputs"][0]["samples"]) == 3
    base = {"threshold": {"value": 60.0, "regression_tolerance": 15.0}, "skills": {"s": 80.0}, "spread": {"s": 40.0}}
    assert G.gate({"skills": [{"skill": "s", "score": 45.0}]}, base)["passed"]  # within the 40-point spread
    assert not G.gate({"skills": [{"skill": "s", "score": 35.0}]}, base)["passed"]


def _golden_tree(root, rel="skills/evals/golden"):
    dst = root / rel
    dst.mkdir(parents=True)
    (dst / "golden.yaml").write_text(
        "version: 1\nrubrics: ../rubrics\nskills_root: ../..\nskills:\n  - {id: commit-msg, tier: coding}\n", encoding="utf-8")
    (dst.parent / "rubrics").mkdir()
    (dst.parent / "rubrics" / "commit-msg.yaml").write_text((EXAMPLES / "golden" / "rubrics" / "commit-msg.yaml").read_text(encoding="utf-8"), encoding="utf-8")
    make_skill(root / "skills" / "skills" / "coding" / "git", "commit-msg", "Write commit messages")
    return dst / "golden.yaml"


def test_resolve_golden_path_from_any_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("SKILLAB_GOLDEN_PATH", raising=False)
    root = tmp_path / "SkilLab"
    g = _golden_tree(root).resolve()
    deep = root / "router" / "src"
    deep.mkdir(parents=True)
    # unified repo root, a subfolder (walk up), and inside the skills checkout
    for where in (root, deep, root / "skills"):
        monkeypatch.chdir(where)
        assert G.resolve_golden_path().resolve() == g
    # explicit --golden wins, even if relative
    monkeypatch.chdir(root)
    assert G.resolve_golden_path("x/golden.yaml") == Path("x/golden.yaml")
    # env var beats discovery
    monkeypatch.setenv("SKILLAB_GOLDEN_PATH", str(GOLDEN))
    assert G.resolve_golden_path() == GOLDEN
    monkeypatch.delenv("SKILLAB_GOLDEN_PATH")
    # package-location fallback: nothing in cwd or its parents
    empty = tmp_path / "elsewhere"
    empty.mkdir()
    monkeypatch.chdir(empty)
    fake_pkg = root / "test" / "src" / "skillab_test" / "golden.py"
    monkeypatch.setattr(G, "__file__", str(fake_pkg))
    assert G.resolve_golden_path().resolve() == g


def test_cli_golden_validate_from_unified_root(tmp_path, monkeypatch):
    monkeypatch.delenv("SKILLAB_GOLDEN_PATH", raising=False)
    root = tmp_path / "SkilLab"
    _golden_tree(root)
    monkeypatch.chdir(root)
    res = runner.invoke(app, ["golden", "validate"])
    assert res.exit_code == 0, res.output
    assert "FAIL" not in res.output
