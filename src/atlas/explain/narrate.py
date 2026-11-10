"""Deterministic template explanation: always available, offline, and verified like any other."""

from __future__ import annotations

from dataclasses import dataclass, field

from atlas.explain.facts import Fact
from atlas.explain.verify import Sentence


@dataclass
class Explanation:
    sentences: list[Sentence]
    facts: list[Fact]
    source: str  # "template" or "llm"
    fallback_reason: str | None = None
    problems: list[str] = field(default_factory=list)
    attempts: int = 0  # model attempts that produced this text (0 for the template)
    # Problems the verifier found in each rejected model attempt (one list per rejected attempt),
    # kept even when a later attempt passed, so a retry that "worked" still shows what it fixed.
    attempt_problems: list[list[str]] = field(default_factory=list)
    # The raw text of each rejected attempt, same order (shown by render() only on a fallback).
    attempt_outputs: list[str] = field(default_factory=list)


def _money(v: float) -> str:
    return f"{v:,.0f}"


def _pct1(v: float) -> str:
    return f"{100 * v:.1f}%"


def template_sentences(facts: list[Fact], keys: dict[str, str]) -> list[Sentence]:
    """Plain-language sentences, each citing the facts behind it."""
    val = {k: next(f.value for f in facts if f.id == i) for k, i in keys.items()}

    def cite(*names: str) -> tuple[str, ...]:
        return tuple(keys[n] for n in names)

    out: list[Sentence] = []
    if val["synthetic"]:
        out.append(
            Sentence(
                "This is simulated data: the figures are demonstrations, not real-world revenue impact.",
                cite("synthetic"),
            )
        )
    out.append(
        Sentence(
            f"Between {val['period_start']} and {val['period_end']}, estimated revenue lost to "
            f"stockouts was {_money(val['lost'])} (a {100 * val['level']:.0f}% range of "
            f"{_money(val['lost_lo'])} to {_money(val['lost_hi'])}), in the dataset's currency.",
            cite("period_start", "period_end", "lost", "level", "lost_lo", "lost_hi"),
        )
    )
    out.append(
        Sentence(
            f"This is an estimate, not a measured amount: about {_pct1(val['loss_share'])} of what "
            f"revenue would have been without stockouts, against {_money(val['observed'])} observed.",
            cite("loss_share", "observed"),
        )
    )
    out.append(
        Sentence(
            f"The top {val['top_k']:.0f} store-SKUs hold an estimated {_pct1(val['top_share'])} of "
            f"that loss; stockouts were flagged on {val['flagged']:,.0f} store-SKU days across "
            f"{val['n_stock']:,.0f} of {val['n_series']:,.0f} store-SKUs.",
            cite("top_k", "top_share", "flagged", "n_stock", "n_series"),
        )
    )
    for i in range(int(val["top_k"])):
        out.append(
            Sentence(
                f"{val[f'item{i}_name']}: estimated {_money(val[f'item{i}_lost'])} lost "
                f"(range {_money(val[f'item{i}_lo'])} to {_money(val[f'item{i}_hi'])}), "
                f"{val[f'item{i}_days']:,.0f} flagged days, confidence {val[f'item{i}_conf']} "
                f"({val[f'item{i}_reasons']}).",
                cite(f"item{i}_name", f"item{i}_lost", f"item{i}_lo", f"item{i}_hi",
                     f"item{i}_days", f"item{i}_conf", f"item{i}_reasons"),
            )
        )
    out.append(
        Sentence(
            f"Low-confidence items make up an estimated {_pct1(val['low_conf'])} of the lost "
            "revenue; treat them as leads to verify, not amounts to book.",
            cite("low_conf"),
        )
    )
    n_missing = int(val["n_missing"])
    if n_missing:
        names = ", ".join(str(val[f"missing{i}"]) for i in range(n_missing))
        out.append(
            Sentence(
                f"These causes are not assessed, and are not counted as zero: {names}.",
                tuple(keys[k] for k in [f"missing{i}" for i in range(n_missing)]),
            )
        )
    if "action0" in val:
        out.append(Sentence(f"Suggested first step: {val['action0']}", cite("action0")))
    return out


def render(expl: Explanation) -> str:
    lines = [f"{s.text} [{', '.join(sorted(s.cites, key=lambda c: int(c[1:])))}]" for s in expl.sentences]
    lines.append("")
    for n, found in enumerate(expl.attempt_problems, start=1):
        lines.append(f"(attempt {n} rejected: {'; '.join(found)})")
        if expl.source == "template" and n <= len(expl.attempt_outputs):
            raw = " / ".join(expl.attempt_outputs[n - 1].split("\n"))
            lines.append(f"(attempt {n} output: {raw[:500]}{'...' if len(raw) > 500 else ''})")
    note = f"; model attempts: {expl.attempts}" if expl.source == "llm" else ""
    lines.append(f"(source: {expl.source}{note}" + (f"; {expl.fallback_reason}" if expl.fallback_reason else "") + ")")
    lines.append("Facts:")
    for f in expl.facts:
        lines.append(f"  {f.id}: {f.value}  [{f.note}; {f.source}]")
    return "\n".join(lines)
