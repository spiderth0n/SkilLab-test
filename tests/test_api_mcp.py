from __future__ import annotations

import io
import json
import subprocess
import sys
import urllib.error
import urllib.request

import pytest
from conftest import REPO

from skillab_test.api import serve_in_thread
from skillab_test.mcp_server import TOOLS, MCPServer, make_http_server, serve_stdio
from skillab_test.openapi import spec


def call(base, path, body=None, token=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method or ("POST" if body is not None else "GET"))
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read(), e.headers


@pytest.fixture
def api(svc):
    srv, _ = serve_in_thread(svc, port=0, token="")
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_api_flow(api):
    st, body, _ = call(api, "/health")
    assert st == 200 and json.loads(body)["data"]["status"] == "ok"
    st, body, _ = call(api, "/openapi.json")
    assert json.loads(body)["paths"]["/v1/test"]["post"]["operationId"] == "runTests"
    st, body, _ = call(api, "/v1/test", {"skill": "pdf-helper", "models": "fake"})
    env = json.loads(body)
    assert st == 200 and env["data"]["summary"]["failed"] == 2 and env["suggestions"]
    st, body, _ = call(api, "/v1/results")
    assert len(json.loads(body)["data"]["runs"]) == 1
    st, body, _ = call(api, "/v1/results/latest?full=1")
    assert json.loads(body)["data"]["cases"][0]["attempts"][0]["trace"]
    st, body, _ = call(api, "/v1/explain", {"case": "2"})
    assert json.loads(body)["data"]["id"] == "page-count"
    st, body, _ = call(api, "/v1/explain?case=1")
    assert json.loads(body)["data"]["id"] == "extract-text"
    st, body, _ = call(api, "/v1/chat", {"message": "why did case 1 fail?"})
    assert "extract-text" in json.loads(body)["data"]["reply"]
    assert json.loads(call(api, "/v1/baseline", {})[1])["ok"]
    assert json.loads(call(api, "/v1/compare", {})[1])["data"]["summary"]["regression"] is False
    assert json.loads(call(api, "/v1/lint", {"skill": "pdf-helper"})[1])["data"]["warnings"]
    assert json.loads(call(api, "/v1/suggest")[1])["suggestions"]
    assert json.loads(call(api, "/v1/skills")[1])["data"]["skills"]
    assert json.loads(call(api, "/v1/trigger", {"skills": "examples"})[1])["data"]["kind"] == "trigger"


def test_api_errors_and_dashboard(api):
    assert call(api, "/v1/test", {})[0] == 400
    assert call(api, "/v1/chat", {})[0] == 400
    assert call(api, "/v1/nope")[0] == 404
    assert call(api, "/v1/nope", {})[0] == 404
    req = urllib.request.Request(api + "/v1/test", data=b"{not json", method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(req, timeout=10)
    assert exc.value.code == 400
    st, body, headers = call(api, "/dashboard/")
    assert st == 200 and b"SkilLab" in body
    st, body, headers = call(api, "/dashboard/manifest.webmanifest")
    assert headers["Content-Type"] == "application/manifest+json"
    assert call(api, "/dashboard/../../etc/passwd")[0] == 404
    assert call(api, "/v1/test", method="OPTIONS")[0] == 204


def test_api_token(svc):
    srv, _ = serve_in_thread(svc, port=0, token="s3cret")
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert call(base, "/v1/results")[0] == 401
        assert call(base, "/v1/test", {"skill": "x"})[0] == 401
        assert call(base, "/v1/results", token="s3cret")[0] == 200
        assert call(base, "/health")[0] == 200
    finally:
        srv.shutdown()


def test_openapi_routes_are_served():
    import inspect

    from skillab_test import api as api_mod

    src = inspect.getsource(api_mod)
    for path in spec()["paths"]:
        key = path.split("{")[0].rstrip("/")
        assert f'"{key}' in src, path


def rpc(server, method, params=None, mid=1):
    msg = {"jsonrpc": "2.0", "id": mid, "method": method}
    if params is not None:
        msg["params"] = params
    return server.handle(msg)


def test_mcp_protocol(svc):
    s = MCPServer(svc)
    init = rpc(s, "initialize", {"protocolVersion": "2025-03-26"})
    assert init["result"]["protocolVersion"] == "2025-03-26" and init["result"]["serverInfo"]["name"] == "skillab-test"
    assert rpc(s, "initialize", {"protocolVersion": "1999"})["result"]["protocolVersion"] == "2025-06-18"
    assert s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    names = [t["name"] for t in rpc(s, "tools/list")["result"]["tools"]]
    assert {"run_tests", "list_results"} <= set(names)
    res = rpc(s, "tools/call", {"name": "run_tests", "arguments": {"skill": "pdf-helper"}})["result"]
    assert res["isError"] is False
    assert res["structuredContent"]["suggestions"][0] == "explain case extract-text"
    assert "Next options:" in res["content"][0]["text"]
    lr = rpc(s, "tools/call", {"name": "list_results", "arguments": {}})["result"]
    assert lr["structuredContent"]["data"]["runs"][0]["skill"] == "pdf-helper"
    for name, args in [("explain_case", {"case": "1"}), ("get_result", {}), ("save_baseline", {}), ("compare_baseline", {}), ("lint_skill", {"skill": "csv-stats"}),
                       ("list_skills", {}), ("suggest", {}), ("chat", {"message": "list results"}), ("run_trigger_tests", {"skills": "examples"})]:
        r = rpc(s, "tools/call", {"name": name, "arguments": args})["result"]
        assert r["structuredContent"]["suggestions"], name
    bad = rpc(s, "tools/call", {"name": "run_tests", "arguments": {"skill": "missing"}})["result"]
    assert bad["isError"] is True
    assert rpc(s, "tools/call", {"name": "nope"})["error"]["code"] == -32602
    assert rpc(s, "bogus")["error"]["code"] == -32601
    assert rpc(s, "ping")["result"] == {}


def test_mcp_raw_and_stdio(svc):
    s = MCPServer(svc)
    assert json.loads(s.handle_raw("{oops"))["error"]["code"] == -32700
    batch = json.loads(s.handle_raw(json.dumps([{"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "method": "notifications/x"}])))
    assert len(batch) == 1
    out = io.StringIO()
    serve_stdio(s, io.StringIO('{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n\n'), out)
    assert json.loads(out.getvalue())["result"]["tools"]


def test_mcp_stdio_subprocess(tmp_path):
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "run_tests", "arguments": {"skill": "examples/commit-msg"}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "skillab_test.mcp_server", "--root", str(REPO)],
        input="\n".join(json.dumps(m) for m in msgs) + "\n", capture_output=True, text=True, timeout=120, cwd=tmp_path,
    )
    lines = [json.loads(x) for x in proc.stdout.splitlines() if x.strip()]
    assert [x["id"] for x in lines] == [1, 2], proc.stderr
    assert lines[1]["result"]["structuredContent"]["data"]["summary"]["failed"] == 0


def test_mcp_http_transport(svc):
    import threading

    httpd = make_http_server(MCPServer(svc), port=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        st, body, _ = call(base, "/mcp", {"jsonrpc": "2.0", "id": 7, "method": "tools/list"})
        assert st == 200 and json.loads(body)["id"] == 7
        assert call(base, "/mcp", {"jsonrpc": "2.0", "method": "notifications/initialized"})[0] == 202
        assert call(base, "/mcp")[0] == 405
        assert call(base, "/other", {})[0] == 404
        req = urllib.request.Request(base + "/mcp", data=b"{}", method="POST", headers={"Origin": "https://evil.example"})
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=10)
        assert exc.value.code == 403
    finally:
        httpd.shutdown()


def test_tool_schemas_are_valid():
    for t in TOOLS:
        assert t["inputSchema"]["type"] == "object" and t["description"]
