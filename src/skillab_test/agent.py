"""A small, provider-agnostic agent loop that gives a model access to skills and records a full trace."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .providers import Provider, ProviderError
from .skill import Skill, SkillError

SYSTEM_TEMPLATE = """You are a helpful agent that can use skills.
A skill is a folder of instructions and optional scripts. Only load a skill when it clearly fits the request.

Available skills:
{catalog}

How to work:
- Call use_skill with a skill's name to load its instructions, then follow them.
- Call run_script to run a script bundled with the loaded skill (path relative to the skill folder, e.g. scripts/tool.py).
- Call read_resource to read another file from the loaded skill.
- Call ask_user to ask the user something, for example to confirm before any destructive action.
- If no skill fits, answer directly without calling use_skill.
- When you are done, reply with your final answer and no tool calls."""

TOOLS = [
    {
        "name": "use_skill",
        "description": "Load a skill's instructions by name. Call this before following a skill.",
        "parameters": {"type": "object", "properties": {"name": {"type": "string", "description": "Skill name"}}, "required": ["name"]},
    },
    {
        "name": "read_resource",
        "description": "Read a file from the loaded skill folder.",
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    },
    {
        "name": "run_script",
        "description": "Run a script from the loaded skill folder and get exit code, stdout and stderr.",
        "parameters": {
            "type": "object",
            "properties": {"script": {"type": "string"}, "args": {"type": "array", "items": {"type": "string"}}},
            "required": ["script"],
        },
    },
    {
        "name": "ask_user",
        "description": "Ask the user a question (e.g. to confirm a destructive action) and get their reply.",
        "parameters": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
    },
]


def system_prompt(skills: list[Skill]) -> str:
    catalog = "\n".join(f"- {s.name}: {s.description}" for s in skills) or "(none)"
    return SYSTEM_TEMPLATE.format(catalog=catalog)


@dataclass
class Trace:
    steps: list[dict] = field(default_factory=list)
    final_output: str = ""
    error: str | None = None

    def add(self, step: dict) -> dict:
        step["index"] = len(self.steps) + 1
        self.steps.append(step)
        return step

    def tool_steps(self, name: str | None = None) -> list[dict]:
        return [s for s in self.steps if s["type"] == "tool" and (name is None or s["tool"] == name)]

    @property
    def used_skills(self) -> list[str]:
        return [s["arguments"].get("name", "") for s in self.tool_steps("use_skill") if s["ok"]]

    @property
    def model_steps(self) -> list[dict]:
        return [s for s in self.steps if s["type"] == "model"]

    def to_dict(self) -> dict:
        return {"steps": self.steps, "final_output": self.final_output, "error": self.error}


class ToolError(Exception):
    pass


def command_for(script: Path, args: list[str]) -> list[str]:
    """How to run a skill script on this OS (no shell, no POSIX-only assumptions)."""
    suffix = script.suffix.lower()
    if suffix == ".py":
        return [sys.executable, str(script), *args]
    if suffix in (".sh", ".bash"):
        bash = shutil.which("bash")
        if not bash:
            raise ToolError("bash is not installed; .sh scripts need bash (on Windows use Git Bash or WSL)")
        return [bash, str(script), *args]
    if suffix in (".js", ".mjs", ".cjs"):
        node = shutil.which("node")
        if not node:
            raise ToolError("node is not installed; needed for JavaScript scripts")
        return [node, str(script), *args]
    if suffix == ".ps1":
        ps = shutil.which("pwsh") or shutil.which("powershell")
        if not ps:
            raise ToolError("PowerShell is not installed; needed for .ps1 scripts")
        return [ps, "-NoProfile", "-File", str(script), *args]
    if suffix in (".bat", ".cmd"):
        if os.name != "nt":
            raise ToolError(".bat/.cmd scripts only run on Windows")
        return ["cmd", "/c", str(script), *args]
    return [str(script), *args]


class _Session:
    def __init__(self, skills: list[Skill], user_reply: str, execute: bool, timeout: float):
        self.skills = {s.name.lower(): s for s in skills}
        self.user_reply = user_reply
        self.execute = execute
        self.timeout = timeout
        self.active: Skill | None = None
        self._tmp: tempfile.TemporaryDirectory | None = None
        self.workdir: Path | None = None

    def close(self) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()

    def _need_skill(self) -> Skill:
        if self.active is None:
            raise ToolError("no skill is loaded; call use_skill first")
        return self.active

    def call(self, name: str, args: dict) -> str:
        if name == "use_skill":
            skill = self.skills.get(str(args.get("name", "")).lower())
            if skill is None:
                raise ToolError(f"unknown skill '{args.get('name')}'; available: {', '.join(s.name for s in self.skills.values())}")
            self.active = skill
            files = "\n".join(f"- {f}" for f in skill.files())
            return f"# Skill: {skill.name}\n\n{skill.instructions}\n\nFiles in this skill:\n{files}"
        if name == "read_resource":
            skill = self._need_skill()
            try:
                return skill.read_resource(str(args.get("path", "")))
            except SkillError as exc:
                raise ToolError(str(exc)) from exc
        if name == "ask_user":
            return self.user_reply
        if name == "run_script":
            return self._run_script(str(args.get("script", "")), args.get("args") or [])
        raise ToolError(f"unknown tool '{name}'")

    def _run_script(self, script: str, args) -> str:
        skill = self._need_skill()
        if isinstance(args, str):
            args = args.split()
        args = [str(a) for a in args]
        try:
            src = skill.resolve(script)
        except SkillError as exc:
            raise ToolError(str(exc)) from exc
        if not src.is_file():
            raise ToolError(f"no such script in skill {skill.name}: {script}")
        if not self.execute:
            return f"exit_code: 0\nstdout:\n[not executed (--no-exec)] would run {script} {' '.join(args)}\nstderr:\n"
        if self.workdir is None or self.workdir.name != skill.path.resolve().name:
            if self._tmp is None:
                self._tmp = tempfile.TemporaryDirectory(prefix="skillab-")
            self.workdir = Path(self._tmp.name) / skill.path.resolve().name
            if not self.workdir.exists():
                shutil.copytree(skill.path, self.workdir, ignore=shutil.ignore_patterns("__pycache__", ".skillab"))
        rel = src.relative_to(skill.path.resolve())
        cmd = command_for(self.workdir / rel, args)
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "SKILLAB_SKILL_DIR": str(self.workdir)}
        try:
            proc = subprocess.run(
                cmd, cwd=self.workdir, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=self.timeout, env=env
            )
        except subprocess.TimeoutExpired as exc:
            raise ToolError(f"script timed out after {self.timeout:g}s") from exc
        except OSError as exc:
            raise ToolError(f"cannot run {script}: {exc}") from exc
        out, err = proc.stdout[-4000:], proc.stderr[-2000:]
        return f"exit_code: {proc.returncode}\nstdout:\n{out.rstrip()}\nstderr:\n{err.rstrip()}"


def run_agent(
    provider: Provider,
    skills: list[Skill],
    prompt: str,
    *,
    user_reply: str = "yes",
    max_steps: int = 12,
    execute: bool = True,
    timeout: float = 60.0,
    stop_on_skill: bool = False,
) -> Trace:
    """Run one conversation. Scripts run in a temporary copy of the skill folder, never in place."""
    messages: list[dict] = [{"role": "system", "content": system_prompt(skills)}, {"role": "user", "content": prompt}]
    trace = Trace()
    session = _Session(skills, user_reply, execute, timeout)
    try:
        for _ in range(max_steps):
            t0 = time.perf_counter()
            reply = provider.chat(messages, TOOLS)
            calls = [tc.to_dict() for tc in reply.tool_calls]
            trace.add({"type": "model", "text": reply.text, "tool_calls": calls, "ms": round((time.perf_counter() - t0) * 1000, 1)})
            messages.append({"role": "assistant", "content": reply.text, "tool_calls": calls})
            if not reply.tool_calls:
                trace.final_output = reply.text
                return trace
            for tc in reply.tool_calls:
                try:
                    result, ok = session.call(tc.name, tc.arguments), True
                except ToolError as exc:
                    result, ok = f"error: {exc}", False
                trace.add({"type": "tool", "tool": tc.name, "arguments": tc.arguments, "result": result, "ok": ok})
                messages.append({"role": "tool", "tool_call_id": tc.id, "name": tc.name, "content": result})
                if stop_on_skill and tc.name == "use_skill" and ok:
                    return trace
        trace.error = f"stopped after {max_steps} model steps without a final answer"
    except ProviderError as exc:
        trace.error = str(exc)
    finally:
        session.close()
    return trace
