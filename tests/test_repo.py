"""Repo-level checks: generated files are fresh, integration files are valid, and action.yml works."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from conftest import REPO

from skillab_test.skill import lint_skill, load_skill

sys.path.insert(0, str(REPO / "scripts"))
import gen_integrations  # noqa: E402


def test_generated_files_are_fresh():
    for path, text in gen_integrations.outputs().items():
        assert path.read_text(encoding="utf-8") == text, f"{path.name} is stale: run python scripts/gen_integrations.py"


def test_replin_manifest_matches_mcp_tools():
    from skillab_test.mcp_server import TOOLS

    m = json.loads((REPO / "replin.manifest.json").read_text(encoding="utf-8"))
    assert [t["name"] for t in m["tools"]] == [t["name"] for t in TOOLS]
    assert m["args"] == ["-m", "skillab_test.mcp_server"]


@pytest.mark.parametrize("rel", ["claude/claude_desktop_config.json", "claude/.mcp.json", "cursor/.cursor/mcp.json", "gemini/settings.json", "generic/mcp.json"])
def test_mcp_configs(rel):
    cfg = json.loads((REPO / "integrations" / rel).read_text(encoding="utf-8"))
    assert cfg["mcpServers"]["skillab-test"]["command"] == "skillab-test-mcp"


def test_codex_toml_and_docs():
    import tomllib

    cfg = tomllib.loads((REPO / "integrations" / "codex" / "config.toml").read_text(encoding="utf-8"))
    assert cfg["mcp_servers"]["skillab-test"]["command"] == "skillab-test-mcp"
    for rel in ("AGENTS.md", "README.md", "grok/README.md", "chatgpt/README.md", "gemini/GEMINI.md", "cursor/.cursor/rules/skillab-test.mdc"):
        assert "skillab-test" in (REPO / "integrations" / rel).read_text(encoding="utf-8")


def test_claude_skill_is_a_valid_skill():
    s = load_skill(REPO / "integrations" / "claude" / "skillab-test")
    assert s.name == "skillab-test"
    assert [w for w in lint_skill(s) if "cases.yaml" not in w] == []


def test_workflows_cover_three_oses():
    ci = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    matrix = ci["jobs"]["test"]["strategy"]["matrix"]
    assert set(matrix["os"]) == {"ubuntu-latest", "macos-latest", "windows-latest"}
    assert matrix["python"] == ["3.11", "3.12", "3.13"]
    pages = yaml.safe_load((REPO / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8"))
    assert "deploy" in pages["jobs"]


def _action_script() -> str:
    action = yaml.safe_load((REPO / "action.yml").read_text(encoding="utf-8"))
    assert action["runs"]["using"] == "composite"
    assert {"skill", "models", "baseline", "fail-on", "min-pass-rate"} <= set(action["inputs"])
    return next(s for s in action["runs"]["steps"] if s.get("id") == "run")["run"]


@pytest.mark.skipif(os.name == "nt" or not shutil.which("bash"), reason="the action runs with bash on GitHub runners; tested on POSIX here")
@pytest.mark.parametrize(
    "skill,baseline,expected",
    [
        ("examples/csv-stats", "examples/baselines/csv-stats.json", 0),
        ("examples/pdf-helper", "examples/baselines/pdf-helper-tightened.json", 1),
        ("examples/pdf-helper", "", 1),
        ("examples/commit-msg", "", 0),
    ],
)
def test_action_script(tmp_path, skill, baseline, expected):
    out = tmp_path / "gh_output"
    env = {
        **os.environ,
        "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""),
        "SKILL": str(REPO / skill), "MODELS": "fake", "RUNS": "", "BASELINE": str(REPO / baseline) if baseline else "",
        "FAIL_ON": "auto", "MIN_RATE": "", "JUDGE": "", "JUNIT": "j.xml", "REPORT": "rep", "GITHUB_OUTPUT": str(out),
    }
    proc = subprocess.run(["bash", "-c", _action_script()], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == expected, proc.stdout + proc.stderr
    assert "pass-rate=" in out.read_text() and (tmp_path / "j.xml").is_file() and (tmp_path / "rep" / "index.html").is_file()
