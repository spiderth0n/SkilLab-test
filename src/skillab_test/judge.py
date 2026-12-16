"""Optional LLM judge for rubric checks, plus a deterministic fake judge for offline runs."""

from __future__ import annotations

import json
import re

from .providers import Provider, ProviderError, resolve_provider
from .textutil import stems

JUDGE_SYSTEM = (
    "You are a strict grader of AI agent transcripts. Decide whether the agent's final output satisfies the rubric. "
    'Reply with JSON only: {"pass": true|false, "reason": "<one sentence>"}'
)


class FakeJudge:
    """Passes when at least half of the rubric's content words appear in the output. A stand-in, not a real grader."""

    name = "fake"

    def grade(self, rubric: str, prompt: str, output: str) -> tuple[bool, str]:
        want = stems(rubric)
        if not want:
            return True, "empty rubric"
        have = stems(output)
        hit = sorted(want & have)
        ratio = len(hit) / len(want)
        return ratio >= 0.5, f"fake judge: {len(hit)}/{len(want)} rubric words found ({', '.join(hit) or 'none'})"


class LLMJudge:
    def __init__(self, provider: Provider):
        self.provider = provider
        self.name = f"{provider.name}:{provider.model}"

    def grade(self, rubric: str, prompt: str, output: str) -> tuple[bool, str]:
        messages = [
            {"role": "system", "content": JUDGE_SYSTEM},
            {"role": "user", "content": f"Rubric:\n{rubric}\n\nUser prompt:\n{prompt}\n\nAgent final output:\n{output}"},
        ]
        try:
            reply = self.provider.chat(messages, [])
        except ProviderError as exc:
            return False, f"judge error: {exc}"
        m = re.search(r"\{.*\}", reply.text, re.S)
        if not m:
            return False, f"judge reply was not JSON: {reply.text[:200]}"
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return False, f"judge reply was not JSON: {reply.text[:200]}"
        return bool(data.get("pass")), str(data.get("reason", ""))


def make_judge(spec: str | None):
    if not spec:
        return None
    if str(spec).strip().lower() in ("fake", "mock", "offline"):
        return FakeJudge()
    return LLMJudge(resolve_provider(str(spec)))
