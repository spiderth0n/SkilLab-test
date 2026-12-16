"""Load and inspect agent skills: a folder with SKILL.md (YAML frontmatter + markdown) and optional files."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

FRONTMATTER_RE = re.compile(r"\A\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
IGNORED_PARTS = {"__pycache__", ".git", ".DS_Store", ".skillab"}


class SkillError(ValueError):
    """A skill folder or SKILL.md that cannot be used."""


def parse_skill_md(text: str) -> tuple[dict, str]:
    """Split SKILL.md into (frontmatter dict, markdown body)."""
    m = FRONTMATTER_RE.match(text)
    if not m:
        raise SkillError("SKILL.md must start with YAML frontmatter between '---' lines")
    try:
        meta = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError as exc:
        raise SkillError(f"invalid YAML frontmatter: {exc}") from exc
    if not isinstance(meta, dict):
        raise SkillError("frontmatter must be a YAML mapping")
    return meta, text[m.end() :].strip("\r\n")


@dataclass
class Skill:
    name: str
    description: str
    instructions: str
    path: Path
    metadata: dict = field(default_factory=dict)

    @property
    def skill_md(self) -> Path:
        return self.path / "SKILL.md"

    def files(self) -> list[str]:
        """All files in the skill folder (posix-style relative paths), SKILL.md first."""
        out = []
        for p in sorted(self.path.rglob("*")):
            if p.is_file() and not (IGNORED_PARTS & set(p.relative_to(self.path).parts)):
                out.append(p.relative_to(self.path).as_posix())
        out.sort(key=lambda s: (s != "SKILL.md", s))
        return out

    @property
    def scripts(self) -> list[str]:
        return [f for f in self.files() if f.startswith("scripts/")]

    def resolve(self, rel: str) -> Path:
        """Resolve a path inside the skill; refuse anything that escapes the folder."""
        rel = str(rel).replace("\\", "/").lstrip("/")
        root = self.path.resolve()
        target = (root / rel).resolve()
        if target != root and root not in target.parents:
            raise SkillError(f"path escapes the skill folder: {rel}")
        return target

    def read_resource(self, rel: str, limit: int = 20000) -> str:
        target = self.resolve(rel)
        if not target.is_file():
            raise SkillError(f"no such file in skill {self.name}: {rel}")
        text = target.read_text(encoding="utf-8", errors="replace")
        return text if len(text) <= limit else text[:limit] + "\n...[truncated]"

    def summary(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "path": self.path.as_posix(),
            "files": self.files(),
        }


def load_skill(path: str | Path) -> Skill:
    p = Path(path).expanduser()
    if p.is_file() and p.name.upper() == "SKILL.MD":
        p = p.parent
    md = p / "SKILL.md"
    if not md.is_file():
        raise SkillError(f"no SKILL.md in {p}")
    meta, body = parse_skill_md(md.read_text(encoding="utf-8"))
    name = str(meta.get("name") or p.resolve().name).strip()
    desc = meta.get("description")
    if not desc or not str(desc).strip():
        raise SkillError(f"{md}: frontmatter needs a non-empty 'description'")
    return Skill(name=name, description=" ".join(str(desc).split()), instructions=body, path=p, metadata=meta)


def discover_skills(root: str | Path) -> list[Skill]:
    """Every skill at or below root (a skill folder itself, or a folder of skills)."""
    r = Path(root).expanduser()
    if (r / "SKILL.md").is_file():
        return [load_skill(r)]
    found = []
    if not r.is_dir():
        return found
    for md in sorted(r.rglob("SKILL.md")):
        if IGNORED_PARTS & set(md.relative_to(r).parts):
            continue
        found.append(load_skill(md.parent))
    return found


def lint_skill(skill: Skill) -> list[str]:
    """Warnings that tend to predict trigger failures or format problems."""
    warnings = []
    if not NAME_RE.match(skill.name):
        warnings.append(f"name '{skill.name}' should be lower-case kebab-case (e.g. pdf-tools)")
    if len(skill.name) > 64:
        warnings.append("name is longer than 64 characters")
    words = skill.description.split()
    if len(skill.description) > 1024:
        warnings.append("description is longer than 1024 characters")
    if len(words) < 8:
        warnings.append("description is very short; agents pick skills from it, so say what it does and when to use it")
    if not re.search(r"\b(use|when|whenever|if)\b", skill.description, re.I):
        warnings.append("description never says when to use the skill (add 'Use when ...')")
    if not skill.instructions.strip():
        warnings.append("SKILL.md has no instructions after the frontmatter")
    for ref in sorted(set(re.findall(r"scripts/[\w./-]+", skill.instructions))):
        ref = ref.rstrip(".")
        if not skill.resolve(ref).is_file():
            warnings.append(f"instructions mention {ref} but the file does not exist")
    if not (skill.path / "cases.yaml").is_file():
        warnings.append("no cases.yaml next to SKILL.md (run 'skillab-test init' to add one)")
    return warnings
