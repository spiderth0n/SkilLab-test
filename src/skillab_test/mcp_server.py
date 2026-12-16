"""MCP server: stdio (newline-delimited JSON-RPC 2.0) and an optional Streamable HTTP endpoint (POST /mcp).

Every tool result carries the service envelope in structuredContent, including 'suggestions', and the
same suggestions are listed at the end of the text content so any client can relay them.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from .render import render
from .service import Service

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
S = {"type": "string"}
MODELS = {"type": "array", "items": S, "description": "Models, e.g. [\"fake\"] (offline), [\"grok\", \"claude\"], [\"ollama:llama3.1\"]"}

TOOLS = [
    {
        "name": "run_tests",
        "description": "Run a skill's cases.yaml (prompts + expectations) through an agent loop on one or more models. Returns pass rates, the first failing step per case, and suggestions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "skill": {"type": "string", "description": "Skill folder path or skill name"},
                "models": MODELS,
                "runs": {"type": "integer", "minimum": 1},
                "only": {"type": "array", "items": S, "description": "case ids or 1-based numbers"},
                "judge": {"type": "string", "description": "judge model, e.g. fake or claude"},
                "failed_only": {"type": "boolean", "description": "rerun only the cases that failed last time"},
                "execute": {"type": "boolean", "description": "run skill scripts (default true; in a temp copy)"},
            },
            "required": ["skill"],
        },
    },
    {
        "name": "run_trigger_tests",
        "description": "Give the agent every skill in a folder and check which skill (or none) it picks for each prompt in triggers.yaml.",
        "inputSchema": {"type": "object", "properties": {"skills": S, "cases": S, "models": MODELS}, "required": ["skills"]},
    },
    {
        "name": "list_results",
        "description": "List saved test runs, newest first.",
        "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer"}, "skill": S}},
    },
    {
        "name": "get_result",
        "description": "Get one saved run ('latest', a run id or prefix). Set full=true for complete traces.",
        "inputSchema": {"type": "object", "properties": {"run": S, "full": {"type": "boolean"}}},
    },
    {
        "name": "explain_case",
        "description": "Explain why a case failed: failed checks, first failing step, trace outline and advice.",
        "inputSchema": {"type": "object", "properties": {"run": S, "case": {"type": "string", "description": "case id or 1-based number"}}},
    },
    {
        "name": "compare_baseline",
        "description": "Compare a run with the skill's saved baseline (or another run) and report improvements and regressions.",
        "inputSchema": {"type": "object", "properties": {"current": S, "baseline": S}},
    },
    {
        "name": "save_baseline",
        "description": "Save a run as the baseline for its skill.",
        "inputSchema": {"type": "object", "properties": {"run": S, "path": S}},
    },
    {
        "name": "lint_skill",
        "description": "Static warnings for a skill (vague description, missing scripts, no cases.yaml...).",
        "inputSchema": {"type": "object", "properties": {"skill": S}, "required": ["skill"]},
    },
    {"name": "list_skills", "description": "Skills found under the server's working folder.", "inputSchema": {"type": "object", "properties": {}}},
    {"name": "suggest", "description": "Next options for the latest run.", "inputSchema": {"type": "object", "properties": {"run": S}}},
    {
        "name": "chat",
        "description": "Plain-language requests, e.g. 'test my pdf skill on grok', 'why did case 2 fail?', or a number to pick a suggestion.",
        "inputSchema": {"type": "object", "properties": {"message": S, "session": S}, "required": ["message"]},
    },
]


class MCPServer:
    def __init__(self, service: Service | None = None):
        self.service = service or Service()

    def call_tool(self, name: str, a: dict) -> dict:
        s = self.service
        if name == "run_tests":
            return s.test(a.get("skill", ""), models=a.get("models"), runs=a.get("runs"), only=a.get("only"), judge=a.get("judge"),
                          failed_only=bool(a.get("failed_only")), execute=a.get("execute", True))
        if name == "run_trigger_tests":
            return s.trigger(a.get("skills", "."), a.get("cases"), models=a.get("models"))
        if name == "list_results":
            return s.results(limit=int(a.get("limit", 20)), skill=a.get("skill"))
        if name == "get_result":
            return s.get_result(a.get("run", "latest"), full=bool(a.get("full")))
        if name == "explain_case":
            return s.explain(a.get("run", "latest"), a.get("case"))
        if name == "compare_baseline":
            return s.compare(a.get("current", "latest"), a.get("baseline"))
        if name == "save_baseline":
            return s.save_baseline(a.get("run", "latest"), a.get("path"))
        if name == "lint_skill":
            return s.lint(a.get("skill", ""))
        if name == "list_skills":
            return s.list_skills()
        if name == "suggest":
            return s.suggest(a.get("run", "latest"))
        if name == "chat":
            return s.chat(str(a.get("message", "")), str(a.get("session", "mcp")))
        raise KeyError(name)

    def handle(self, msg: dict) -> dict | None:
        """Handle one JSON-RPC message; returns the response, or None for notifications."""
        mid = msg.get("id")
        method = msg.get("method")
        is_note = "id" not in msg

        def ok(result):
            return None if is_note else {"jsonrpc": "2.0", "id": mid, "result": result}

        def err(code, text):
            return None if is_note else {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": text}}

        if method == "initialize":
            want = (msg.get("params") or {}).get("protocolVersion")
            return ok(
                {
                    "protocolVersion": want if want in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "skillab-test", "version": __version__},
                    "instructions": "Test agent skills. Start with list_skills or run_tests; every result has 'suggestions' you can offer the user.",
                }
            )
        if method in ("notifications/initialized", "initialized") or (method or "").startswith("notifications/"):
            return None
        if method == "ping":
            return ok({})
        if method == "tools/list":
            return ok({"tools": TOOLS})
        if method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            if name not in {t["name"] for t in TOOLS}:
                return err(-32602, f"unknown tool: {name}")
            try:
                env = self.call_tool(name, params.get("arguments") or {})
            except Exception as exc:  # noqa: BLE001 - report any tool crash to the client
                env = {"ok": False, "action": name, "data": {}, "suggestions": [], "error": f"{type(exc).__name__}: {exc}"}
            return ok({"content": [{"type": "text", "text": render(env)}], "structuredContent": env, "isError": not env.get("ok", True)})
        if method in ("resources/list", "prompts/list"):
            return ok({method.split("/")[0]: []})
        return err(-32601, f"method not found: {method}")

    def handle_raw(self, line: str) -> str | None:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            return json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
        if isinstance(msg, list):
            out = [r for r in (self.handle(m) for m in msg) if r is not None]
            return json.dumps(out) if out else None
        resp = self.handle(msg)
        return json.dumps(resp) if resp is not None else None


def serve_stdio(server: MCPServer | None = None, stdin=None, stdout=None) -> None:
    server = server or MCPServer()
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        out = server.handle_raw(line)
        if out is not None:
            stdout.write(out + "\n")
            stdout.flush()


def make_http_server(server: MCPServer | None = None, host: str = "127.0.0.1", port: int = 8788) -> ThreadingHTTPServer:
    """Streamable HTTP transport, JSON responses only (no server-initiated SSE stream; GET returns 405)."""
    server = server or MCPServer()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            if os.environ.get("SKILLAB_API_LOG"):
                super().log_message(fmt, *args)

        def _bad_origin(self) -> bool:
            origin = self.headers.get("Origin")
            return bool(origin) and not any(h in origin for h in ("://localhost", "://127.0.0.1", "://[::1]"))

        def do_GET(self):  # noqa: N802
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _empty(self, code: int) -> None:
            self.send_response(code)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):  # noqa: N802
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n).decode("utf-8") if n else ""  # always drain the body before answering
            if self.path.rstrip("/") != "/mcp":
                return self._empty(404)
            if self._bad_origin():
                return self._empty(403)
            out = server.handle_raw(raw)
            if out is None:
                return self._empty(202)
            body = out.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer((host, port), Handler)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="skillab-test-mcp", description="SkilLab-test MCP server")
    ap.add_argument("--http", type=int, metavar="PORT", help="serve Streamable HTTP on PORT (POST /mcp) instead of stdio")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--root", default=None, help="folder to look for skills in (default: current folder)")
    args = ap.parse_args(argv)
    srv = MCPServer(Service(root=args.root))
    if args.http:
        httpd = make_http_server(srv, args.host, args.http)
        print(f"skillab-test MCP (Streamable HTTP) on http://{args.host}:{args.http}/mcp", file=sys.stderr)
        httpd.serve_forever()
    else:
        serve_stdio(srv)


if __name__ == "__main__":
    main()
