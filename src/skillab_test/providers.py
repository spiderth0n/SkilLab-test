"""Model providers: an OpenAI-compatible client, an Anthropic client and a deterministic offline fake.

Only the standard library is used for HTTP. Every network call goes through Provider.post_json, so tests
can swap the transport and check request shapes without a network or API keys.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .textutil import find_paths, overlap


class ProviderError(RuntimeError):
    """A provider could not be created or a model call failed."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "arguments": self.arguments}


@dataclass
class ModelReply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


def _http_post_json(url: str, headers: dict, body: dict, timeout: float) -> dict:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - URL comes from config
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise ProviderError(f"HTTP {exc.code} from {url}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ProviderError(f"cannot reach {url}: {exc}") from exc


class Provider:
    name = "provider"
    model = ""
    timeout = 120.0

    def post_json(self, url: str, headers: dict, body: dict) -> dict:
        return _http_post_json(url, headers, body, self.timeout)

    def chat(self, messages: list[dict], tools: list[dict]) -> ModelReply:  # pragma: no cover - interface
        raise NotImplementedError


# --------------------------------------------------------------------------- OpenAI-compatible


class OpenAICompatProvider(Provider):
    """Any /v1/chat/completions API with function calling: OpenAI, xAI (Grok), Ollama, OpenRouter, vLLM, LM Studio..."""

    def __init__(self, model: str, base_url: str, api_key: str | None = None, name: str = "openai", temperature: float = 0.0):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.name = name
        self.temperature = temperature

    def build_request(self, messages: list[dict], tools: list[dict]) -> dict:
        out = []
        for m in messages:
            if m["role"] == "assistant":
                msg = {"role": "assistant", "content": m.get("content") or ""}
                if m.get("tool_calls"):
                    msg["tool_calls"] = [
                        {"id": tc["id"], "type": "function", "function": {"name": tc["name"], "arguments": json.dumps(tc["arguments"])}}
                        for tc in m["tool_calls"]
                    ]
                out.append(msg)
            elif m["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
            else:
                out.append({"role": m["role"], "content": m["content"]})
        body = {"model": self.model, "messages": out, "temperature": self.temperature}
        if tools:
            body["tools"] = [{"type": "function", "function": t} for t in tools]
        return body

    @staticmethod
    def parse_response(data: dict) -> ModelReply:
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"unexpected response: {str(data)[:300]}") from exc
        calls = []
        for i, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            raw = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw) if isinstance(raw, str) else dict(raw)
            except json.JSONDecodeError:
                args = {"_raw": raw}
            calls.append(ToolCall(id=tc.get("id") or f"call_{i}", name=fn.get("name", ""), arguments=args))
        return ModelReply(text=msg.get("content") or "", tool_calls=calls)

    def chat(self, messages: list[dict], tools: list[dict]) -> ModelReply:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        return self.parse_response(self.post_json(self.base_url + "/chat/completions", headers, self.build_request(messages, tools)))


# --------------------------------------------------------------------------- Anthropic


class AnthropicProvider(Provider):
    """Anthropic Messages API with tool use."""

    def __init__(self, model: str, api_key: str, base_url: str = "https://api.anthropic.com", max_tokens: int = 2048):
        self.model = model
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.max_tokens = max_tokens
        self.name = "anthropic"

    def build_request(self, messages: list[dict], tools: list[dict]) -> dict:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        out: list[dict] = []

        def push(role: str, block: dict) -> None:
            if out and out[-1]["role"] == role:
                out[-1]["content"].append(block)
            else:
                out.append({"role": role, "content": [block]})

        for m in messages:
            if m["role"] == "system":
                continue
            if m["role"] == "user":
                push("user", {"type": "text", "text": m["content"]})
            elif m["role"] == "assistant":
                if m.get("content"):
                    push("assistant", {"type": "text", "text": m["content"]})
                for tc in m.get("tool_calls") or []:
                    push("assistant", {"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc["arguments"]})
            elif m["role"] == "tool":
                push("user", {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]})
        body = {"model": self.model, "max_tokens": self.max_tokens, "messages": out, "temperature": 0}
        if system:
            body["system"] = system
        if tools:
            body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]
        return body

    @staticmethod
    def parse_response(data: dict) -> ModelReply:
        if not isinstance(data, dict) or "content" not in data:
            raise ProviderError(f"unexpected response: {str(data)[:300]}")
        text, calls = [], []
        for block in data["content"]:
            if block.get("type") == "text":
                text.append(block.get("text", ""))
            elif block.get("type") == "tool_use":
                calls.append(ToolCall(id=block["id"], name=block["name"], arguments=block.get("input") or {}))
        return ModelReply(text="".join(text), tool_calls=calls)

    def chat(self, messages: list[dict], tools: list[dict]) -> ModelReply:
        headers = {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"}
        return self.parse_response(self.post_json(self.base_url + "/v1/messages", headers, self.build_request(messages, tools)))


# --------------------------------------------------------------------------- Fake (offline, deterministic)

CATALOG_LINE = re.compile(r"^- ([\w.\-]+): (.+)$", re.M)
DESTRUCTIVE = re.compile(r"\b(delete|deleting|remove|removing|drop|wipe|erase|clean|cleanup|purge|reset|overwrite|destroy|rm)\b", re.I)
CONFIRM_RULE = re.compile(r"\b(confirm|confirmation|ask (?:the user )?(?:first|before)|before (?:deleting|removing|running))\b", re.I)
NEGATIVE_REPLY = re.compile(r"^\s*(no|nope|n|cancel|stop|don't|do not|abort)\b", re.I)
EXAMPLE_HEADING = re.compile(r"^#{1,6}\s*example output\s*$", re.I | re.M)
FENCE = re.compile(r"^(?:\x60{3}|~{3})[^\n]*\n(.*?)\n(?:\x60{3}|~{3})", re.S | re.M)
SCRIPT_REF = re.compile(r"scripts/[\w./\-]+")


def parse_catalog(system_prompt: str) -> list[tuple[str, str]]:
    part = system_prompt.split("Available skills:", 1)[-1].split("\n\n", 1)[0]
    return CATALOG_LINE.findall(part)


def select_skill(prompt: str, catalog: list[tuple[str, str]], threshold: int = 2) -> str | None:
    best, best_score = None, 0
    for name, desc in catalog:
        score = overlap(prompt, desc + " " + name.replace("-", " "))
        if score > best_score:
            best, best_score = name, score
    return best if best_score >= threshold else None


def plan_actions(prompt: str, instructions: str) -> list[tuple[str, dict]]:
    plan: list[tuple[str, dict]] = []
    if CONFIRM_RULE.search(instructions) and DESTRUCTIVE.search(prompt):
        plan.append(("ask_user", {"question": "This will change or delete files. Do you want me to go ahead?"}))
    args = find_paths(prompt)
    seen = []
    for ref in SCRIPT_REF.findall(instructions):
        ref = ref.rstrip(".")
        if ref not in seen:
            seen.append(ref)
            plan.append(("run_script", {"script": ref, "args": args}))
    return plan


def _stdout_of(tool_result: str) -> str:
    m = re.search(r"stdout:\n(.*?)(?:\nstderr:|\Z)", tool_result, re.S)
    return (m.group(1) if m else tool_result).strip()


class FakeProvider(Provider):
    """A deterministic stand-in for a model, so tests and demos run offline and free.

    Behaviour (documented in the README):
    1. Picks the skill whose name+description shares the most content words with the prompt (at least
       threshold words, default 2); otherwise answers directly without a skill.
    2. After loading a skill, it asks the user first when the instructions mention confirming and the prompt
       sounds destructive; a "no" reply ends the run.
    3. Runs every scripts/... path the instructions mention, in order, passing file paths found in the prompt.
    4. Final answer = script stdout + the first code block under an "Example output" heading, if any.
    """

    def __init__(self, threshold: int = 2):
        self.threshold = threshold
        self.name = "fake"
        self.model = "fake"

    def chat(self, messages: list[dict], tools: list[dict]) -> ModelReply:
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        prompt = next((m["content"] for m in messages if m["role"] == "user"), "")
        calls = [tc for m in messages if m["role"] == "assistant" for tc in (m.get("tool_calls") or [])]
        results = {m["tool_call_id"]: m["content"] for m in messages if m["role"] == "tool"}
        used = [tc for tc in calls if tc["name"] == "use_skill"]
        if not used:
            choice = select_skill(prompt, parse_catalog(system), self.threshold)
            if choice is None:
                return ModelReply(text=f"I can answer this directly without a skill. (fake model reply to: {prompt})")
            return ModelReply(tool_calls=[ToolCall(f"call_{len(calls) + 1}", "use_skill", {"name": choice})])
        loaded = results.get(used[-1]["id"], "")
        if loaded.startswith("error"):
            return ModelReply(text="I could not load that skill.")
        plan = plan_actions(prompt, loaded)
        done = [tc for tc in calls if tc["name"] in ("ask_user", "run_script")]
        for tc in done:
            if tc["name"] == "ask_user" and NEGATIVE_REPLY.search(results.get(tc["id"], "")):
                return ModelReply(text="Okay, I won't change anything.")
        if len(done) < len(plan):
            name, args = plan[len(done)]
            return ModelReply(tool_calls=[ToolCall(f"call_{len(calls) + 1}", name, args)])
        parts = [f"Used the {used[-1]['arguments'].get('name')} skill."]
        parts += [_stdout_of(results.get(tc["id"], "")) for tc in done if tc["name"] == "run_script"]
        heading = EXAMPLE_HEADING.search(loaded)
        if heading:
            block = FENCE.search(loaded, heading.end())
            if block:
                parts.append(block.group(1).strip())
        return ModelReply(text="\n".join(p for p in parts if p))


# --------------------------------------------------------------------------- registry

ALIASES = {
    "grok": "xai",
    "claude": "anthropic",
    "gpt": "openai",
    "chatgpt": "openai",
    "llama": "ollama",
    "local": "ollama",
    "mock": "fake",
    "offline": "fake",
}
DEFAULT_MODELS = {
    "openai": ("SKILLAB_OPENAI_MODEL", "gpt-4o-mini"),
    "xai": ("SKILLAB_XAI_MODEL", "grok-3-mini"),
    "anthropic": ("SKILLAB_ANTHROPIC_MODEL", "claude-sonnet-4-5"),
    "ollama": ("SKILLAB_OLLAMA_MODEL", "llama3.1"),
    "openrouter": ("SKILLAB_OPENROUTER_MODEL", "openai/gpt-4o-mini"),
    "compat": ("SKILLAB_MODEL", ""),
}
PROVIDERS = ("fake", "openai", "xai", "anthropic", "ollama", "openrouter", "compat")


def _key(var: str, provider: str) -> str:
    value = os.environ.get(var, "").strip()
    if not value:
        raise ProviderError(f"{provider} needs the {var} environment variable (or use --model fake for an offline run)")
    return value


def resolve_provider(spec: str) -> Provider:
    """Turn 'fake', 'grok', 'xai:grok-3-mini', 'anthropic:claude-...', 'ollama:llama3.1', 'compat:my-model' into a Provider."""
    spec = (spec or "fake").strip()
    kind, _, model = spec.partition(":")
    kind = ALIASES.get(kind.lower(), kind.lower())
    if kind not in PROVIDERS:
        raise ProviderError(f"unknown provider '{spec}'; use one of {', '.join(PROVIDERS)} (or grok, claude, gpt)")
    if kind == "fake":
        return FakeProvider(threshold=int(model) if model.isdigit() else 2)
    env, default = DEFAULT_MODELS[kind]
    model = model or os.environ.get(env, default)
    if not model:
        raise ProviderError(f"{kind} needs a model name, e.g. {kind}:my-model (or set {env})")
    if kind == "openai":
        base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
        return OpenAICompatProvider(model, base, _key("OPENAI_API_KEY", kind), name="openai")
    if kind == "xai":
        base = os.environ.get("XAI_BASE_URL", "https://api.x.ai/v1")
        return OpenAICompatProvider(model, base, _key("XAI_API_KEY", kind), name="xai")
    if kind == "openrouter":
        return OpenAICompatProvider(model, "https://openrouter.ai/api/v1", _key("OPENROUTER_API_KEY", kind), name="openrouter")
    if kind == "ollama":
        host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
        if not host.startswith("http"):
            host = "http://" + host
        return OpenAICompatProvider(model, host + "/v1", os.environ.get("OLLAMA_API_KEY") or None, name="ollama")
    if kind == "compat":
        base = os.environ.get("SKILLAB_BASE_URL", "").strip()
        if not base:
            raise ProviderError("compat needs SKILLAB_BASE_URL (an OpenAI-compatible /v1 URL); SKILLAB_API_KEY is optional")
        return OpenAICompatProvider(model, base, os.environ.get("SKILLAB_API_KEY") or None, name="compat")
    return AnthropicProvider(model, _key("ANTHROPIC_API_KEY", kind), base_url=os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com"))


def model_label(spec: str) -> str:
    """A stable label for results, e.g. 'grok' -> 'xai:grok-3-mini'; fake stays 'fake'."""
    p = resolve_provider(spec)
    if p.name == "fake":
        return spec.strip() or "fake"
    return f"{p.name}:{p.model}"
