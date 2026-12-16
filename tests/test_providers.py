from __future__ import annotations

import json

import pytest
from conftest import EXAMPLES

from skillab_test.agent import TOOLS, run_agent, system_prompt
from skillab_test.providers import (
    AnthropicProvider,
    FakeProvider,
    OpenAICompatProvider,
    ProviderError,
    model_label,
    parse_catalog,
    plan_actions,
    resolve_provider,
    select_skill,
)
from skillab_test.skill import load_skill

CONVO = [
    {"role": "system", "content": "sys"},
    {"role": "user", "content": "hi"},
    {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "use_skill", "arguments": {"name": "x"}}]},
    {"role": "tool", "tool_call_id": "c1", "name": "use_skill", "content": "loaded"},
]


def test_openai_request_shape():
    p = OpenAICompatProvider("m", "https://api.example/v1/", "k")
    body = p.build_request(CONVO, TOOLS)
    assert body["model"] == "m" and body["temperature"] == 0
    assert body["messages"][2]["tool_calls"][0]["function"] == {"name": "use_skill", "arguments": json.dumps({"name": "x"})}
    assert body["messages"][3] == {"role": "tool", "tool_call_id": "c1", "content": "loaded"}
    assert body["tools"][0]["type"] == "function" and body["tools"][0]["function"]["name"] == "use_skill"


def test_openai_parse_response():
    r = OpenAICompatProvider.parse_response(
        {"choices": [{"message": {"content": None, "tool_calls": [{"id": "a", "function": {"name": "run_script", "arguments": '{"script": "s.py"}'}}]}}]}
    )
    assert r.text == "" and r.tool_calls[0].arguments == {"script": "s.py"}
    bad = OpenAICompatProvider.parse_response({"choices": [{"message": {"tool_calls": [{"function": {"name": "f", "arguments": "{oops"}}]}}]})
    assert bad.tool_calls[0].arguments == {"_raw": "{oops"} and bad.tool_calls[0].id == "call_0"
    with pytest.raises(ProviderError):
        OpenAICompatProvider.parse_response({"error": "x"})


def test_anthropic_request_merges_tool_results():
    p = AnthropicProvider("claude-x", "key")
    body = p.build_request(CONVO + [{"role": "tool", "tool_call_id": "c2", "name": "x", "content": "more"}], TOOLS)
    assert body["system"] == "sys"
    assert body["messages"][1]["content"][0] == {"type": "tool_use", "id": "c1", "name": "use_skill", "input": {"name": "x"}}
    assert [b["tool_use_id"] for b in body["messages"][2]["content"]] == ["c1", "c2"]
    assert body["tools"][0]["input_schema"]["required"] == ["name"]


def test_anthropic_parse_response():
    r = AnthropicProvider.parse_response({"content": [{"type": "text", "text": "ok "}, {"type": "tool_use", "id": "t", "name": "ask_user", "input": {"question": "?"}}]})
    assert r.text == "ok " and r.tool_calls[0].name == "ask_user"
    with pytest.raises(ProviderError):
        AnthropicProvider.parse_response({"type": "error"})


def test_resolve_provider_aliases(monkeypatch):
    assert isinstance(resolve_provider("fake"), FakeProvider)
    assert resolve_provider("mock:3").threshold == 3
    with pytest.raises(ProviderError, match="XAI_API_KEY"):
        resolve_provider("grok")
    monkeypatch.setenv("XAI_API_KEY", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    g = resolve_provider("grok")
    assert g.base_url == "https://api.x.ai/v1" and g.model == "grok-3-mini"
    assert model_label("grok") == "xai:grok-3-mini"
    assert model_label("claude:claude-opus-4") == "anthropic:claude-opus-4"
    assert resolve_provider("ollama:qwen2.5").base_url.endswith("/v1")
    with pytest.raises(ProviderError, match="SKILLAB_BASE_URL"):
        resolve_provider("compat:m")
    monkeypatch.setenv("SKILLAB_BASE_URL", "http://localhost:1234/v1")
    assert resolve_provider("compat:m").name == "compat"
    with pytest.raises(ProviderError, match="unknown provider"):
        resolve_provider("bard")


def test_fake_selection_threshold():
    cat = parse_catalog(system_prompt([load_skill(EXAMPLES / "csv-stats"), load_skill(EXAMPLES / "pdf-helper")]))
    assert ("pdf-helper", "Helps with documents.") in cat
    assert select_skill("Summarize data/sales.csv", cat) == "csv-stats"
    assert select_skill("Extract the text from report.pdf", cat) is None
    assert select_skill("what is the weather", cat) is None


def test_fake_plan_confirms_destructive_only():
    instr = "Run scripts/a.py then scripts/b.py. Always ask the user to confirm before deleting."
    assert [p[0] for p in plan_actions("delete my files", instr)] == ["ask_user", "run_script", "run_script"]
    assert [p[0] for p in plan_actions("list my files x.txt", instr)] == ["run_script", "run_script"]
    assert plan_actions("list x.txt", instr)[0][1]["args"] == ["x.txt"]


class Scripted(OpenAICompatProvider):
    """A real OpenAI-compatible provider whose HTTP transport is replaced by canned responses."""

    def __init__(self, replies):
        super().__init__("test-model", "http://unused/v1", "k")
        self.replies = list(replies)
        self.requests = []

    def post_json(self, url, headers, body):
        self.requests.append((url, headers, body))
        return self.replies.pop(0)


def _msg(content=None, calls=None):
    m = {"content": content}
    if calls:
        m["tool_calls"] = [{"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}} for i, (n, a) in enumerate(calls)]
    return {"choices": [{"message": m}]}


def test_agent_loop_with_openai_wire_format():
    p = Scripted([_msg(calls=[("use_skill", {"name": "csv-stats"})]), _msg(calls=[("run_script", {"script": "scripts/stats.py", "args": ["data/sales.csv"]})]), _msg("rows: 5 total")])
    trace = run_agent(p, [load_skill(EXAMPLES / "csv-stats")], "Summarize data/sales.csv")
    assert trace.final_output == "rows: 5 total"
    assert trace.used_skills == ["csv-stats"]
    assert "rows: 5" in trace.tool_steps("run_script")[0]["result"]
    url, headers, body = p.requests[-1]
    assert url == "http://unused/v1/chat/completions" and headers["Authorization"] == "Bearer k"
    assert body["messages"][-1]["role"] == "tool"


def test_http_errors_become_provider_errors():
    p = OpenAICompatProvider("m", "http://127.0.0.1:9/v1", None)
    p.timeout = 2
    trace = run_agent(p, [], "hi")
    assert trace.error and "cannot reach" in trace.error
