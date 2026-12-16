"""Summary statistics for a CSV file: rows, columns, and mean/min/max of numeric columns."""

import csv
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: stats.py FILE.csv", file=sys.stderr)
        return 2
    path = Path(argv[0])
    if not path.is_file():
        print(f"no such file: {path}", file=sys.stderr)
        return 1
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    cols = list(rows[0].keys()) if rows else []
    print(f"rows: {len(rows)}")
    print(f"columns: {', '.join(cols)}")
    for col in cols:
        try:
            values = [float(r[col]) for r in rows]
        except (TypeError, ValueError):
            continue
        mean = sum(values) / len(values)
        print(f"{col}: mean={mean:g} min={min(values):g} max={max(values):g}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
