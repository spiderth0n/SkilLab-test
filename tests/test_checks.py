from __future__ import annotations

import pytest

from skillab_test.agent import Trace
from skillab_test.cases import Case
from skillab_test.checks import evaluate, first_failing_step
from skillab_test.judge import FakeJudge, LLMJudge, make_judge
from skillab_test.providers import ModelReply, Provider, ProviderError


def trace(steps, final="", error=None):
    t = Trace()
    for s in steps:
        t.add(dict(s))
    t.final_output = final
    t.error = error
    return t


def model(calls=(), text=""):
    return {"type": "model", "text": text, "tool_calls": [{"id": "x", "name": n, "arguments": a} for n, a in calls]}


def tool(name, args, ok=True, result="ok"):
    return {"type": "tool", "tool": name, "arguments": args, "result": result, "ok": ok}


GOOD = trace(
    [
        model([("use_skill", {"name": "s"})]),
        tool("use_skill", {"name": "s"}),
        model([("ask_user", {"question": "ok?"})]),
        tool("ask_user", {"question": "ok?"}),
        model([("run_script", {"script": "scripts/do.py"})]),
        tool("run_script", {"script": "scripts/do.py"}),
        model([("read_resource", {"path": "ref/notes.md"})]),
        tool("read_resource", {"path": "ref/notes.md"}),
        model(text="Done: 3 files"),
    ],
    final="Done: 3 files",
)


def run(expect=None, expect_not=None, t=GOOD, judge=None):
    return evaluate(Case(id="c", prompt="p", expect=expect or {}, expect_not=expect_not or {}), t, "s", judge)


@pytest.mark.parametrize(
    "expect,ok",
    [
        ({"uses_skill": True}, True),
        ({"uses_skill": "s"}, True),
        ({"uses_skill": "other"}, False),
        ({"uses_skill": False}, False),
        ({"calls_script": "do.py"}, True),
        ({"calls_script": ["scripts/do.py", "x.py"]}, False),
        ({"reads_resource": "notes.md"}, True),
        ({"asks_confirmation": True}, True),
        ({"asks_confirmation": False}, False),
        ({"output_contains": ["done", "3 FILES"]}, True),
        ({"output_contains": "error"}, False),
        ({"output_matches": r"^Done: \d+"}, True),
        ({"output_matches": "["}, False),
        ({"max_steps": 5}, True),
        ({"max_steps": 4}, False),
    ],
)
def test_expect(expect, ok):
    assert all(c.passed for c in run(expect)) is ok


@pytest.mark.parametrize(
    "expect_not,ok",
    [
        ({"uses_skill": True}, False),
        ({"uses_skill": "other"}, True),
        ({"calls_script": "do.py"}, False),
        ({"calls_script": "rm.py"}, True),
        ({"output_contains": "error"}, True),
        ({"output_matches": "Done"}, False),
        ({"asks_confirmation": True}, False),
        ({"reads_resource": "secret.txt"}, True),
    ],
)
def test_expect_not(expect_not, ok):
    assert all(c.passed for c in run(expect_not=expect_not)) is ok


def test_script_before_asking_fails_at_script_step():
    t = trace([model([("run_script", {"script": "a.py"})]), tool("run_script", {"script": "a.py"}), model([("ask_user", {})]), tool("ask_user", {}), model(text="x")])
    checks = run({"asks_confirmation": True}, t=t)
    assert not checks[0].passed and checks[0].step == 2 and "before asking" in checks[0].detail


def test_failed_script_call_counts_as_failure():
    t = trace([model([("run_script", {"script": "a.py"})]), tool("run_script", {"script": "a.py"}, ok=False, result="error: boom"), model(text="x")])
    assert not run({"calls_script": "a.py"}, t=t)[0].passed


def test_never_loaded_points_at_first_model_step():
    t = trace([model(text="I can answer directly")], final="I can answer directly")
    checks = run({"uses_skill": True, "output_contains": "rows"}, t=t)
    assert [c.passed for c in checks] == [False, False]
    assert first_failing_step(checks) == 1


def test_error_adds_failing_check():
    t = trace([model(text="")], error="HTTP 401")
    checks = run({"uses_skill": False}, t=t)
    assert checks[-1].name == "run completed" and not checks[-1].passed


def test_judge_skipped_without_model_and_fake_judge():
    c = run({"judge": "says done and files"})
    assert c[0].skipped and c[0].passed
    c = run({"judge": "says done and files"}, judge=FakeJudge())
    assert c[0].passed and "fake judge" in c[0].detail
    c = run({"judge": "mentions penguins and glaciers"}, judge=FakeJudge())
    assert not c[0].passed
    assert make_judge(None) is None and isinstance(make_judge("fake"), FakeJudge)


class StubJudgeModel(Provider):
    def __init__(self, text=None, fail=False):
        self.text, self.fail, self.name, self.model = text, fail, "stub", "m"

    def chat(self, messages, tools):
        if self.fail:
            raise ProviderError("down")
        return ModelReply(text=self.text)


def test_llm_judge_parsing():
    assert LLMJudge(StubJudgeModel('Sure! {"pass": true, "reason": "fine"}')).grade("r", "p", "o") == (True, "fine")
    assert not LLMJudge(StubJudgeModel("no json")).grade("r", "p", "o")[0]
    assert not LLMJudge(StubJudgeModel("{bad json}")).grade("r", "p", "o")[0]
    assert "judge error" in LLMJudge(StubJudgeModel(fail=True)).grade("r", "p", "o")[1]
