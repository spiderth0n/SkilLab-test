"""SkilLab-test: a test bench for AI agent skills (SKILL.md folders)."""

__version__ = "0.1.0"

from .cases import Case, CaseFile, TriggerCase, load_cases
from .runner import run_tests, run_trigger_tests
from .service import Service
from .skill import Skill, discover_skills, load_skill

__all__ = [
    "Case",
    "CaseFile",
    "Service",
    "Skill",
    "TriggerCase",
    "__version__",
    "discover_skills",
    "load_cases",
    "load_skill",
    "run_tests",
    "run_trigger_tests",
]
