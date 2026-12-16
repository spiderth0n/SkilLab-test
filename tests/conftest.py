from __future__ import annotations

from pathlib import Path

import pytest

from skillab_test.service import Service

REPO = Path(__file__).resolve().parents[1]
EXAMPLES = REPO / "examples"


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("SKILLAB_HOME", str(tmp_path / "home"))
    for var in ("OPENAI_API_KEY", "XAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "SKILLAB_BASE_URL", "SKILLAB_CHAT_MODEL", "SKILLAB_API_TOKEN"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def svc(tmp_path) -> Service:
    return Service(home=tmp_path / "home", root=REPO)


def make_skill(root: Path, name: str, description: str, body: str = "Do the thing.", cases: str | None = None, files: dict | None = None) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n\n{body}\n", encoding="utf-8")
    if cases is not None:
        (d / "cases.yaml").write_text(cases, encoding="utf-8")
    for rel, content in (files or {}).items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return d
