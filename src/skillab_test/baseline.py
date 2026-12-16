"""Save a run as a baseline and compare later runs against it."""

from __future__ import annotations

import json
from pathlib import Path


def rates(result: dict) -> dict[tuple[str, str, str], float]:
    out = {}
    for kind in ("cases", "triggers"):
        for e in result.get(kind, []):
            out[(kind[:-1], e["id"], e["model"])] = float(e["pass_rate"])
    return out


def compare(current: dict, baseline: dict, tolerance: float = 0.0) -> dict:
    """Per (kind, id, model) pass-rate deltas. A drop larger than tolerance is a regression."""
    now, before = rates(current), rates(baseline)
    rows = []
    for key in sorted(set(now) | set(before)):
        kind, cid, model = key
        a, b = before.get(key), now.get(key)
        if a is None:
            status, delta = "new", None
        elif b is None:
            status, delta = "removed", None
        else:
            delta = round(b - a, 4)
            status = "regressed" if delta < -tolerance else ("improved" if delta > tolerance else "same")
        rows.append({"kind": kind, "id": cid, "model": model, "before": a, "after": b, "delta": delta, "status": status})
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in ("improved", "regressed", "same", "new", "removed")}
    return {
        "current": current.get("run_id"),
        "baseline": baseline.get("run_id"),
        "skill": current.get("skill", {}).get("name"),
        "pass_rate_before": baseline.get("summary", {}).get("pass_rate"),
        "pass_rate_after": current.get("summary", {}).get("pass_rate"),
        "rows": rows,
        "summary": {**counts, "regression": counts["regressed"] > 0},
    }


def save_baseline(result: dict, path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return p


def load_baseline(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def default_baseline_path(skill_name: str, base: str | Path | None = None) -> Path:
    from .store import home

    return home(base) / "baselines" / f"{skill_name}.json"
