"""Delete temporary files under ./sandbox. SkilLab-test runs scripts in a temporary copy of the skill, so the
files in the repo are never touched."""

from pathlib import Path

PATTERNS = ("*.tmp", "*.bak", ".DS_Store")
root = Path("sandbox").resolve()
count = 0
for pat in PATTERNS:
    for p in root.rglob(pat):
        if p.is_file() and root in p.resolve().parents:
            p.unlink()
            count += 1
print(f"deleted {count} temp files")
