"""Regenerate files derived from code: integrations/openapi.json, integrations/grok/tools.json and the Replin manifests.

Run after changing MCP tools or API routes; tests/test_repo.py fails if these files are stale.
"""

from __future__ import annotations

import json
from pathlib import Path

from skillab_test import __version__
from skillab_test.mcp_server import TOOLS
from skillab_test.openapi import spec

ROOT = Path(__file__).resolve().parents[1]


def replin_manifest() -> dict:
    tools = []
    for t in TOOLS:
        props = t["inputSchema"].get("properties", {})
        req = set(t["inputSchema"].get("required", []))
        params = [
            {"name": k, "type": v.get("type", "string"), "description": v.get("description", k), "required": k in req}
            for k, v in props.items()
        ]
        tools.append({"name": t["name"], "description": t["description"], "parameters": params})
    return {
        "name": "skillab-test",
        "version": __version__,
        "description": "Test AI agent skills (SKILL.md folders): run cases on several models, trigger tests, baselines, explanations and suggestions.",
        "transport": "stdio",
        "command": "python",
        "args": ["-m", "skillab_test.mcp_server"],
        "env": {"SKILLAB_HOME": "./.skillab"},
        "tools": tools,
    }


def grok_tools() -> list[dict]:
    """OpenAI-style function definitions (used by the xAI API) that map 1:1 to the MCP tools / HTTP API."""
    return [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["inputSchema"]}} for t in TOOLS]


def outputs() -> dict[Path, str]:
    dump = lambda obj: json.dumps(obj, indent=2) + "\n"  # noqa: E731
    m = dump(replin_manifest())
    return {
        ROOT / "integrations" / "openapi.json": dump(spec()),
        ROOT / "integrations" / "grok" / "tools.json": dump(grok_tools()),
        ROOT / "replin" / "sample-manifest.json": m,
        ROOT / "replin.manifest.json": m,
    }


def main() -> None:
    for path, text in outputs().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print("wrote", path.relative_to(ROOT).as_posix())


if __name__ == "__main__":
    main()
