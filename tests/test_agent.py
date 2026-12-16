from __future__ import annotations

import pytest
from conftest import EXAMPLES, make_skill

from skillab_test import agent as agent_mod
from skillab_test.agent import ToolError, command_for, run_agent
from skillab_test.providers import FakeProvider, ModelReply, Provider, ToolCall
from skillab_test.skill import load_skill


def test_fake_run_records_full_trace():
    t = run_agent(FakeProvider(), [load_skill(EXAMPLES / "csv-stats")], "Summarize data/sales.csv")
    kinds = [(s["type"], s.get("tool")) for s in t.steps]
    assert kinds == [("model", None), ("tool", "use_skill"), ("model", None), ("tool", "run_script"), ("model", None)]
    assert [s["index"] for s in t.steps] == [1, 2, 3, 4, 5]
    assert "rows: 5" in t.final_output and t.error is None


def test_scripts_run_in_a_temp_copy():
    sandbox = EXAMPLES / "safe-cleanup" / "sandbox"
    before = sorted(p.name for p in sandbox.rglob("*"))
    t = run_agent(FakeProvider(), [load_skill(EXAMPLES / "safe-cleanup")], "Clean up the temp files in my project", user_reply="yes")
    assert "deleted 3 temp files" in t.final_output
    assert sorted(p.name for p in sandbox.rglob("*")) == before


def test_user_says_no():
    t = run_agent(FakeProvider(), [load_skill(EXAMPLES / "safe-cleanup")], "Delete the temp files", user_reply="no thanks")
    assert t.tool_steps("ask_user") and not t.tool_steps("run_script")


def test_no_exec_records_without_running():
    t = run_agent(FakeProvider(), [load_skill(EXAMPLES / "csv-stats")], "Summarize data/sales.csv", execute=False)
    assert "not executed" in t.tool_steps("run_script")[0]["result"]


class Seq(Provider):
    def __init__(self, replies):
        self.replies = list(replies)
        self.name, self.model = "seq", "seq"

    def chat(self, messages, tools):
        return self.replies.pop(0) if self.replies else ModelReply(tool_calls=[ToolCall("x", "ask_user", {"question": "again?"})])


def test_tool_errors_are_reported_to_the_model(tmp_path):
    s = load_skill(make_skill(tmp_path, "s", "d", files={"scripts/ok.py": "print('hi')"}))
    p = Seq([
        ModelReply(tool_calls=[ToolCall("1", "run_script", {"script": "scripts/ok.py"})]),
        ModelReply(tool_calls=[ToolCall("2", "use_skill", {"name": "nope"})]),
        ModelReply(tool_calls=[ToolCall("3", "use_skill", {"name": "S"})]),
        ModelReply(tool_calls=[ToolCall("4", "read_resource", {"path": "../x"}), ToolCall("5", "run_script", {"script": "scripts/missing.py"})]),
        ModelReply(tool_calls=[ToolCall("6", "teleport", {}), ToolCall("7", "run_script", {"script": "scripts/ok.py", "args": "a b"})]),
        ModelReply(text="done"),
    ])
    t = run_agent(p, [s], "go")
    results = [(st["tool"], st["ok"]) for st in t.tool_steps()]
    assert results == [("run_script", False), ("use_skill", False), ("use_skill", True), ("read_resource", False), ("run_script", False), ("teleport", False), ("run_script", True)]
    assert "no skill is loaded" in t.tool_steps()[0]["result"]
    assert t.final_output == "done"


def test_step_limit():
    t = run_agent(Seq([]), [], "loop", max_steps=3)
    assert t.error and "3 model steps" in t.error and len(t.model_steps) == 3


def test_stop_on_skill():
    t = run_agent(FakeProvider(), [load_skill(EXAMPLES / "csv-stats")], "Summarize data/sales.csv", stop_on_skill=True)
    assert t.steps[-1]["tool"] == "use_skill"


def test_script_timeout(tmp_path):
    s = load_skill(make_skill(tmp_path, "slow", "d", files={"scripts/slow.py": "import time\ntime.sleep(5)"}))
    p = Seq([ModelReply(tool_calls=[ToolCall("1", "use_skill", {"name": "slow"})]), ModelReply(tool_calls=[ToolCall("2", "run_script", {"script": "scripts/slow.py"})]), ModelReply(text="x")])
    t = run_agent(p, [s], "go", timeout=0.5)
    assert "timed out" in t.tool_steps("run_script")[0]["result"]


def test_command_for(monkeypatch, tmp_path):
    import sys

    assert command_for(tmp_path / "a.py", ["x"])[0] == sys.executable
    monkeypatch.setattr(agent_mod.shutil, "which", lambda name: None)
    for name in ("a.sh", "a.js", "a.ps1"):
        with pytest.raises(ToolError):
            command_for(tmp_path / name, [])
    monkeypatch.setattr(agent_mod.shutil, "which", lambda name: "/usr/bin/" + name)
    assert command_for(tmp_path / "a.sh", [])[0].endswith("bash")
    assert command_for(tmp_path / "a.ps1", [])[1] == "-NoProfile"
    assert command_for(tmp_path / "tool", ["1"]) == [str(tmp_path / "tool"), "1"]
