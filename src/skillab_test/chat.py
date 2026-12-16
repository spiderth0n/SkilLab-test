"""Conversational mode: 'test my pdf skill on grok and claude', 'why did case 3 fail?', or just '2' to pick a suggestion."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

from .intents import ACTIONS, Intent, parse_intent
from .providers import Provider, ProviderError, resolve_provider
from .render import render
from .suggestions import starters

HELP = """I can test and debug agent skills. Try:
  test ./examples/csv-stats            run a skill's cases (offline fake model by default)
  test my pdf skill on grok and claude run on real models (needs XAI_API_KEY / ANTHROPIC_API_KEY)
  why did case 2 fail?                 show the failing step, trace and advice
  rerun failed cases                   only the cases that failed last time
  save as baseline / compare with baseline
  run trigger tests on ./examples      does the agent pick the right skill, or none?
  list results / list skills / report / suggestions
Pick any numbered option by typing its number. 'quit' to leave."""

LLM_SYSTEM = (
    "You turn a user's request to a skill-testing tool into JSON. Reply with JSON only, keys: "
    '"action" (one of: ' + ", ".join(ACTIONS) + '), "skill" (string or null), "models" (list of: grok, claude, gpt, ollama, fake), '
    '"case" (string or null).'
)


@dataclass
class ChatReply:
    text: str
    suggestions: list[str] = field(default_factory=list)
    intent: str = "unknown"
    data: dict | None = None
    ok: bool = True


class ChatSession:
    def __init__(self, service, llm: Provider | None = None):
        self.service = service
        self.suggestions: list[str] = starters()
        self.last_skill: str | None = None
        self.llm = llm
        if llm is None and os.environ.get("SKILLAB_CHAT_MODEL"):
            try:
                self.llm = resolve_provider(os.environ["SKILLAB_CHAT_MODEL"])
            except ProviderError:
                self.llm = None

    def _llm_intent(self, text: str) -> Intent | None:
        if self.llm is None:
            return None
        try:
            reply = self.llm.chat([{"role": "system", "content": LLM_SYSTEM}, {"role": "user", "content": text}], [])
            m = re.search(r"\{.*\}", reply.text, re.S)
            data = json.loads(m.group(0)) if m else None
        except (ProviderError, json.JSONDecodeError, AttributeError):
            return None
        if not isinstance(data, dict) or data.get("action") not in ACTIONS:
            return None
        models = [str(x) for x in data.get("models") or []]
        return Intent(str(data["action"]), skill=data.get("skill") or None, models=models, case=data.get("case") or None, source="llm")

    def _reply(self, env: dict, intent: str) -> ChatReply:
        self.suggestions = env.get("suggestions") or self.suggestions
        return ChatReply(render(env), list(env.get("suggestions") or []), intent, env.get("data"), env.get("ok", True))

    def _text(self, text: str, intent: str, suggestions: list[str] | None = None, ok: bool = True) -> ChatReply:
        if suggestions is not None:
            self.suggestions = suggestions
        from .render import suggestions_block

        return ChatReply((text + suggestions_block(self.suggestions)).strip(), list(self.suggestions), intent, None, ok)

    def handle(self, message: str, _depth: int = 0) -> ChatReply:
        intent = parse_intent(message)
        if intent.action not in ("pick", "quit", "help") and self.llm is not None:
            better = self._llm_intent(message)
            if better is not None:
                intent = better
        svc = self.service
        a = intent.action

        if a == "pick":
            n = intent.number or 0
            if not 1 <= n <= len(self.suggestions) or _depth:
                return self._text(f"There is no option {n}.", "pick", ok=False)
            choice = re.sub(r"\s*\(.*\)\s*$", "", self.suggestions[n - 1])
            return self.handle(choice, _depth + 1)
        if a == "quit":
            return ChatReply("Bye!", [], "quit")
        if a == "help":
            return self._text(HELP, "help", starters())
        if a == "test":
            skill = intent.skill or self.last_skill
            if not skill:
                skills = svc.known_skills()
                return self._text("Which skill should I test?", "test", [f"test {s.name}" for s in skills[:5]] or ["create a skill: skillab-test init my-skill"])
            failed_only = bool(intent.extra.get("failed_only"))
            env = svc.test(skill, models=intent.models or None, failed_only=failed_only)
            if env["ok"] and env["data"].get("skill"):
                self.last_skill = env["data"]["skill"]
            return self._reply(env, "test")
        if a == "explain":
            env = svc.explain("latest", intent.case)
            return self._reply(env, "explain")
        if a == "compare":
            env = svc.compare(intent.extra.get("current", "latest"), intent.extra.get("baseline"))
            return self._reply(env, "compare")
        if a == "baseline_save":
            return self._reply(svc.save_baseline("latest"), "baseline_save")
        if a == "trigger":
            root = intent.skill or "examples"
            return self._reply(svc.trigger(root, models=intent.models or None), "trigger")
        if a == "list":
            return self._reply(svc.results(), "list")
        if a == "skills":
            return self._reply(svc.list_skills(), "skills")
        if a == "report":
            return self._reply(svc.report(), "report")
        if a == "suggest":
            return self._reply(svc.suggest(), "suggest")
        if a == "lint":
            skill = intent.skill or self.last_skill
            if not skill:
                return self._text("Which skill should I lint?", "lint", [f"lint {s.name}" for s in svc.known_skills()[:5]])
            return self._reply(svc.lint(skill), "lint")
        if a == "describe":
            text = intent.extra.get("text")
            if text:
                return self._text(
                    "Suggested description (paste it into the 'description:' line of SKILL.md):\n  " + text
                    + "\nThen run the tests again and compare with the baseline.",
                    "describe",
                    ["save this run as baseline", "rerun failed cases", "compare with baseline"],
                )
            env = svc.suggest()
            hints = [s for s in env["suggestions"] if s.startswith("tighten description")]
            if hints:
                return self.handle(hints[0], _depth + 1)
            return self._text("I don't have a description suggestion yet; test the skill first.", "describe")
        if a == "negative":
            snippet = "triggers:\n  - prompt: \"<something users ask that this skill must ignore>\"\n    expect_skill: null"
            return self._text("Add a negative trigger case to cases.yaml, for example:\n" + snippet, "negative", ["test it again", "run trigger tests on ./examples"])
        if a == "init":
            name = intent.skill or "my-skill"
            return self._text(f"Run the wizard in a terminal: skillab-test init {name}\n(it asks a few numbered questions and writes SKILL.md and cases.yaml)", "init", [f"test ./{name}", "help"])
        return self._text("Sorry, I didn't get that. Type 'help' or pick an option.", "unknown", ok=False)
