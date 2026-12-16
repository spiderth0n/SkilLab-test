"""Tiny PDF text extractor for uncompressed PDFs (enough for the demo; use pypdf for real files)."""

import re
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: extract.py FILE.pdf", file=sys.stderr)
        return 2
    path = Path(argv[0])
    if not path.is_file() and (Path("samples") / path.name).is_file():
        path = Path("samples") / path.name
    if not path.is_file():
        print(f"no such file: {argv[0]}", file=sys.stderr)
        return 1
    data = path.read_bytes().decode("latin-1")
    pages = len(re.findall(r"/Type\s*/Page(?!s)", data))
    text = " ".join(m.group(1) for m in re.finditer(r"\((.*?)\)\s*Tj", data))
    print(f"pages: {pages}")
    print(f"text: {text}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
