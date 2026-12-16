"""List temporary files under ./sandbox (the demo project inside this skill)."""

from pathlib import Path

PATTERNS = ("*.tmp", "*.bak", ".DS_Store")
root = Path("sandbox")
found = sorted({p for pat in PATTERNS for p in root.rglob(pat) if p.is_file()})
print(f"found {len(found)} temp files")
for p in found:
    print(f"  {p.as_posix()}")
