"""Local HTTP/JSON API (stdlib only) plus the dashboard, so any agent or plain HTTP client can use SkilLab-test.

Binds 127.0.0.1 by default. Set SKILLAB_API_TOKEN to require 'Authorization: Bearer <token>' on /v1/*.
"""

from __future__ import annotations

import json
import mimetypes
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from .openapi import spec
from .service import Service, envelope


def _list(v):
    if v is None:
        return None
    return v if isinstance(v, list) else [x for x in str(v).split(",") if x]


def make_handler(service: Service, token: str | None = None, dashboard_dir: Path | None = None):
    dash = dashboard_dir or (service.home / "dashboard")

    class Handler(BaseHTTPRequestHandler):
        server_version = "skillab-test"

        def log_message(self, fmt, *args):  # keep test output quiet
            if os.environ.get("SKILLAB_API_LOG"):
                super().log_message(fmt, *args)

        def _send(self, status: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, env: dict, status: int | None = None) -> None:
            code = status or (200 if env.get("ok", True) else 400)
            self._send(code, json.dumps(env).encode("utf-8"))

        def _authorized(self) -> bool:
            if not token:
                return True
            return self.headers.get("Authorization", "") == f"Bearer {token}"

        def do_OPTIONS(self):  # noqa: N802
            self._send(204, b"")

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            data = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            if not isinstance(data, dict):
                raise ValueError("JSON body must be an object")
            return data

        def do_GET(self):  # noqa: N802
            url = urlparse(self.path)
            q = {k: v[-1] for k, v in parse_qs(url.query).items()}
            path = url.path.rstrip("/") or "/"
            if path == "/health":
                return self._json(envelope("health", {"status": "ok"}, ["open /dashboard/", "read /openapi.json"]))
            if path == "/openapi.json":
                host = self.headers.get("Host", "127.0.0.1")
                return self._send(200, json.dumps(spec(f"http://{host}")).encode("utf-8"))
            if path == "/":
                self.send_response(302)
                self.send_header("Location", "/dashboard/")
                self.end_headers()
                return None
            if path.startswith("/dashboard"):
                return self._dashboard(url.path)
            if not self._authorized():
                return self._json(envelope("auth", ok=False, error="missing or wrong bearer token"), 401)
            if path == "/v1/skills":
                return self._json(service.list_skills())
            if path == "/v1/results":
                return self._json(service.results(limit=int(q.get("limit", 20)), skill=q.get("skill")))
            if path.startswith("/v1/results/"):
                ref = unquote(path.split("/v1/results/", 1)[1])
                return self._json(service.get_result(ref, full=q.get("full") in ("1", "true")))
            if path == "/v1/suggest":
                return self._json(service.suggest(q.get("run", "latest")))
            if path == "/v1/explain":
                return self._json(service.explain(q.get("run", "latest"), q.get("case")))
            return self._json(envelope("not_found", ok=False, error=f"no route GET {path}", suggestions=["read /openapi.json"]), 404)

        def do_POST(self):  # noqa: N802
            path = urlparse(self.path).path.rstrip("/")
            if not self._authorized():
                return self._json(envelope("auth", ok=False, error="missing or wrong bearer token"), 401)
            try:
                b = self._body()
            except (ValueError, json.JSONDecodeError) as exc:
                return self._json(envelope("bad_request", ok=False, error=f"invalid JSON: {exc}"), 400)
            if path == "/v1/test":
                if not b.get("skill"):
                    return self._json(envelope("test", ok=False, error="'skill' is required"))
                env = service.test(
                    b["skill"], models=_list(b.get("models")), runs=b.get("runs"), only=_list(b.get("only")), judge=b.get("judge"),
                    execute=b.get("execute", True), failed_only=bool(b.get("failed_only")), baseline=b.get("baseline"), full=bool(b.get("full")),
                )
                return self._json(env)
            if path == "/v1/trigger":
                return self._json(service.trigger(b.get("skills", "."), b.get("cases"), models=_list(b.get("models")), runs=b.get("runs"), full=bool(b.get("full"))))
            if path == "/v1/explain":
                return self._json(service.explain(b.get("run", "latest"), b.get("case")))
            if path == "/v1/compare":
                return self._json(service.compare(b.get("current", "latest"), b.get("baseline"), float(b.get("tolerance", 0))))
            if path == "/v1/baseline":
                return self._json(service.save_baseline(b.get("run", "latest"), b.get("path")))
            if path == "/v1/lint":
                return self._json(service.lint(b.get("skill", "")))
            if path == "/v1/report":
                return self._json(service.report(_list(b.get("runs")), b.get("out") or str(dash)))
            if path == "/v1/chat":
                if not b.get("message"):
                    return self._json(envelope("chat", ok=False, error="'message' is required"))
                return self._json(service.chat(str(b["message"]), str(b.get("session", "default"))))
            return self._json(envelope("not_found", ok=False, error=f"no route POST {path}", suggestions=["read /openapi.json"]), 404)

        def _dashboard(self, raw_path: str) -> None:
            rel = raw_path[len("/dashboard") :].lstrip("/") or "index.html"
            if rel == "index.html" or not (dash / "index.html").is_file():
                env = service.report(out=str(dash))
                if not env["ok"]:
                    from .report import write_report

                    write_report([], dash)
            target = (dash / rel).resolve()
            if dash.resolve() not in target.parents or not target.is_file():
                return self._send(404, b"not found", "text/plain")
            ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if target.suffix == ".webmanifest":
                ctype = "application/manifest+json"
            return self._send(200, target.read_bytes(), ctype)

    return Handler


def make_server(service: Service | None = None, host: str = "127.0.0.1", port: int = 8787, token: str | None = None) -> ThreadingHTTPServer:
    service = service or Service()
    token = token if token is not None else (os.environ.get("SKILLAB_API_TOKEN") or None)
    return ThreadingHTTPServer((host, port), make_handler(service, token))


def serve_in_thread(service: Service | None = None, host: str = "127.0.0.1", port: int = 0, token: str | None = None):
    srv = make_server(service, host, port, token)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, t
