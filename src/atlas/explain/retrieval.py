"""Retrieval over the project docs (BM25, stdlib). Answers are the passages themselves, with sources.

Extractive on purpose: nothing is paraphrased, so a returned passage cannot misstate the docs.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

TOKEN = re.compile(r"[a-z0-9]+")
STOP = frozenset(
    ["a", "an", "and", "are", "as", "at", "be", "by", "do", "does", "for", "from", "how", "i", "in", "is", "it", "its", "of", "on", "or", "that", "the", "this", "to", "was", "we", "what", "when", "where", "which", "who", "why", "with", "you", "your"]
)
ROW = re.compile(r"^\|\s*(D\d+|RQ\d+|Primary)\s*\|")
K1, B = 1.5, 0.75


@dataclass(frozen=True)
class Passage:
    source: str  # e.g. docs/FINDINGS.md
    heading: str
    text: str
    score: float = 0.0


def excerpt(text: str, limit: int = 700) -> str:
    """Shorten to at most ``limit`` characters, cutting at a sentence or line end, never mid-word."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    cut = max(head.rfind(". "), head.rfind(".\n"), head.rfind("\n"))
    if cut < limit // 2:
        cut = head.rfind(" ")
    if cut <= 0:
        return head + " ..."
    return head[: cut + 1 if head[cut] in ".\n" else cut].rstrip() + " ..."


def tokenize(text: str) -> list[str]:
    out = []
    for tok in TOKEN.findall(text.lower().replace("_", " ")):
        if tok in STOP:
            continue
        out.append(tok[:-1] if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss") else tok)
    return out


def _chunks(path: Path, label: str) -> list[Passage]:
    out: list[Passage] = []
    heading = path.stem
    body: list[str] = []

    def flush() -> None:
        text = "\n".join(body).strip()
        if text:
            out.append(Passage(label, heading, text))
        body.clear()

    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            flush()
            heading = line.lstrip("# ").strip()
        elif ROW.match(line):
            flush()
            out.append(Passage(label, line.split("|")[1].strip(), line.strip("| ").strip()))
        else:
            body.append(line)
    flush()
    return out


class DocIndex:
    def __init__(self, passages: list[Passage]) -> None:
        self.passages = passages
        # the heading counts twice, so a section about X outranks a passing mention of X
        self._tokens = [tokenize(f"{p.heading} {p.heading} {p.text}") for p in passages]
        self._avg = (sum(len(t) for t in self._tokens) / len(self._tokens)) if passages else 0.0
        df: Counter[str] = Counter()
        for toks in self._tokens:
            df.update(set(toks))
        n = len(passages)
        self._idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}
        self._tf = [Counter(t) for t in self._tokens]

    @classmethod
    def build(cls, root: Path) -> DocIndex:
        """Index README.md and docs/*.md under ``root``."""
        files = [root / "README.md", *sorted((root / "docs").glob("*.md"))]
        passages: list[Passage] = []
        for path in files:
            if path.is_file():
                passages.extend(_chunks(path, str(path.relative_to(root))))
        return cls(passages)

    def search(self, query: str, k: int = 3) -> list[Passage]:
        terms = tokenize(query)
        if not terms or not self.passages:
            return []
        scored = []
        for i, tf in enumerate(self._tf):
            length = len(self._tokens[i])
            score = 0.0
            for t in set(terms):
                f = tf.get(t, 0)
                if f:
                    norm = f * (K1 + 1) / (f + K1 * (1 - B + B * length / self._avg))
                    score += self._idf[t] * norm
            if score > 0:
                scored.append((score, i))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [
            Passage(self.passages[i].source, self.passages[i].heading, self.passages[i].text, s)
            for s, i in scored[:k]
        ]
