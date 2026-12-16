"""Rule-based intent parser for chat mode: plain requests -> actions. Works offline; an LLM can refine it."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

MODEL_WORDS = {
    "grok": "grok",
    "xai": "grok",
    "claude": "claude",
    "anthropic": "claude",
    "gpt": "gpt",
    "openai": "gpt",
    "chatgpt": "gpt",
    "ollama": "ollama",
    "llama": "ollama",
    "local": "ollama",
    "fake": "fake",
    "mock": "fake",
    "offline": "fake",
}
ACTIONS = (
    "test", "explain", "compare", "baseline_save", "trigger", "list", "skills", "report",
    "suggest", "describe", "negative", "lint", "init", "help", "quit", "pick", "unknown",
)
NOT_SKILL = {"it", "again", "on", "the", "a", "an", "this", "that", "my", "all", "everything", "failed", "failing", "cases", "case", "with", "skill", "skills", "them", "and"}
PATH_TOKEN = re.compile(r"(?:^|\s)((?:\.{1,2}|~)?[\\/]?[\w.\-]+(?:[\\/][\w.\-]*)+)")
SPEC_TOKEN = re.compile(r"\b(fake|openai|xai|anthropic|ollama|openrouter|compat|grok|claude|gpt):([\w.\-/]+)")


@dataclass
class Intent:
    action: str
    skill: str | None = None
    models: list[str] = field(default_factory=list)
    case: str | None = None
    number: int | None = None
    extra: dict = field(default_factory=dict)
    source: str = "rules"


def _models(t: str) -> list[str]:
    out = []
    for m in SPEC_TOKEN.finditer(t):
        out.append(m.group(0))
    stripped = SPEC_TOKEN.sub(" ", t)
    for word in re.findall(r"[a-z]+", stripped):
        if word in MODEL_WORDS and MODEL_WORDS[word] not in out:
            out.append(MODEL_WORDS[word])
    return out


def _skill(text: str) -> str | None:
    m = PATH_TOKEN.search(text)
    if m and not SPEC_TOKEN.fullmatch(m.group(1).strip()):
        return m.group(1).strip()
    t = text.lower()
    for pat in (r"\bmy ([\w\-]+) skill\b", r"\bthe ([\w\-]+) skill\b", r"\b([\w\-]+) skill\b", r"\bskill ([\w\-]+)\b",
                r"\b(?:test|run|check|try|evaluate|eval|lint)\s+(?:my\s+|the\s+)?([\w\-.]+)", r"\blatest run of ([\w\-]+)"):
        for m in re.finditer(pat, t):
            word = m.group(1)
            if word not in NOT_SKILL and word not in MODEL_WORDS:
                return word
    return None


def _case(t: str) -> str | None:
    m = re.search(r"\b(?:case|trigger|test)\s+#?([\w.\-]+)", t) or re.search(r"#(\d+)", t)
    if m and m.group(1) not in ("fail", "failed", "pass", "passed", "on"):
        return m.group(1)
    return None


def parse_intent(text: str) -> Intent:
    raw = text.strip()
    t = raw.lower()
    if not t:
        return Intent("help")
    m = re.fullmatch(r"\s*(\d+)\s*[.)]?\s*", t)
    if m:
        return Intent("pick", number=int(m.group(1)))
    if t in ("q", "quit", "exit", "bye", "goodbye") or t.startswith(("exit ", "quit ")):
        return Intent("quit")
    if t in ("?", "help", "commands") or t.startswith(("help", "what can you do", "how do i use")):
        return Intent("help")
    if re.search(r"\btighten\b", t) or ("description" in t and any(w in t for w in ("improve", "better", "fix", "rewrite", "suggest"))):
        text_part = raw.split(":", 1)[1].strip() if ":" in raw else None
        return Intent("describe", skill=_skill(raw.split(":", 1)[0]), extra={"text": text_part})
    if re.search(r"\b(why|explain|what went wrong|how come|what happened)\b", t):
        return Intent("explain", skill=_skill(raw) if "latest run of" in t else None, case=_case(t))
    if "rerun" in t or "re-run" in t or ("run" in t and "again" in t):
        return Intent("test", skill=_skill(raw), models=_models(t), extra={"failed_only": "fail" in t})
    if re.search(r"\b(compare|diff|regress\w*|vs\.?)\b", t):
        m = re.search(r"compare\s+(\S+)\s+(?:with|to|and|vs\.?)\s+(\S+)", t)
        extra = {"current": m.group(1), "baseline": m.group(2)} if m and m.group(1) not in ("with", "to") and "baseline" not in m.group(2) else {}
        return Intent("compare", extra=extra)
    if "baseline" in t and re.search(r"\b(save|set|mark|use|make|update)\b", t):
        return Intent("baseline_save")
    if "negative" in t:
        return Intent("negative", skill=_skill(raw))
    if "trigger" in t or "which skill" in t or "select" in t:
        return Intent("trigger", skill=_skill(raw), models=_models(t))
    if re.search(r"\blint\b", t):
        return Intent("lint", skill=_skill(raw))
    if re.search(r"\b(list|show|what)\b.*\bskills\b", t) or t == "skills":
        return Intent("skills")
    if re.search(r"\b(results|runs|history)\b", t) and not re.search(r"\b(test|run)\s+\S+\s+on\b", t):
        return Intent("list")
    if re.search(r"\b(report|dashboard)\b", t):
        return Intent("report")
    if re.search(r"\b(suggest\w*|what next|what now|ideas|options)\b", t):
        return Intent("suggest")
    if re.search(r"\b(init|create|new skill|scaffold)\b", t):
        names = [m.group(1) for m in re.finditer(r"\b(?:called|named|skill)\s+([\w\-]+)", t) if m.group(1) not in ("called", "named")]
        return Intent("init", skill=names[-1] if names else None)
    if re.search(r"\b(test|run|check|try|evaluate|eval|grade|score)\b", t):
        return Intent("test", skill=_skill(raw), models=_models(t))
    return Intent("unknown")
