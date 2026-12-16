"""OpenAPI 3.1 description of the local HTTP/JSON API (served at /openapi.json)."""

from __future__ import annotations

from . import __version__

ENVELOPE = {
    "type": "object",
    "required": ["ok", "action", "data", "suggestions"],
    "properties": {
        "ok": {"type": "boolean"},
        "action": {"type": "string"},
        "data": {"type": "object", "description": "Action-specific payload"},
        "suggestions": {"type": "array", "items": {"type": "string"}, "description": "Short next options to show the user"},
        "error": {"type": ["string", "null"]},
    },
}


def _post(op: str, summary: str, props: dict, required: list[str] | None = None) -> dict:
    return {
        "post": {
            "operationId": op,
            "summary": summary,
            "requestBody": {
                "required": bool(required),
                "content": {"application/json": {"schema": {"type": "object", "properties": props, "required": required or []}}},
            },
            "responses": {
                "200": {"description": "OK", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Envelope"}}}},
                "400": {"description": "Bad request", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Envelope"}}}},
            },
        }
    }


def _get(op: str, summary: str, params: list[dict] | None = None) -> dict:
    return {
        "get": {
            "operationId": op,
            "summary": summary,
            "parameters": params or [],
            "responses": {"200": {"description": "OK", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Envelope"}}}}},
        }
    }


STR = {"type": "string"}
MODELS = {"type": "array", "items": STR, "description": "e.g. [\"fake\"], [\"grok\", \"claude\"], [\"ollama:llama3.1\"]"}


def spec(server_url: str = "http://127.0.0.1:8787") -> dict:
    q = lambda name, desc: {"name": name, "in": "query", "required": False, "schema": STR, "description": desc}  # noqa: E731
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "SkilLab-test API",
            "version": __version__,
            "description": "Test AI agent skills (SKILL.md folders). Every response is an envelope with 'suggestions' for next steps.",
        },
        "servers": [{"url": server_url}],
        "components": {
            "schemas": {"Envelope": ENVELOPE},
            "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer", "description": "Only when SKILLAB_API_TOKEN is set"}},
        },
        "paths": {
            "/health": _get("health", "Liveness check"),
            "/v1/skills": _get("listSkills", "Skills found under the server's root folder"),
            "/v1/test": _post(
                "runTests",
                "Run a skill's cases.yaml on one or more models",
                {
                    "skill": {"type": "string", "description": "Skill folder path or name"},
                    "models": MODELS,
                    "runs": {"type": "integer", "minimum": 1},
                    "only": {"type": "array", "items": STR},
                    "judge": STR,
                    "execute": {"type": "boolean", "default": True},
                    "failed_only": {"type": "boolean"},
                    "baseline": {"type": "string", "description": "baseline JSON path, or 'auto'"},
                    "full": {"type": "boolean", "description": "include the full result with traces"},
                },
                ["skill"],
            ),
            "/v1/trigger": _post(
                "runTriggerTests",
                "Check which skill (or none) the agent picks for each prompt in triggers.yaml",
                {"skills": {"type": "string", "description": "folder of skills"}, "cases": STR, "models": MODELS, "runs": {"type": "integer"}},
                ["skills"],
            ),
            "/v1/results": _get("listResults", "Saved runs, newest first", [q("limit", "max runs"), q("skill", "filter by skill")]),
            "/v1/results/{ref}": {
                "get": {
                    "operationId": "getResult",
                    "summary": "One run ('latest', a run id or prefix)",
                    "parameters": [{"name": "ref", "in": "path", "required": True, "schema": STR}, q("full", "1 for traces")],
                    "responses": {"200": {"description": "OK", "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Envelope"}}}}},
                }
            },
            "/v1/explain": _post("explainCase", "Why a case failed: failing step, trace outline, advice", {"run": STR, "case": STR}),
            "/v1/compare": _post("compareBaseline", "Compare a run with a baseline", {"current": STR, "baseline": STR, "tolerance": {"type": "number"}}),
            "/v1/baseline": _post("saveBaseline", "Save a run as the skill's baseline", {"run": STR, "path": STR}),
            "/v1/lint": _post("lintSkill", "Static warnings for a skill", {"skill": STR}, ["skill"]),
            "/v1/report": _post("writeReport", "Write the HTML dashboard", {"out": STR, "runs": {"type": "array", "items": STR}}),
            "/v1/suggest": _get("suggest", "Next options for the latest (or given) run", [q("run", "run ref")]),
            "/v1/chat": _post("chat", "Plain-language requests, e.g. 'why did case 2 fail?'", {"message": STR, "session": STR}, ["message"]),
        },
    }
