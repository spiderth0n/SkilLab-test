"""Numbered-choice prompts that also accept free text, and the 'init' wizard that uses them."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

TEMPLATES = {
    "basic": "Instructions only (no scripts)",
    "script": "Runs a bundled Python script",
    "destructive": "Changes or deletes things, so it must ask first",
}


def choose(
    question: str,
    options: list[str],
    default: int = 1,
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
    allow_free_text: bool = True,
) -> tuple[int | None, str]:
    """Show numbered options; return (index, text). Free text returns (None, text). Empty input picks the default."""
    print_fn(question)
    for i, opt in enumerate(options, 1):
        print_fn(f"  {i}. {opt}" + ("  (default)" if i == default else ""))
    hint = f"Choose 1-{len(options)}" + (" or type your own" if allow_free_text else "")
    while True:
        try:
            raw = input_fn(f"{hint} [{default}]: ").strip()
        except EOFError:
            raw = ""
        if not raw:
            return default - 1, options[default - 1]
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return int(raw) - 1, options[int(raw) - 1]
        if allow_free_text and not raw.isdigit():
            return None, raw
        print_fn(f"Please enter a number between 1 and {len(options)}.")


def ask(question: str, default: str = "", input_fn: Callable[[str], str] = input) -> str:
    try:
        raw = input_fn(f"{question}" + (f" [{default}]" if default else "") + ": ").strip()
    except EOFError:
        raw = ""
    return raw or default


def skill_md(name: str, description: str, template: str) -> str:
    body = {
        "basic": "Follow these steps:\n\n1. Read the user's request carefully.\n2. Do the task.\n3. Reply with a short summary.\n",
        "script": "1. Run `scripts/main.py` with the file the user mentions.\n2. Report its output in plain words.\n\n## Example output\n\n~~~\nprocessed 1 file\n~~~\n",
        "destructive": "1. Run `scripts/plan.py` to list what would change.\n2. Always ask the user to confirm before deleting or changing anything.\n3. Only if they agree, run `scripts/apply.py`.\n",
    }[template].replace("`", "\x60")
    return f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n\n{body}"


def cases_yaml(name: str, template: str, positive: str, negative: str) -> str:
    expect = {"basic": "      uses_skill: true\n", "script": "      uses_skill: true\n      calls_script: scripts/main.py\n",
              "destructive": "      uses_skill: true\n      asks_confirmation: true\n"}[template]
    return (
        "# cases.yaml for " + name + " - see the SkilLab-test README for every check.\n"
        "defaults:\n  models: [fake]\n  runs: 1\n\n"
        "cases:\n"
        f"  - id: happy-path\n    prompt: {positive!r}\n    expect:\n{expect}\n"
        "triggers:\n"
        f"  - id: unrelated\n    prompt: {negative!r}\n    expect_skill: null\n"
    )


SCRIPTS = {
    "script": {"scripts/main.py": "import sys\n\nprint(f'processed {max(len(sys.argv) - 1, 1)} file(s)')\n"},
    "destructive": {
        "scripts/plan.py": "print('would change 0 files')\n",
        "scripts/apply.py": "print('changed 0 files')\n",
    },
}


def init_skill(target: Path, name: str, description: str, template: str, positive: str, negative: str, overwrite: bool = False) -> list[Path]:
    if template not in TEMPLATES:
        raise ValueError(f"unknown template '{template}' (choose from {', '.join(TEMPLATES)})")
    if (target / "SKILL.md").exists() and not overwrite:
        raise FileExistsError(f"{target / 'SKILL.md'} already exists")
    target.mkdir(parents=True, exist_ok=True)
    written = []
    files = {"SKILL.md": skill_md(name, description, template), "cases.yaml": cases_yaml(name, template, positive, negative)}
    files.update(SCRIPTS.get(template, {}))
    for rel, content in files.items():
        p = target / rel
        if rel == "cases.yaml" and p.exists() and not overwrite:
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        written.append(p)
    return written


def wizard(target: Path, input_fn: Callable[[str], str] = input, print_fn: Callable[[str], None] = print) -> dict:
    """Interactive: numbered choices plus free text at every step."""
    default_name = target.name.lower().replace(" ", "-") or "my-skill"
    name = ask("Skill name (kebab-case)", default_name, input_fn)
    idx, text = choose("What kind of skill is it?", [f"{k}: {v}" for k, v in TEMPLATES.items()], 1, input_fn, print_fn)
    template = list(TEMPLATES)[idx] if idx is not None else ("destructive" if any(w in text.lower() for w in ("delete", "remove", "change")) else "basic")
    idx, desc = choose(
        "Description (agents decide whether to use the skill from this line):",
        [f"Does X for Y files. Use when the user asks to X or mentions Y. ({name})", "I'll type my own"],
        1,
        input_fn,
        print_fn,
    )
    if idx == 1 or (idx == 0 and "X for Y" in desc):
        desc = ask("Your description", f"Helps with {name.replace('-', ' ')}. Use when the user asks about {name.replace('-', ' ')}.", input_fn)
    desc = desc.replace(f" ({name})", "")
    idx, positive = choose("A prompt that SHOULD use the skill:", [f"Please use {name.replace('-', ' ')} on my file", "I'll type one"], 2, input_fn, print_fn)
    if idx == 1:
        positive = ask("Prompt that should trigger it", f"Please use {name.replace('-', ' ')} on my file", input_fn)
    idx, negative = choose("A prompt that must NOT use it:", ["What's the weather like today?", "Tell me a joke", "I'll type one"], 1, input_fn, print_fn)
    if idx == 2:
        negative = ask("Prompt that must not trigger it", "What's the weather like today?", input_fn)
    written = init_skill(target, name, desc, template, positive, negative)
    return {"name": name, "template": template, "description": desc, "files": [p.as_posix() for p in written]}
