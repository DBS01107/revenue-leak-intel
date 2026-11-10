"""Verifier: a sentence is accepted only if it cites known facts and uses no number they lack."""

from __future__ import annotations

import re
from dataclasses import dataclass

from atlas.explain.facts import NUMERIC_KINDS, Fact, display_value

CITE = re.compile(r"\[(F\d+(?:\s*,\s*F\d+)*)\]")
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?%?")
BANNED = re.compile(
    r"\b(caused|because|due to|will|forecast|predict|predicts|guarantee|guaranteed|definitely|"
    r"certainly|proves|proven)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Sentence:
    text: str  # without citation marks
    cites: tuple[str, ...]


def parse_cites(line: str) -> Sentence:
    """Split one output line into text and the fact ids it cites."""
    ids: list[str] = []
    for group in CITE.findall(line):
        ids.extend(part.strip() for part in group.split(","))
    text = re.sub(r"\s+([.,;:!?])", r"\1", CITE.sub("", line).strip())  # models leave "level ." behind
    return Sentence(text, tuple(dict.fromkeys(ids)))


def _decimals(token: str) -> int:
    raw = token.rstrip("%").rstrip(",")
    return len(raw.split(".")[1]) if "." in raw else 0


def _strip_labels(text: str, cited: list[Fact]) -> str:
    labels = sorted((str(f.value) for f in cited if f.kind == "label"), key=len, reverse=True)
    for label in labels:
        text = text.replace(label, " ")
    return text


NUMBER_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty"]


def _written_count(f: Fact, text: str) -> bool:
    """A count may be written in words ('four causes') as well as digits."""
    value = float(f.value)
    if value != int(value) or not 0 <= int(value) < len(NUMBER_WORDS):
        return False
    return re.search(rf"\b{NUMBER_WORDS[int(value)]}\b", text, re.IGNORECASE) is not None


def _number_ok(token: str, cited: list[Fact]) -> bool:
    pct = token.endswith("%")
    raw = token.rstrip("%").rstrip(",")
    decimals = len(raw.split(".")[1]) if "." in raw else 0
    num = float(raw.replace(",", ""))
    tol = 0.5 * 10 ** (-decimals) + 1e-9
    for f in cited:
        if f.kind not in NUMERIC_KINDS:
            continue
        if pct != (f.kind == "share"):
            continue
        target = 100.0 * float(f.value) if pct else float(f.value)
        if abs(num - target) <= tol:
            return True
    return False


def verify(sentences: list[Sentence], facts: list[Fact]) -> list[str]:
    """Return a list of problems; an empty list means the explanation is accepted."""
    by_id = {f.id: f for f in facts}
    problems: list[str] = []
    if not sentences:
        return ["no sentences"]
    for n, s in enumerate(sentences, start=1):
        where = f"sentence {n}"
        if not s.cites:
            problems.append(f"{where}: no citation")
            continue
        unknown = [c for c in s.cites if c not in by_id]
        if unknown:
            problems.append(f"{where}: unknown fact {', '.join(unknown)}")
            continue
        cited = [by_id[c] for c in s.cites]
        text = _strip_labels(s.text, cited)
        for token in NUMBER.findall(text):
            if not _number_ok(token, cited):
                problems.append(f"{where}: number {token} is not in the cited facts")
            elif token.endswith("%") and _decimals(token) > 1:
                problems.append(f"{where}: {token} is too precise for an estimate (use one decimal, like 6.3%)")
            elif not token.endswith("%") and _decimals(token) > 0:
                problems.append(f"{where}: {token} is too precise for an estimate (use a whole number)")
        tokens = NUMBER.findall(text)
        for f in cited:
            if f.kind == "label" and str(f.value).lower() not in s.text.lower():
                problems.append(f"{where}: cites {f.id} but does not say '{f.value}'")
            if (
                f.kind in NUMERIC_KINDS
                and not any(_number_ok(t, [f]) for t in tokens)
                and not (f.kind == "count" and _written_count(f, s.text))
            ):
                problems.append(
                    f"{where}: cites {f.id} ({f.note}) but its figure is not in the sentence; "
                    f"write {display_value(f)} in it"
                )
            if f.says and not re.search(f.says, s.text, re.IGNORECASE):
                problems.append(f"{where}: {f.id} ({f.note}) must be described as such")
            clash = [c for c in f.not_with if c in s.cites]
            if clash:
                problems.append(
                    f"{where}: {f.id} ({f.note}) cannot be cited with {', '.join(clash)}: different scope"
                )
        if BANNED.search(s.text):
            problems.append(f"{where}: contains a word the explainer may not use")
        if any(f.estimate for f in cited) and not re.search(r"estimat", s.text, re.IGNORECASE):
            problems.append(f"{where}: cites an estimate but does not say so")
        for f in cited:
            absent = [r for r in f.requires if r not in s.cites]
            if absent:
                problems.append(f"{where}: gives {f.id} without its range ({', '.join(absent)})")
    for f in facts:
        if not f.required:
            continue
        hits = [s for s in sentences if f.id in s.cites]
        if not hits:
            problems.append(
                f"{f.id} ({f.note}) is required but no sentence cites it; "
                f"add a sentence that states {display_value(f)} and cites [{f.id}]"
            )
        elif f.kind == "label" and not any(str(f.value).lower() in s.text.lower() for s in hits):
            problems.append(f"{f.id}: a sentence cites it but does not name it ({f.value})")
    synthetic = [f for f in facts if f.kind == "flag" and f.value is True]
    if synthetic and not any(
        synthetic[0].id in s.cites and re.search(r"simulated|synthetic", s.text, re.IGNORECASE)
        for s in sentences
    ):
        problems.append("dataset is simulated but no sentence says so")
    return problems
