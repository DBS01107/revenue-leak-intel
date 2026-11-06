"""Atlas explain layer: cited plain-language explanations of served findings (initial implementation).

Numbers come only from the estimators through the public API; language only rephrases them, and a
verifier rejects any sentence it cannot trace to a cited fact. Observation side: no ground truth here.
"""

from atlas.explain.facts import ExplainError, Fact, collect_facts
from atlas.explain.llm import explain
from atlas.explain.narrate import Explanation, render, template_sentences
from atlas.explain.retrieval import DocIndex, Passage
from atlas.explain.verify import Sentence, verify

__all__ = [
    "DocIndex",
    "ExplainError",
    "Explanation",
    "Fact",
    "Passage",
    "Sentence",
    "collect_facts",
    "explain",
    "render",
    "template_sentences",
    "verify",
]
