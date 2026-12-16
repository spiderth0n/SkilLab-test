from __future__ import annotations

import pytest

from skillab_test.chat import ChatSession
from skillab_test.intents import parse_intent
from skillab_test.providers import ModelReply, Provider


@pytest.mark.parametrize(
    "text,action,skill,models,case",
    [
        ("test my pdf skill on grok and claude", "test", "pdf", ["grok", "claude"], None),
        ("why did case 3 fail?", "explain", None, [], "3"),
        ("explain case extract-text", "explain", None, [], "extract-text"),
        ("run ./examples/csv-stats with openai:gpt-4o", "test", "./examples/csv-stats", ["openai:gpt-4o"], None),
        ("test csv-stats offline", "test", "csv-stats", ["fake"], None),
        ("rerun failed cases", "test", None, [], None),
        ("compare with baseline", "compare", None, [], None),
        ("save this run as baseline", "baseline_save", None, [], None),
        ("run trigger tests on ./examples", "trigger", "./examples", [], None),
        ("list results", "list", None, [], None),
        ("what skills do you see", "skills", None, [], None),
        ("open the report", "report", None, [], None),
        ("what next?", "suggest", None, [], None),
        ("lint pdf-helper", "lint", "pdf-helper", [], None),
        ("create a new skill called notes", "init", None, [], None),
        ("add a negative trigger case", "negative", None, [], None),
        ("help", "help", None, [], None),
        ("quit", "quit", None, [], None),
        ("blah blah", "unknown", None, [], None),
        ("", "help", None, [], None),
    ],
)
def test_parse_intent(text, action, skill, models, case):
    it = parse_intent(text)
    assert it.action == action
    if skill is not None:
        assert it.skill == skill
    assert it.models == models
    assert it.case == case


def test_pick_and_describe():
    assert parse_intent("2").number == 2
    it = parse_intent("tighten description: Does X. Use when Y.")
    assert it.action == "describe" and it.extra["text"] == "Does X. Use when Y."
    assert parse_intent("rerun failed cases").extra["failed_only"] is True


def test_chat_conversation(svc):
    chat = ChatSession(svc)
    r = chat.handle("test my pdf skill")
    assert r.intent == "test" and "FAIL" in r.text and r.suggestions[0] == "explain case extract-text"
    r = chat.handle("1")
    assert r.intent == "explain" and "never loaded the skill" in r.text
    r = chat.handle("why did case 2 fail?")
    assert "page-count" in r.text
    r = chat.handle("tighten the description please")
    assert r.intent == "describe" and "Suggested description" in r.text
    r = chat.handle("rerun failed cases")
    assert "extract-text" in r.text
    r = chat.handle("test it again")
    assert "pdf-helper" in r.text
    r = chat.handle("save as baseline")
    assert "baseline saved" in r.text
    r = chat.handle("compare with baseline")
    assert "improved 0" in r.text
    assert chat.handle("99").ok is False
    assert chat.handle("gibberish here").intent == "unknown"
    assert chat.handle("quit").text == "Bye!"


def test_chat_asks_which_skill_and_other_intents(svc, tmp_path):
    chat = ChatSession(svc)
    r = chat.handle("run a test")
    assert "Which skill" in r.text and r.suggestions[0].startswith("test ")
    assert "Which skill should I lint" in chat.handle("lint").text
    assert chat.handle("list skills").intent == "skills"
    assert chat.handle("list results").intent == "list"
    assert "expect_skill: null" in chat.handle("add a negative trigger case").text
    assert "skillab-test init notes" in chat.handle("create a new skill notes").text
    assert "trigger" in chat.handle("run trigger tests on examples").text
    assert chat.handle("help").suggestions


class IntentModel(Provider):
    name, model = "stub", "stub"

    def chat(self, messages, tools):
        return ModelReply(text='{"action": "test", "skill": "csv-stats", "models": ["fake"], "case": null}')


def test_chat_uses_llm_when_configured(svc):
    chat = ChatSession(svc, llm=IntentModel())
    r = chat.handle("could you kindly put the spreadsheet statistics thing through its paces")
    assert r.intent == "test" and "csv-stats" in r.text


class BrokenModel(Provider):
    name, model = "stub", "stub"

    def chat(self, messages, tools):
        return ModelReply(text="not json")


def test_chat_falls_back_to_rules(svc):
    assert ChatSession(svc, llm=BrokenModel()).handle("list results").intent == "list"


def test_service_chat_sessions(svc):
    svc.chat("test csv-stats", session="a")
    assert "csv-stats" in svc.chat("test it", session="a")["data"]["reply"]
    assert "Which skill" in svc.chat("test it", session="b")["data"]["reply"]
