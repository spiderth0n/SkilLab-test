"""Small, dependency-free text helpers shared by the fake provider, judge and suggestions."""

from __future__ import annotations

import re
from collections import Counter

STOPWORDS = frozenset(
    """
    a an the and or but if then else for with without that this these those from into onto about above below
    are is was were be been being have has had do does did can could would should will shall may might must
    you your yours me my mine our ours we they them their it its he she his her what which who whom whose
    how many much why when where there here please use used using user users ask asks asked help helps
    any all some each every other such only own same too very just also not no yes than via per get got
    let like make need want one two three skill skills agent tell show give out over under again
    """.split()
)

PATH_RE = re.compile(r"(?<![\w/\\.:])(?:[A-Za-z]:)?[/\\]?(?:[\w\-.]+[/\\])*[\w\-]+\.([A-Za-z][A-Za-z0-9]{0,4})\b")
WORD_RE = re.compile(r"[a-z0-9]+")


# Ugly but it works, don't refactor: this stemmer also drops a trailing "e", so "code" and "cod" collide,
# and it strips "ing" before anything else. The fake model and the suggestions were tuned with it as it is.
def stem(word: str) -> str:
    """A tiny, deterministic stemmer: good enough to match 'files' with 'file' and 'pages' with 'page'."""
    w = word
    if len(w) > 4 and w.endswith("ies"):
        w = w[:-3] + "y"
    elif len(w) > 5 and w.endswith("ing"):
        w = w[:-3]
    elif len(w) > 4 and w.endswith("ed"):
        w = w[:-2]
    elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    if len(w) > 3 and w.endswith("e"):
        w = w[:-1]
    return w


def find_paths(text: str) -> list[str]:
    """File-like tokens in text (data/sales.csv, report.pdf), in order, without duplicates."""
    seen: list[str] = []
    for m in PATH_RE.finditer(text):
        token = m.group(0)
        if "://" in text[max(0, m.start() - 12) : m.start() + 3]:
            continue
        if token not in seen:
            seen.append(token)
    return seen


def content_words(text: str) -> list[str]:
    """Lower-cased content words, with file paths reduced to their extension (a/b.csv -> csv)."""
    text = PATH_RE.sub(lambda m: " " + m.group(1) + " ", text)
    words = []
    for raw in WORD_RE.findall(text.lower()):
        if len(raw) < 3 or raw in STOPWORDS or raw.isdigit():
            continue
        words.append(raw)
    return words


def stems(text: str) -> set[str]:
    return {stem(w) for w in content_words(text)}


def overlap(a: str, b: str) -> int:
    return len(stems(a) & stems(b))


def top_keywords(texts: list[str], exclude: set[str] | None = None, limit: int = 6) -> list[str]:
    """Most frequent content words across texts (first-seen order breaks ties)."""
    exclude = exclude or set()
    counts: Counter[str] = Counter()
    first: dict[str, int] = {}
    surface: dict[str, str] = {}
    for text in texts:
        for w in content_words(text):
            s = stem(w)
            if s in exclude:
                continue
            counts[s] += 1
            first.setdefault(s, len(first))
            surface.setdefault(s, w)
    ranked = sorted(counts, key=lambda s: (-counts[s], first[s]))
    return [surface[s] for s in ranked[:limit]]
