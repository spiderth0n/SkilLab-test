"""Where results live: <home>/runs/<run_id>.json, where home is SKILLAB_HOME or ./.skillab."""

from __future__ import annotations

import json
import os
from pathlib import Path


def home(base: str | Path | None = None) -> Path:
    if base:
        return Path(base)
    env = os.environ.get("SKILLAB_HOME")
    return Path(env) if env else Path.cwd() / ".skillab"


def runs_dir(base: str | Path | None = None) -> Path:
    return home(base) / "runs"


def save_result(result: dict, base: str | Path | None = None) -> Path:
    d = runs_dir(base)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{result['run_id']}.json"
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return path


def _brief(result: dict, path: Path) -> dict:
    s = result.get("summary", {})
    return {
        "run_id": result.get("run_id"),
        "kind": result.get("kind"),
        "skill": result.get("skill", {}).get("name"),
        "created_at": result.get("created_at"),
        "created_ns": result.get("created_ns", 0),
        "models": result.get("models", []),
        "pass_rate": s.get("pass_rate"),
        "passed": s.get("passed"),
        "total": s.get("total"),
        "path": path.as_posix(),
    }


def list_results(base: str | Path | None = None, limit: int = 20, skill: str | None = None) -> list[dict]:
    d = runs_dir(base)
    if not d.is_dir():
        return []
    out = []
    for p in d.glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if skill and data.get("skill", {}).get("name") != skill:
            continue
        out.append(_brief(data, p))
    out.sort(key=lambda r: (r["created_at"] or "", r["created_ns"] or 0, r["run_id"] or ""), reverse=True)
    return out[:limit]


def load_result(ref: str | Path = "latest", base: str | Path | None = None, skill: str | None = None) -> dict:
    """ref: 'latest', a run id (or unique prefix), or a path to a result JSON file."""
    ref = str(ref)
    p = Path(ref)
    if p.suffix == ".json" and p.is_file():
        return json.loads(p.read_text(encoding="utf-8"))
    runs = list_results(base, limit=10_000, skill=skill)
    if not runs:
        raise FileNotFoundError(f"no saved runs in {runs_dir(base)}; run 'skillab-test test <skill>' first")
    if ref == "latest":
        chosen = runs[0]
    else:
        matches = [r for r in runs if r["run_id"] == ref] or [r for r in runs if r["run_id"].startswith(ref)]
        if not matches:
            raise FileNotFoundError(f"no run '{ref}' in {runs_dir(base)}")
        chosen = matches[0]
    return json.loads(Path(chosen["path"]).read_text(encoding="utf-8"))
