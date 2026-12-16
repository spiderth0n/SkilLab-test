from __future__ import annotations

import pytest
from conftest import EXAMPLES, make_skill

from skillab_test.cases import CaseError, load_cases, parse_cases
from skillab_test.skill import SkillError, discover_skills, lint_skill, load_skill, parse_skill_md


def test_parse_frontmatter_crlf_and_bom():
    meta, body = parse_skill_md("\ufeff---\r\nname: a\r\ndescription: b\r\n---\r\n# Hi\r\n")
    assert meta == {"name": "a", "description": "b"}
    assert body.startswith("# Hi")


@pytest.mark.parametrize("text", ["no frontmatter", "---\n: : :\n---\n", "---\n- a\n- b\n---\nx"])
def test_bad_frontmatter(text):
    with pytest.raises(SkillError):
        parse_skill_md(text)


def test_load_skill_and_files(tmp_path):
    d = make_skill(tmp_path, "demo", "Does demo things. Use when asked.", files={"scripts/run.py": "print(1)", "__pycache__/x.pyc": ""})
    s = load_skill(d / "SKILL.md")
    assert s.name == "demo"
    assert s.files() == ["SKILL.md", "scripts/run.py"]
    assert s.scripts == ["scripts/run.py"]
    assert "print" in s.read_resource("scripts/run.py")


def test_missing_description(tmp_path):
    d = tmp_path / "x"
    d.mkdir()
    (d / "SKILL.md").write_text("---\nname: x\n---\nbody", encoding="utf-8")
    with pytest.raises(SkillError, match="description"):
        load_skill(d)
    with pytest.raises(SkillError):
        load_skill(tmp_path / "nope")


def test_name_defaults_to_folder(tmp_path):
    d = tmp_path / "folder-name"
    d.mkdir()
    (d / "SKILL.md").write_text("---\ndescription: hello there\n---\nx", encoding="utf-8")
    assert load_skill(d).name == "folder-name"


def test_resolve_refuses_escape(tmp_path):
    s = load_skill(make_skill(tmp_path, "a", "d"))
    with pytest.raises(SkillError):
        s.resolve("../../etc/passwd")
    with pytest.raises(SkillError):
        s.read_resource("missing.txt")


def test_discover_examples():
    names = [s.name for s in discover_skills(EXAMPLES)]
    assert names == ["commit-msg", "csv-stats", "pdf-helper", "safe-cleanup"]
    assert [s.name for s in discover_skills(EXAMPLES / "csv-stats")] == ["csv-stats"]


def test_lint_flags_vague_description():
    warnings = lint_skill(load_skill(EXAMPLES / "pdf-helper"))
    assert any("very short" in w for w in warnings)
    assert any("when to use" in w for w in warnings)
    assert lint_skill(load_skill(EXAMPLES / "csv-stats")) == []


def test_lint_missing_script(tmp_path):
    s = load_skill(make_skill(tmp_path, "Bad_Name", "Short.", body="Run scripts/gone.py"))
    w = " ".join(lint_skill(s))
    assert "kebab-case" in w and "scripts/gone.py" in w and "cases.yaml" in w


def test_parse_cases_full():
    cf = parse_cases(
        {
            "defaults": {"models": "fake", "runs": 2},
            "cases": [{"id": "a", "prompt": "p", "expect": {"uses_skill": True}, "expect_not": {"output_contains": "x"}, "user_reply": "no"}],
            "triggers": [{"prompt": "q", "expect_skill": None}],
        }
    )
    assert cf.defaults["models"] == ["fake"]
    assert cf.cases[0].user_reply == "no"
    assert cf.triggers[0].id == "trigger-1" and cf.triggers[0].expect_skill is None


def test_cases_list_form_and_auto_ids():
    cf = parse_cases([{"prompt": "a", "expect": {"uses_skill": True}}, {"prompt": "b", "expect": {"uses_skill": False}}])
    assert [c.id for c in cf.cases] == ["case-1", "case-2"]


@pytest.mark.parametrize(
    "data,msg",
    [
        ({"cases": [{"prompt": "p", "expect": {"nope": 1}}]}, "unknown check"),
        ({"cases": [{"prompt": "p", "expect_not": {"judge": "x"}}]}, "cannot be used"),
        ({"cases": [{"prompt": "p"}]}, "no expect"),
        ({"cases": [{"expect": {"uses_skill": True}}]}, "needs a 'prompt'"),
        ({"cases": [{"id": "a", "prompt": "p", "expect": {"uses_skill": True}}, {"id": "a", "prompt": "q", "expect": {"uses_skill": True}}]}, "duplicate"),
        ({"triggers": [{"prompt": "p"}]}, "expect_skill"),
        ({"defaults": {"colour": 1}}, "unknown key"),
        ({"cases": [{"prompt": "p", "expect": {"max_steps": "3"}}]}, "integer"),
        ("text", "mapping"),
    ],
)
def test_case_errors(data, msg):
    with pytest.raises(CaseError, match=msg):
        parse_cases(data)


def test_load_cases_from_dir_and_errors(tmp_path):
    assert len(load_cases(EXAMPLES / "csv-stats").cases) == 3
    with pytest.raises(CaseError):
        load_cases(tmp_path)
    (tmp_path / "cases.yaml").write_text("cases: [unclosed", encoding="utf-8")
    with pytest.raises(CaseError, match="invalid YAML"):
        load_cases(tmp_path)
