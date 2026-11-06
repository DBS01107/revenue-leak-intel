"""Optional language-model writer. The model sees facts only, and its output must pass the verifier.

Initial implementation. The HTTP call follows the documented Anthropic Messages API but has NOT been
run in development (no network). Everything around it is tested with an injected fake.
Data leaving the machine when this is used: the fact list (aggregates, top store/SKU ids), never raw rows.
"""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Callable

from atlas.api import DatasetStore
from atlas.explain.facts import Fact, collect_facts
from atlas.explain.narrate import Explanation, template_sentences
from atlas.explain.verify import parse_cites, verify

Completer = Callable[[str, str], str]  # (system, user) -> text

SYSTEM = (
    "You write a short plain-language explanation of revenue lost to stockouts for a retail manager. "
    "Use ONLY the facts provided. Write 5 to 8 lines, one sentence per line. End every line with the "
    "ids of the facts it uses in square brackets, for example [F4, F5]. Copy numbers exactly as they "
    "appear in the facts (you may add thousands separators and round to the nearest whole number or, "
    "for shares, one decimal place of a percentage). Say 'estimated' whenever you state an estimate. "
    "If a fact says the dataset is simulated, say so in the first line. Do not name causes other than "
    "the ones in the facts, do not speculate about reasons, and do not predict the future."
)


def facts_prompt(facts: list[Fact]) -> str:
    rows = [{"id": f.id, "value": f.value, "meaning": f.note, "estimate": f.estimate} for f in facts]
    return "Facts:\n" + json.dumps(rows, indent=1) + "\n\nWrite the explanation now."


def anthropic_completer(model: str, api_key: str | None = None, timeout: float = 60.0) -> Completer:
    key = api_key or os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("ANTHROPIC_API_KEY is not set")

    def complete(system: str, user: str) -> str:
        payload = json.dumps(
            {
                "model": model,
                "max_tokens": 1000,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            }
        ).encode()
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=payload,
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read())
        return "".join(b.get("text", "") for b in body.get("content", []) if b.get("type") == "text")

    return complete


def explain(
    store: DatasetStore, dataset_id: str, top: int = 3, complete: Completer | None = None
) -> Explanation:
    """Explain a dataset. With a completer, try the language model and fall back on any failure."""
    facts, keys = collect_facts(store, dataset_id, top)
    reason: str | None = None
    if complete is not None:
        try:
            text = complete(SYSTEM, facts_prompt(facts))
        except (OSError, ValueError, KeyError) as err:
            reason = f"model call failed ({type(err).__name__}); template used"
        else:
            lines = [ln.strip().lstrip("-*• ").strip() for ln in text.splitlines() if ln.strip()]
            sentences = [parse_cites(ln) for ln in lines]
            problems = verify(sentences, facts)
            if not problems:
                return Explanation(sentences, facts, "llm")
            reason = "model output rejected: " + "; ".join(problems[:3]) + "; template used"
    sentences = template_sentences(facts, keys)
    own_problems = verify(sentences, facts)
    if own_problems:
        raise AssertionError(f"template explanation failed verification: {own_problems}")
    return Explanation(sentences, facts, "template", reason)
