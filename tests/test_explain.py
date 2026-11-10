"""Explain layer: facts, verifier, template writer, model fallback, doc retrieval."""

import contextlib
import io
import json
import os
import pathlib
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Self
from unittest import mock

import pytest

from atlas.api import Dataset, DatasetStore, handle_request
from atlas.api.demo import demo_dataset
from atlas.explain import (
    DocIndex,
    ExplainError,
    Fact,
    Sentence,
    collect_facts,
    explain,
    render,
    verify,
)
from atlas.explain.__main__ import main as explain_main
from atlas.explain.__main__ import run_many, summarise_runs
from atlas.explain.__main__ import store_getter as G
from atlas.explain.facts import display_value
from atlas.explain.llm import (
    SYSTEM,
    ModelHTTPError,
    _retry_after,
    anthropic_completer,
    completer_from_env,
    facts_prompt,
    openai_compatible_completer,
)
from atlas.explain.narrate import Explanation, template_sentences
from atlas.explain.retrieval import excerpt
from atlas.explain.verify import parse_cites
from atlas.simulator import SimConfig, simulate

ROOT = pathlib.Path(__file__).resolve().parents[1]


def small_store(synthetic: bool = True) -> DatasetStore:
    cfg = SimConfig.from_dict({"seed": 3, "n_stores": 3, "n_skus": 30, "n_days": 112, "tier": 2})
    store = DatasetStore()
    store.add(
        Dataset(dataset_id="w", name="w", is_synthetic=synthetic, tier=2,
                obs=simulate(cfg).observations)
    )
    return store


def value(facts: list[Fact], keys: dict[str, str], key: str):
    return next(f.value for f in facts if f.id == keys[key])


# ---------------------------------------------------------------- facts
def test_facts_have_sequential_ids_and_correct_derived_values() -> None:
    store = small_store()
    facts, keys = collect_facts(G(store), "w", top=3)
    assert [f.id for f in facts] == [f"F{i}" for i in range(1, len(facts) + 1)]
    _, summary = handle_request(store, "GET", "/v1/datasets/w/summary", {})
    _, opps = handle_request(store, "GET", "/v1/datasets/w/opportunities", {"limit": ["3"]})
    lost = summary["lost_revenue"]["value"]
    assert value(facts, keys, "lost") == lost
    expected_share = lost / (summary["observed_revenue"] + lost)
    assert value(facts, keys, "loss_share") == pytest.approx(expected_share)
    top = sum(r["lost_revenue"]["value"] for r in opps["items"])
    assert value(facts, keys, "top_share") == pytest.approx(top / lost)
    assert value(facts, keys, "top_k") == len(opps["items"])
    assert value(facts, keys, "item0_name") == f"{opps['items'][0]['store_id']}/{opps['items'][0]['sku_id']}"


def test_only_estimates_are_flagged_as_estimates() -> None:
    facts, keys = collect_facts(G(small_store()), "w")
    flags = {f.id: f.estimate for f in facts}
    for name in ("lost", "lost_lo", "lost_hi", "units", "loss_share", "low_conf", "top_share",
                 "item0_lost", "item0_lo", "item0_hi"):
        assert flags[keys[name]], name
    for name in ("observed", "flagged", "n_stock", "n_series", "level", "item0_days", "top_k"):
        assert not flags[keys[name]], name


def test_tier_one_data_cannot_be_explained() -> None:
    cfg = SimConfig.from_dict({"seed": 3, "n_stores": 2, "n_skus": 10, "n_days": 60, "tier": 1})
    store = DatasetStore()
    store.add(Dataset(dataset_id="t1", name="t1", is_synthetic=True, tier=1,
                      obs=simulate(cfg).observations))
    with pytest.raises(ExplainError):
        collect_facts(G(store), "t1")


# ---------------------------------------------------------------- template writer
def test_template_explanation_is_verified_and_complete() -> None:
    store = small_store()
    expl = explain(G(store), "w")
    assert expl.source == "template" and expl.fallback_reason is None
    assert verify(expl.sentences, expl.facts) == []
    text = " ".join(s.text for s in expl.sentences)
    assert "simulated" in expl.sentences[0].text
    assert "estimated" in text and "not assessed" in text
    _, leak = handle_request(store, "GET", "/v1/datasets/w/leakage", {})
    for m in leak["mechanisms"]:
        if m["status"] == "not_assessed":
            assert m["name"] in text
    assert any(s.text.startswith("Suggested first step") for s in expl.sentences)
    missing = next(s for s in expl.sentences if "not assessed" in s.text)
    assert not any(ch.isdigit() for ch in missing.text)  # never a number for an unmeasured cause


def test_real_data_is_not_called_simulated() -> None:
    expl = explain(G(small_store(synthetic=False)), "w")
    assert not any("simulated" in s.text for s in expl.sentences)
    assert verify(expl.sentences, expl.facts) == []


def test_explanation_is_deterministic_and_renders_citations() -> None:
    a, b = explain(G(small_store()), "w"), explain(G(small_store()), "w")
    assert render(a) == render(b)
    assert "[F" in render(a) and "Facts:" in render(a)


def test_citations_are_shown_in_numeric_order() -> None:
    facts = [Fact(f"F{i}", "count", i, "n", "x") for i in (2, 5, 10)]
    shown = render(Explanation([Sentence("Counts.", ("F10", "F2", "F5"))], facts, "template"))
    assert shown.splitlines()[0] == "Counts. [F2, F5, F10]"


# ---------------------------------------------------------------- verifier
FACTS = [
    Fact("F1", "money", 1234.56, "lost revenue", "x", True),
    Fact("F2", "share", 0.063, "share", "x", True),
    Fact("F3", "label", "S004/K0031", "name", "x"),
    Fact("F4", "count", 67, "days", "x"),
    Fact("F5", "flag", True, "simulated", "x"),
]
SIM = Sentence("This is simulated data.", ("F5",))


def check(text: str, *cites: str, with_sim: bool = True) -> list[str]:
    sentences = [Sentence(text, tuple(cites))]
    return verify([SIM, *sentences] if with_sim else sentences, FACTS)


@pytest.mark.parametrize(
    "text, cites",
    [
        ("Estimated loss was 1,235.", ("F1",)),
        ("An estimated 6.3% of revenue.", ("F2",)),
        ("S004/K0031 had 67 flagged days.", ("F3", "F4")),
    ],
)
def test_verifier_accepts_faithful_sentences(text: str, cites: tuple) -> None:
    assert check(text, *cites) == []


@pytest.mark.parametrize(
    "text, cites",
    [
        ("Estimated loss was 1,234.6.", ("F1",)),  # false precision
        ("Estimated loss was 1,234.56.", ("F1",)),  # cents on an estimate
        ("An estimated 6.30% of revenue.", ("F2",)),  # more than one decimal on a percentage
        ("An estimated 6.2999999% of revenue.", ("F2",)),
        ("It had 67 flagged days.", ("F3", "F4")),  # cites the store-SKU name but never says it
        ("Estimated loss was 1,300.", ("F1",)),  # number not in facts
        ("Estimated loss was 1,236.", ("F1",)),  # rounding error
        ("Estimated loss was 1,234.5.", ("F1",)),  # one decimal, off by more than 0.05
        ("Estimated loss was 67.", ("F1",)),  # real number, but from an uncited fact
        ("An estimated 6.3 of revenue.", ("F2",)),  # share must carry a percent sign
        ("Estimated loss was 1,235%.", ("F1",)),  # money is not a percentage
        ("Estimated loss was 1,235.", ("F9",)),  # unknown fact id
        ("Estimated loss was 1,235.", ()),  # no citation
        ("Loss was 1,235.", ("F1",)),  # cites an estimate without saying so
        ("Estimated loss was 1,235 and was caused by weather.", ("F1",)),  # banned word
        ("Estimated loss will be 1,235 next month.", ("F1",)),  # banned word
        ("Loss was 1,235 over 67 days.", ("F1", "F4")),  # one cited fact is an estimate
        ("Things look fine.", ()),  # no citation, even without a number
        ("An estimated 0.063 of revenue.", ("F2",)),  # a share is written as a percentage
        ("Estimated loss was 123,456%.", ("F1",)),  # money is never a percentage
    ],
)
def test_verifier_rejects_unfaithful_sentences(text: str, cites: tuple) -> None:
    assert check(text, *cites) != []


def test_verifier_requires_ranges_and_required_facts() -> None:
    facts = [
        Fact("F1", "money", 1000.0, "lost", "x", True, requires=("F2", "F3"), required=True),
        Fact("F2", "money", 800.0, "low", "x", True),
        Fact("F3", "money", 1200.0, "high", "x", True),
        Fact("F4", "label", "Price effects", "cause not assessed", "x", required=True),
    ]
    good = [
        Sentence("Estimated loss was 1,000 (estimated 800 to 1,200).", ("F1", "F2", "F3")),
        Sentence("Price effects are not assessed.", ("F4",)),
    ]
    assert verify(good, facts) == []
    no_range = [Sentence("Estimated loss was 1,000.", ("F1",)), good[1]]
    assert any("without its range" in p for p in verify(no_range, facts))
    assert any("required but no sentence cites" in p for p in verify([good[0]], facts))
    unnamed = [good[0], Sentence("Some causes are not assessed.", ("F4",))]
    assert any("does not name it" in p for p in verify(unnamed, facts))
    shout = [good[0], Sentence("PRICE EFFECTS are not assessed.", ("F4",))]
    assert verify(shout, facts) == []  # naming is case-insensitive


def test_verifier_requires_simulated_disclosure_and_content() -> None:
    assert check("Estimated loss was 1,235.", "F1", with_sim=False) != []
    assert verify([], FACTS) == ["no sentences"]
    wrong = [Sentence("This is simulated data.", ("F1",)), Sentence("Estimated 1,235.", ("F1",))]
    assert any("simulated" in p for p in verify(wrong, FACTS))  # must cite the flag fact


def test_parse_cites_splits_text_and_ids() -> None:
    s = parse_cites("A loss of 5 [F1, F2] was seen [F2] [F3].")
    assert s.cites == ("F1", "F2", "F3")
    assert "[" not in s.text and s.text.startswith("A loss of 5")


# ---------------------------------------------------------------- model path (fake completers)
def pct(value: object) -> float:
    """The prompt shows shares as text like '6.3%'; the stand-in model reads them back."""
    return float(str(value).rstrip("%"))


def fake_model(system: str, user: str, *, bad_number: bool = False, skip: str = "") -> str:
    """Stands in for a language model: free wording written from the facts found in the prompt."""
    rows = json.loads(user.split("Facts:\n", 1)[1].split("\n\nWrite", 1)[0])
    by_note = {}
    for r in rows:
        by_note.setdefault(r["meaning"], []).append(r)
    one = {k: v[0] for k, v in by_note.items()}
    lost, lo, hi = (one[k] for k in ("estimated revenue lost to stockouts",
                                      "lower end of the range for lost revenue",
                                      "upper end of the range for lost revenue"))
    shown = f"9{lost['value']:,.0f}" if bad_number else f"{lost['value']:,.0f}"
    level = one["probability level of the range"]
    range_ids = f"{lost['id']}, {lo['id']}, {hi['id']}, {level['id']}"
    range_text = (f"in a likely {pct(level['value']):.0f}% range of "
                  f"{lo['value']:,.0f} to {hi['value']:,.0f}")
    if skip == "lo":  # states the figure and only the upper end of its range
        range_ids = f"{lost['id']}, {hi['id']}, {level['id']}"
        range_text = f"and at most {hi['value']:,.0f} ({pct(level['value']):.0f}% level)"
    missing = by_note["cause that is not assessed"]
    lines = [
        f"Heads up: this is simulated data, so none of it is real revenue. [{one['dataset is simulated']['id']}]",
        f"Stockouts cost an estimated {shown}, {range_text}. [{range_ids}]",
    ]
    if skip == "headline":
        lines.pop()
    if skip != "missing":
        names = ", ".join(r["value"] for r in missing)
        lines.append(f"We have not assessed {names}, and none of them is counted as zero. "
                     f"[{', '.join(r['id'] for r in missing)}]")
    return "\n".join(lines)


def test_model_output_is_used_when_it_passes_verification() -> None:
    store = small_store()
    expl = explain(G(store), "w", complete=fake_model)
    assert expl.source == "llm" and expl.fallback_reason is None and expl.attempts == 1
    template = explain(G(store), "w")
    assert [s.text for s in expl.sentences] != [s.text for s in template.sentences]  # real wording
    assert verify(expl.sentences, expl.facts) == []
    assert "Heads up" in render(expl) and "model attempts: 1" in render(expl)


def test_fabricated_number_falls_back_to_template() -> None:
    calls = []

    def liar(system: str, user: str) -> str:
        calls.append(user)
        return fake_model(system, user, bad_number=True)

    expl = explain(G(small_store()), "w", complete=liar)
    assert expl.source == "template" and len(calls) == 2  # one retry, then the template
    assert "rejected after 2 attempt" in (expl.fallback_reason or "")
    assert verify(expl.sentences, expl.facts) == []


def test_model_gets_one_retry_with_the_problems_and_its_previous_answer() -> None:
    prompts: list[str] = []

    def learns(system: str, user: str) -> str:
        prompts.append(user)
        return fake_model(system, user, bad_number=len(prompts) == 1)

    expl = explain(G(small_store()), "w", complete=learns)
    assert expl.source == "llm" and expl.attempts == 2 and expl.fallback_reason is None
    assert "previous answer was rejected" in prompts[1]
    assert "is not in the cited facts" in prompts[1]
    assert "Heads up" in prompts[1]  # shows the model what it wrote
    assert "rejected" not in prompts[0]


@pytest.mark.parametrize(
    "skip, reason",
    [("headline", "required but no sentence cites"), ("lo", "without its range")],
)
def test_model_cannot_drop_the_headline_or_half_a_range(skip: str, reason: str) -> None:
    expl = explain(G(small_store()), "w", complete=lambda s, u: fake_model(s, u, skip=skip))
    assert expl.source == "template" and reason in (expl.fallback_reason or "")


REAL_MODEL_ANSWER = """The dataset is simulated. [F1]
Estimated revenue lost to stockouts is 116,026.98, with a range from 96,459.49 to 135,594.48. [F5, F6, F7]
This loss represents an estimated 6.284388226018134% of revenue that would have been earned without stockouts. [F13]
The top-ranked three store-SKUs account for an estimated 19.040924791802735% of the loss, with individual estimates of 7,903.18 (range 6,026.11-9,780.25), 7,122.87 (range 5,387.85-8,857.89) and 7,066.56 (range 5,212.49-8,920.63). [F16, F18, F19, F20, F25, F26, F27, F32, F33, F34]
Four causes are not assessed, Promotion and price effects, Assortment changes, Receiving and supply failures, and General demand shift, and they are not counted as zero. [F38, F39, F40, F41, F42]"""


def test_a_real_gpt_oss_answer_is_now_rejected_for_sloppiness() -> None:
    # Observed with openai/gpt-oss-120b on Groq: every number was right, but the first version of the
    # verifier let through raw digits, cents, unnamed items and a range without its level.
    ds = demo_dataset(ROOT / "configs" / "baseline.yaml", None)
    store = DatasetStore()
    store.add(ds)
    facts, _ = collect_facts(G(store), ds.dataset_id)
    sentences = [parse_cites(line) for line in REAL_MODEL_ANSWER.splitlines()]
    problems = " | ".join(verify(sentences, facts))
    assert "6.284388226018134% is too precise" in problems
    assert "19.040924791802735% is too precise" in problems
    assert "116,026.98 is too precise" in problems
    assert "without its range" in problems  # the headline states no level; items give no name
    assert "F8" in problems and "F17" in problems


SECOND_REAL_ANSWER = """The data set is simulated. [F1]
Estimated revenue lost to stockouts is between 96,459 and 135,594, a 90% range. [F5, F6, F7, F8]
This loss is estimated to represent about 6.3% of revenue that would have been earned without stockouts. [F13]
Store-SKU S004/K0031 lost an estimated 7,903, with a range of 6,026 to 9,780, and accounted for 19.0% of the total estimated loss. [F16, F17, F18, F19, F20]
Store-SKU S003/K0047 lost an estimated 7,123, ranging from 5,388 to 8,858, with 139 flagged out-of-stock days. [F24, F25, F26, F27, F28]
Four causes were not assessed - Promotion and price effects, Assortment changes, Receiving and supply failures, General demand shift - and they are not counted as zero. [F38, F39, F40, F41, F42]"""


def test_the_second_real_gpt_oss_answer_is_rejected_for_misattribution() -> None:
    # Observed: the model hung the TOP-3 combined share (19.0%) on one store-SKU, and cited the
    # headline estimate (F5) without ever stating it. Both were accepted by the earlier verifier.
    ds = demo_dataset(ROOT / "configs" / "baseline.yaml", None)
    store = DatasetStore()
    store.add(ds)
    facts, _ = collect_facts(G(store), ds.dataset_id)
    sentences = [parse_cites(line) for line in SECOND_REAL_ANSWER.splitlines()]
    problems = verify(sentences, facts)
    joined = " | ".join(problems)
    assert "cites F5" in joined and "its figure is not in the sentence" in joined
    assert "F16" in joined and "cannot be cited with" in joined and "F17" in joined
    assert not any(p.startswith("sentence 3") for p in problems)  # the correct 6.3% sentence is fine


def test_scope_facts_are_guarded_in_the_collected_facts() -> None:
    facts, keys = collect_facts(G(small_store()), "w")
    by_id = {f.id: f for f in facts}
    item_ids = tuple(f.id for f in facts if f.source.endswith("/opportunities"))
    assert item_ids
    for key in ("top_share", "loss_share"):
        assert by_id[keys[key]].not_with == item_ids
    assert "COMBINED" in by_id[keys["top_share"]].note and by_id[keys["top_share"]].says
    assert by_id[keys["low_conf"]].says and by_id[keys["flagged"]].says and by_id[keys["units"]].says
    assert not by_id[keys["lost"]].not_with  # the headline is not scope-limited


GUARDED = [
    Fact("F1", "share", 0.19, "combined share of the top items", "x", True, says=r"\btop\b", not_with=("F2",)),
    Fact("F2", "label", "S004/K0031", "name", "x"),
    Fact("F3", "money", 7903.0, "item loss", "x", True),
    Fact("F4", "count", 67, "days", "x"),
]


@pytest.mark.parametrize(
    "text, cites, expected",
    [
        ("The top items hold an estimated 19.0%.", ("F1",), []),
        ("THE TOP items hold an estimated 19.0%.", ("F1",), []),  # case-insensitive
        ("Together they hold an estimated 19.0%.", ("F1",), ["must be described as such"]),
        ("S004/K0031 holds an estimated 19.0% of the top items.", ("F1", "F2"), ["different scope"]),
        ("S004/K0031 lost an estimated 7,903.", ("F2", "F3"), []),
        ("S004/K0031 lost an estimated amount.", ("F2", "F3"), ["its figure is not in the sentence"]),
        ("It lost an estimated 7,903, over 67 days.", ("F3", "F4"), []),
        ("It lost an estimated 7,903.", ("F3", "F4"), ["its figure is not in the sentence"]),
    ],
)
def test_guarded_facts(text: str, cites: tuple, expected: list) -> None:
    problems = verify([Sentence(text, cites)], GUARDED)
    for fragment in expected:
        assert any(fragment in p for p in problems), (text, problems)
    if not expected:
        assert problems == [], (text, problems)


@pytest.mark.parametrize(
    "kind, raw, shown",
    [
        ("money", 96459.49, 96459),  # the value a real model rounded wrongly to 96,460
        ("money", 116026.98, 116027),
        ("units", 6648.97, 6649),
        ("count", 7582, 7582),
        ("share", 0.06284388226018134, "6.3%"),
        ("share", 0.9, "90%"),
        ("share", 0.19040924791802735, "19%"),
        ("share", 0.0641, "6.4%"),
        ("label", "S004/K0031", "S004/K0031"),
        ("flag", True, True),
    ],
)
def test_prompt_values_are_pre_rounded(kind: str, raw: object, shown: object) -> None:
    assert display_value(Fact("F1", kind, raw, "n", "x")) == shown


def test_what_the_prompt_shows_always_passes_the_verifier_when_copied() -> None:
    facts, _ = collect_facts(G(small_store()), "w")
    for f in facts:
        shown = display_value(f)
        if f.kind in ("money", "units", "count"):
            assert abs(shown - f.value) <= 0.5, f.id
        elif f.kind == "share":
            assert abs(float(shown.rstrip("%")) - 100 * f.value) <= 0.05 + 1e-9, f.id  # as the verifier


def test_the_strict_rounding_check_still_rejects_a_wrong_round() -> None:
    low = Fact("F1", "money", 96459.49, "lower end", "x", True)
    sim = Fact("F2", "flag", True, "simulated", "x")
    ok = [Sentence("Simulated data.", ("F2",)), Sentence("Estimated lower end 96,459.", ("F1",))]
    wrong = [Sentence("Simulated data.", ("F2",)), Sentence("Estimated lower end 96,460.", ("F1",))]
    assert verify(ok, [low, sim]) == []
    assert any("96,460 is not in the cited facts" in p for p in verify(wrong, [low, sim]))


@pytest.mark.parametrize(
    "text, ok",
    [
        ("There are 4 causes.", True),
        ("There are four causes.", True),
        ("There are FOUR causes.", True),
        ("There are five causes.", False),
        ("There are causes.", False),
        ("There are fourteen causes.", False),
    ],
)
def test_counts_may_be_written_in_words(text: str, ok: bool) -> None:
    causes = Fact("F1", "count", 4, "causes not assessed", "x")
    problems = verify([Sentence(text, ("F1",))], [causes])
    assert (problems == []) == ok, problems


def test_a_fractional_count_is_never_matched_by_a_word() -> None:
    odd = Fact("F1", "count", 4.5, "a count that is not whole", "x")
    problems = verify([Sentence("There are four.", ("F1",))], [odd])
    assert any("its figure is not in the sentence" in p for p in problems)


def test_only_counts_may_be_written_in_words() -> None:
    money = Fact("F1", "money", 4.0, "a money figure", "x", True)
    problems = verify([Sentence("An estimated four.", ("F1",))], [money])
    assert any("its figure is not in the sentence" in p for p in problems)


HEADLINE_RANGE_ONLY = """The dataset is simulated. [F1]
Estimated revenue lost to stockouts is between 96,459 and 135,594, a 90% range. [F6, F7, F8]
The four causes not assessed - Promotion and price effects, Assortment changes, Receiving and supply failures, General demand shift - are not counted as zero. [F38, F39, F40, F41, F42]"""

HEADLINE_CITED_NOT_WRITTEN = HEADLINE_RANGE_ONLY.replace("[F6, F7, F8]", "[F5, F6, F7, F8]")

REAL_PASSING_ANSWER = """The dataset is simulated. [F1]
Estimated revenue lost to stockouts is 116,027 overall, with a 90% range of 96,459 to 135,594. [F5, F6, F7, F8]
This loss represents an estimated 6.3% share of the network\u2019s revenue without stockouts. [F13]
The four causes not assessed \u2013 Promotion and price effects, Assortment changes, Receiving and supply failures, General demand shift \u2013 are not counted as zero. [F38, F39, F40, F41, F42]
The three highest-ranked store-SKUs together hold an estimated 19% of the total loss. [F15, F16]
S004/K0031 had an estimated lost revenue of 7,903 (range 6,026\u20139,780) and 67 flagged stockout days, confidence high with no concerns; S003/K0047 lost 7,123 (range 5,388\u20138,858) with 139 flagged days, confidence high with no concerns; S002/K0003 lost 7,067 (range 5,212\u20138,921) with 86 flagged days, confidence high with no concerns. [F17, F18, F19, F20, F21, F22, F23, F24, F25, F26, F27, F28, F29, F30, F31, F32, F33, F34, F35, F36, F37]"""


def baseline_facts() -> list[Fact]:
    ds = demo_dataset(ROOT / "configs" / "baseline.yaml", None)
    store = DatasetStore()
    store.add(ds)
    return collect_facts(G(store), ds.dataset_id)[0]


def test_a_known_good_real_answer_still_passes() -> None:
    # Observed passing with openai/gpt-oss-120b (attempt 2). Future rule changes that start rejecting
    # it must be deliberate: update this test and say why in the decision log.
    sentences = [parse_cites(line) for line in REAL_PASSING_ANSWER.splitlines()]
    assert verify(sentences, baseline_facts()) == []


def test_the_two_real_headline_failures_get_concrete_hints() -> None:
    # Observed in 2 of 3 runs: the model gave the range but never wrote the headline estimate.
    facts = baseline_facts()
    omitted = " | ".join(verify([parse_cites(x) for x in HEADLINE_RANGE_ONLY.splitlines()], facts))
    assert "F5" in omitted and "is required but no sentence cites it" in omitted
    assert "add a sentence that states 116027 and cites [F5]" in omitted
    cited = " | ".join(verify([parse_cites(x) for x in HEADLINE_CITED_NOT_WRITTEN.splitlines()], facts))
    assert "cites F5" in cited and "write 116027 in it" in cited


def test_the_retry_prompt_tells_the_model_exactly_what_to_write() -> None:
    prompts: list[str] = []

    def forgetful(system: str, user: str) -> str:
        prompts.append(user)
        if len(prompts) == 1:  # drops the headline estimate, as real runs did
            return fake_model(system, user, skip="headline")
        return fake_model(system, user)

    expl = explain(G(small_store()), "w", complete=forgetful)
    assert expl.source == "llm" and expl.attempts == 2
    lost = round(next(f.value for f in expl.facts if f.note == "estimated revenue lost to stockouts"))
    assert f"add a sentence that states {lost}" in prompts[1]


def test_non_breaking_hyphens_from_a_model_are_normalised() -> None:
    def model(system: str, user: str) -> str:
        return fake_model(system, user).replace("Stockouts", "Store\u2011SKU stockouts")

    expl = explain(G(small_store()), "w", complete=model)
    assert expl.source == "llm"
    text = " ".join(s.text for s in expl.sentences)
    assert "\u2011" not in text and "Store-SKU stockouts" in text


def test_the_prompt_states_the_rules_the_verifier_enforces() -> None:
    for phrase in ("copy them, do not round again", "whole numbers", "name the store-SKU",
                   "level", "not assessed", "estimated", "Cite only facts", "digits or in words",
                   "ITSELF (not only its range)",
                   "never the share of one store-SKU"):
        assert phrase in SYSTEM, phrase


def test_model_cannot_omit_the_causes_that_are_not_assessed() -> None:
    expl = explain(G(small_store()), "w", complete=lambda s, u: fake_model(s, u, skip="missing"))
    assert expl.source == "template"
    assert "required" in (expl.fallback_reason or "")


def test_model_failure_falls_back_to_template() -> None:
    def broken(_s: str, _u: str) -> str:
        raise OSError("network down")

    expl = explain(G(small_store()), "w", complete=broken)
    assert expl.source == "template" and "failed" in (expl.fallback_reason or "")


def test_model_sees_only_the_facts() -> None:
    store = small_store()
    seen: list[str] = []

    def spy(system: str, user: str) -> str:
        seen.extend([system, user])
        return ""

    expl = explain(G(store), "w", complete=spy)
    assert expl.source == "template"
    user = seen[1]
    payload = json.loads(user.split("Facts:\n", 1)[1].split("\n\nWrite", 1)[0])
    assert [row["id"] for row in payload] == [f.id for f in expl.facts]
    for forbidden in ("units_sold", "on_hand_end_of_day", "true_", "net_revenue"):
        assert forbidden not in user


def test_anthropic_completer_needs_a_key() -> None:
    saved = os.environ.pop("ANTHROPIC_API_KEY", None)
    try:
        with pytest.raises(ValueError):
            anthropic_completer("some-model")
    finally:
        if saved is not None:
            os.environ["ANTHROPIC_API_KEY"] = saved


# ---------------------------------------------------------------- providers (HTTP is faked)
URLOPEN = "atlas.explain.llm.urllib.request.urlopen"


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self._raw


def chat_reply(text: object) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def capture(reply: dict, seen: list) -> Callable[..., FakeResponse]:
    def fake(req: urllib.request.Request, timeout: float | None = None) -> FakeResponse:
        seen.append(req)
        return FakeResponse(reply)

    return fake


def test_openai_compatible_request_shape() -> None:
    seen: list = []
    with mock.patch(URLOPEN, capture(chat_reply("hello"), seen)):
        complete = openai_compatible_completer("openai/gpt-oss-120b", "https://api.groq.com/openai/v1/", "k-123")
        assert complete("SYS", "USER") == "hello"
    req = seen[0]
    assert req.full_url == "https://api.groq.com/openai/v1/chat/completions"
    assert req.get_header("Authorization") == "Bearer k-123"
    body = json.loads(req.data)
    assert body["model"] == "openai/gpt-oss-120b"
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert body["messages"][0]["content"] == "SYS" and body["messages"][1]["content"] == "USER"
    assert body["max_tokens"] == 2500
    assert "reasoning_effort" not in body  # only sent when asked for


@pytest.mark.parametrize(
    "header, body, expected",
    [
        ("3", "", 3.0),
        ("1.5", "try again in 9s", 1.5),  # the header wins
        (None, "Please try again in 7.14s. Need more tokens?", 7.14),
        (None, "Please try again in 1m54.5s.", 114.5),
        (None, "Please try again in 400ms.", 0.4),
        (None, "Please try again in 2m0s", 120.0),
        (None, "Please try again in 1h2m3s", 3723.0),
        ("soon", "no hint here", None),
        (None, "", None),
    ],
)
def test_retry_after_is_read_from_the_header_or_the_message(header: str | None, body: str, expected: float | None) -> None:
    got = _retry_after(header, body)
    assert got == expected if expected is None else got == pytest.approx(expected)


def rate_limit_then(reply: dict, wait: str = "2", times: int = 1):
    """A fake host that answers 429 `times` times, then succeeds."""
    state = {"calls": 0}

    def host(req: urllib.request.Request, timeout: float | None = None) -> FakeResponse:
        state["calls"] += 1
        if state["calls"] <= times:
            raise urllib.error.HTTPError(
                req.full_url, 429, "Too Many Requests", {"Retry-After": wait}, io.BytesIO(b'{"error":"slow down"}')
            )
        return FakeResponse(reply)

    return host, state


def test_a_short_rate_limit_is_waited_out_once() -> None:
    host, state = rate_limit_then(chat_reply("done"))
    slept: list[float] = []
    with mock.patch(URLOPEN, host):
        complete = openai_compatible_completer("m", "https://h/v1", "k", sleep=slept.append)
        assert complete("s", "u") == "done"
    assert state["calls"] == 2 and slept == [2.5]


def test_the_anthropic_client_waits_out_a_short_rate_limit_too() -> None:
    host, state = rate_limit_then({"content": [{"type": "text", "text": "hi"}]})
    slept: list[float] = []
    with mock.patch(URLOPEN, host):
        assert anthropic_completer("m", "ak", sleep=slept.append)("s", "u") == "hi"
    assert state["calls"] == 2 and slept == [2.5]


@pytest.mark.parametrize("wait, times", [("120", 1), ("2", 2)])
def test_long_or_repeated_rate_limits_fail_instead_of_waiting(wait: str, times: int) -> None:
    host, state = rate_limit_then(chat_reply("never"), wait=wait, times=times)
    slept: list[float] = []
    with mock.patch(URLOPEN, host):
        complete = openai_compatible_completer("m", "https://h/v1", "k", sleep=slept.append)
        with pytest.raises(ModelHTTPError) as info:
            complete("s", "u")
    assert info.value.status == 429 and info.value.retry_after == float(wait)
    assert "HTTP 429" in str(info.value) and f"retry in {float(wait):.0f}s" in str(info.value)
    assert state["calls"] == (1 if wait == "120" else 2)  # at most one retry
    assert slept == ([] if wait == "120" else [2.5])


def test_other_http_errors_are_not_retried() -> None:
    calls = {"n": 0}

    def host(req: urllib.request.Request, timeout: float | None = None) -> FakeResponse:
        calls["n"] += 1
        # even with a Retry-After hint: only a rate limit (429) is waited out
        raise urllib.error.HTTPError(req.full_url, 503, "boom", {"Retry-After": "2"}, io.BytesIO(b"oops"))

    slept: list[float] = []
    with mock.patch(URLOPEN, host), pytest.raises(ModelHTTPError):
        openai_compatible_completer("m", "https://h/v1", "k", sleep=slept.append)("s", "u")
    assert calls["n"] == 1 and slept == []


def test_error_details_are_kept_short_and_organisation_ids_removed() -> None:
    body = ('{"error":{"message":"Rate limit reached for model x in organization org_01abcDEF23 '
            'service tier on_demand on tokens per minute (TPM): Limit 8000, Used 7900"}}' + " pad" * 200)

    def host(req: urllib.request.Request, timeout: float | None = None) -> FakeResponse:
        raise urllib.error.HTTPError(req.full_url, 400, "bad", {}, io.BytesIO(body.encode()))

    with mock.patch(URLOPEN, host), pytest.raises(ModelHTTPError) as info:
        openai_compatible_completer("m", "https://h/v1", "k")("s", "u")
    text = str(info.value)
    assert "org_01abcDEF23" not in text and "org_..." in text
    assert "tokens per minute (TPM)" in text  # the part that says which limit was hit
    assert len(info.value.detail) <= 300


def test_the_fallback_reason_carries_enough_detail_to_diagnose() -> None:
    detail = "Rate limit reached for model `m` on tokens per minute (TPM): Limit 8000, Used 7900, Requested 3000"

    def host(req: urllib.request.Request, timeout: float | None = None) -> FakeResponse:
        raise urllib.error.HTTPError(req.full_url, 429, "x", {}, io.BytesIO(detail.encode()))

    env = {"ATLAS_LLM_BASE_URL": "https://h/v1", "ATLAS_LLM_API_KEY": "k"}
    with mock.patch(URLOPEN, host):
        expl = explain(G(small_store()), "w", complete=completer_from_env("m", env))
    assert "Limit 8000, Used 7900, Requested 3000" in (expl.fallback_reason or "")


def test_the_prompt_is_compact() -> None:
    facts, keys = collect_facts(G(small_store()), "w")
    prompt = facts_prompt(facts)
    payload = prompt.split("Facts:\n", 1)[1].split("\n\nWrite", 1)[0]
    rows = json.loads(payload)
    assert payload == json.dumps(rows, separators=(",", ":"))  # no indentation or padding
    share = next(r for r in rows if r["id"] == keys["loss_share"])
    expected = f"{100 * value(facts, keys, 'loss_share'):.1f}".rstrip("0").rstrip(".") + "%"
    assert share["value"] == expected and isinstance(share["value"], str)  # ready to copy
    lost = next(r for r in rows if r["id"] == keys["lost"])["value"]
    assert lost == round(value(facts, keys, "lost")) and isinstance(lost, int)


def test_requests_never_use_pythons_default_user_agent() -> None:
    # Cloudflare answers "403 error code: 1010" to Python-urllib; this happened with a real host.
    seen: list = []
    with mock.patch(URLOPEN, capture(chat_reply("x"), seen)):
        openai_compatible_completer("m", "https://h/v1", "k")("s", "u")
    agent = seen[0].get_header("User-agent")
    assert agent.startswith("atlas-revenue-leak-intel/") and "urllib" not in agent.lower()
    anthropic_seen: list = []
    with mock.patch(URLOPEN, capture({"content": []}, anthropic_seen)):
        anthropic_completer("m", "ak")("s", "u")
    assert anthropic_seen[0].get_header("User-agent") == agent


def test_user_agent_can_be_overridden_from_the_environment() -> None:
    seen: list = []
    with mock.patch(URLOPEN, capture(chat_reply("x"), seen)):
        env = {"ATLAS_LLM_BASE_URL": "https://h/v1", "ATLAS_LLM_API_KEY": "k",
               "ATLAS_LLM_USER_AGENT": "my-lab-client/2"}
        completer_from_env("m", env)("s", "u")
    assert seen[0].get_header("User-agent") == "my-lab-client/2"
    seen.clear()
    with mock.patch(URLOPEN, capture({"content": []}, seen)):
        completer_from_env("m", {"ANTHROPIC_API_KEY": "ak", "ATLAS_LLM_USER_AGENT": "x/1"})("s", "u")
    assert seen[0].get_header("User-agent") == "x/1"


def test_reasoning_effort_is_sent_only_when_set() -> None:
    seen: list = []
    with mock.patch(URLOPEN, capture(chat_reply("x"), seen)):
        openai_compatible_completer("m", "https://h/v1", "k", reasoning_effort="low")("s", "u")
    assert json.loads(seen[0].data)["reasoning_effort"] == "low"


@pytest.mark.parametrize("reply", [chat_reply(None), chat_reply("   "), {"choices": []}, {"oops": 1}])
def test_unusable_model_replies_raise_value_error(reply: dict) -> None:
    with mock.patch(URLOPEN, capture(reply, [])):
        complete = openai_compatible_completer("m", "https://h/v1", "k")
        with pytest.raises(ValueError):
            complete("s", "u")


def test_http_errors_become_readable_and_never_leak_the_key() -> None:
    def refuse(req: urllib.request.Request, timeout: float | None = None) -> FakeResponse:
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"error":"bad key"}'))

    with mock.patch(URLOPEN, refuse):
        complete = openai_compatible_completer("m", "https://h/v1", "secret-key-999")
        with pytest.raises(OSError, match="HTTP 401") as info:
            complete("s", "u")
    assert "bad key" in str(info.value) and "secret-key-999" not in str(info.value)


@pytest.mark.parametrize(
    "url, ok",
    [
        ("https://api.groq.com/openai/v1", True),
        ("http://localhost:11434/v1", True),
        ("http://127.0.0.1:8000/v1", True),
        ("http://example.com/v1", False),  # a key must not travel in the clear
        ("ftp://example.com/v1", False),
        ("example.com/v1", False),
    ],
)
def test_base_url_must_be_https_or_local(url: str, ok: bool) -> None:
    if ok:
        openai_compatible_completer("m", url, "k")
    else:
        with pytest.raises(ValueError):
            openai_compatible_completer("m", url, "k")


def test_provider_is_chosen_from_the_environment() -> None:
    seen: list = []
    with mock.patch(URLOPEN, capture(chat_reply("ok"), seen)):
        env = {"ATLAS_LLM_BASE_URL": "https://openrouter.ai/api/v1", "ATLAS_LLM_API_KEY": "gk",
               "ATLAS_LLM_REASONING_EFFORT": "low"}
        assert completer_from_env("openai/gpt-oss-120b", env)("s", "u") == "ok"
        assert seen[0].full_url == "https://openrouter.ai/api/v1/chat/completions"
        assert json.loads(seen[0].data)["reasoning_effort"] == "low"
    anthropic_seen: list = []
    with mock.patch(URLOPEN, capture({"content": [{"type": "text", "text": "hi"}]}, anthropic_seen)):
        assert completer_from_env("some-model", {"ANTHROPIC_API_KEY": "ak"})("s", "u") == "hi"
    assert anthropic_seen[0].full_url == "https://api.anthropic.com/v1/messages"
    assert anthropic_seen[0].get_header("X-api-key") == "ak"


def test_missing_keys_are_reported_by_name() -> None:
    with pytest.raises(ValueError, match="ATLAS_LLM_API_KEY"):
        completer_from_env("m", {"ATLAS_LLM_BASE_URL": "https://h/v1"})
    with pytest.raises(ValueError, match="ATLAS_LLM_BASE_URL"):  # the message names both options
        completer_from_env("m", {})


def test_end_to_end_with_an_openai_compatible_host() -> None:
    store = small_store()
    env = {"ATLAS_LLM_BASE_URL": "https://api.groq.com/openai/v1", "ATLAS_LLM_API_KEY": "gk"}

    def host(req: urllib.request.Request, timeout: float | None = None) -> FakeResponse:
        user = json.loads(req.data)["messages"][1]["content"]
        return FakeResponse(chat_reply(fake_model("", user)))

    with mock.patch(URLOPEN, host):
        expl = explain(G(store), "w", complete=completer_from_env("openai/gpt-oss-120b", env))
    assert expl.source == "llm" and verify(expl.sentences, expl.facts) == []

    def rate_limited(req: urllib.request.Request, timeout: float | None = None) -> FakeResponse:
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"slow down"))

    with mock.patch(URLOPEN, rate_limited):
        expl = explain(G(store), "w", complete=completer_from_env("m", env))
    assert expl.source == "template" and "HTTP 429" in (expl.fallback_reason or "")
    assert "gk" not in (expl.fallback_reason or "")


# ---------------------------------------------------------------- retrieval
def toy_docs(tmp_path: pathlib.Path) -> pathlib.Path:
    (tmp_path / "docs").mkdir()
    (tmp_path / "README.md").write_text("# Title\nA retail project about leakage.\n")
    (tmp_path / "docs" / "ONE.md").write_text(
        "# One\n## Stockout detection\nFlag a day when end of day stock is zero.\n"
        "## Other\nSomething about widgets mentioned once among many unrelated words here today.\n"
    )
    (tmp_path / "docs" / "TWO.md").write_text(
        "# Two\n## Promotions\nPromotion effects are not assessed yet.\n"
        "| D99 | Widgets decision | because reasons | ok |\n"
    )
    return tmp_path


def test_search_ranks_the_matching_section_first(tmp_path: pathlib.Path) -> None:
    index = DocIndex.build(toy_docs(tmp_path))
    top = index.search("stockout detection")[0]
    assert (top.source, top.heading) == ("docs/ONE.md", "Stockout detection")
    assert index.search("promotion effects not assessed")[0].heading == "Promotions"


def test_plural_and_singular_forms_match(tmp_path: pathlib.Path) -> None:
    index = DocIndex.build(toy_docs(tmp_path))
    assert index.search("widget")[0].heading in {"D99", "Other"}
    assert index.search("promotions")[0].heading == "Promotions"


def test_heading_matches_and_short_passages_rank_higher(tmp_path: pathlib.Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "A.md").write_text(
        "# A\n## Notes\nPricing is mentioned once here.\n## Pricing\nplain text here ok.\n"
    )
    index = DocIndex.build(tmp_path)
    assert index.search("pricing")[0].heading == "Pricing"  # heading counts for more than a mention
    (tmp_path / "docs" / "B.md").write_text(
        "# B\n## Long\nrefund " + "filler " * 80 + "\n## Short\nrefund policy.\n"
    )
    index = DocIndex.build(tmp_path)
    assert index.search("refund")[0].heading == "Short"  # same match, shorter passage wins


def test_decision_rows_are_their_own_passages(tmp_path: pathlib.Path) -> None:
    index = DocIndex.build(toy_docs(tmp_path))
    assert index.search("widgets decision")[0].heading == "D99"


def test_search_edge_cases(tmp_path: pathlib.Path) -> None:
    index = DocIndex.build(toy_docs(tmp_path))
    assert index.search("zzzunknown") == []
    assert index.search("the of and") == []  # only stop words
    assert len(index.search("stockout widgets promotion", k=2)) == 2
    assert index.search("stockout") == index.search("stockout")
    assert DocIndex([]).search("anything") == []


def test_excerpt_cuts_at_a_sentence_never_mid_word() -> None:
    assert excerpt("Short text.", 50) == "Short text."
    text = "First sentence here. Second sentence goes on and on. " + "word " * 40
    out = excerpt(text, 70)
    assert out == "First sentence here. Second sentence goes on and on. ..."
    assert len(out) <= 70 + 4
    spaced = excerpt("alpha beta gamma delta epsilon", 14)
    assert spaced == "alpha beta ..."  # no sentence end: back up to the last space
    assert excerpt("x" * 100, 20) == "x" * 20 + " ..."  # nothing to cut at


def test_real_docs_put_a_relevant_passage_in_the_top_three() -> None:
    # A small regression guard, NOT a retrieval benchmark: questions the docs are known to answer.
    index = DocIndex.build(ROOT)
    expected = {
        "what does not assessed mean": ("docs/LEAKAGE_MODEL.md", "docs/API_QUICKSTART.md", "docs/STATUS.md"),
        "is uncertainty-aware ranking better than naive ranking": (
            "docs/FINDINGS.md", "docs/DECISIONS.md", "docs/STATUS.md",
        ),
        "why is the interval provisional": ("docs/DECISIONS.md",),
        "how are stockouts detected": ("docs/ARCHITECTURE.md",),
    }
    for question, sources in expected.items():
        top = {h.source for h in index.search(question, k=3)}
        assert top & set(sources), question


def test_real_docs_answer_known_questions() -> None:
    index = DocIndex.build(ROOT)
    hits = index.search("is uncertainty-aware prioritisation better than naive ranking", k=3)
    assert any(h.heading == "D28" or "prioritisation" in h.heading.lower() or h.heading == "RQ3"
               for h in hits)
    hits = index.search("what does not assessed mean", k=3)
    assert hits and all(h.score > 0 for h in hits)


# ---------------------------------------------------------------- package rules and CLI
def test_explain_package_never_reads_ground_truth() -> None:
    for path in (ROOT / "src" / "atlas" / "explain").glob("*.py"):
        assert "truth" not in path.read_text().replace("ground truth", ""), path.name


def test_cli_explains_and_searches() -> None:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert explain_main(["--config", str(ROOT / "configs" / "baseline.yaml")]) == 0
    assert "source: template" in out.getvalue() and "simulated" in out.getvalue()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert explain_main(["--ask", "what does not assessed mean", "--docs-root", str(ROOT)]) == 0
    assert "not assessed" in out.getvalue().lower()


def test_cli_shortens_long_passages_at_a_sentence(tmp_path: pathlib.Path) -> None:
    (tmp_path / "docs").mkdir()
    long_text = ("Refund rules are explained here. " * 40).strip()
    (tmp_path / "docs" / "R.md").write_text(f"# R\n## Refunds\n{long_text}\n")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        explain_main(["--ask", "refund rules", "--docs-root", str(tmp_path)])
    shown = out.getvalue()
    assert shown.rstrip().endswith("...")
    assert "Refund rules are explained here. ..." in shown
    assert len(shown) < 900


# ---------------------------------------------------------------- M23: attempt log and repeated runs
def test_a_repaired_retry_still_shows_what_the_first_attempt_got_wrong() -> None:
    calls: list[int] = []

    def learns(system: str, user: str) -> str:
        calls.append(1)
        return fake_model(system, user, bad_number=len(calls) == 1)

    expl = explain(G(small_store()), "w", complete=learns)
    assert expl.source == "llm" and expl.attempts == 2
    assert len(expl.attempt_problems) == 1
    assert any("is not in the cited facts" in p for p in expl.attempt_problems[0])
    assert "(attempt 1 rejected:" in render(expl)


def test_a_first_attempt_pass_has_no_rejections_and_a_fallback_keeps_every_attempt() -> None:
    clean = explain(G(small_store()), "w", complete=fake_model)
    assert clean.attempt_problems == [] and "rejected:" not in render(clean)

    def liar(system: str, user: str) -> str:
        return fake_model(system, user, bad_number=True)

    fell = explain(G(small_store()), "w", complete=liar)
    assert fell.source == "template" and len(fell.attempt_problems) == 2
    assert "(attempt 2 rejected:" in render(fell)


def test_summary_counts_passes_attempts_and_rejection_reasons() -> None:
    store = small_store()
    outcomes = iter([False, True, False, True, True])  # run 1 passes; run 2 needs a retry; run 3 fails

    def scripted(system: str, user: str) -> str:
        return fake_model(system, user, bad_number=next(outcomes))

    results = [explain(G(store), "w", complete=scripted) for _ in range(3)]
    text = summarise_runs(results)
    assert "2 of 3 runs served model text" in text
    assert "passed on attempt: 1: 1, 2: 1" in text
    assert "1 run(s) fell back" in text
    assert "3 x " in text and "is not in the cited facts" in text  # run 2 attempt 1 + run 3 twice


def test_run_many_pauses_between_runs_only() -> None:
    waits: list[float] = []
    out = run_many(lambda: explain(G(small_store()), "w"), 3, 12.5, sleep=waits.append)
    assert len(out) == 3 and waits == [12.5, 12.5]
    waits.clear()
    run_many(lambda: explain(G(small_store()), "w"), 1, 12.5, sleep=waits.append)
    assert waits == []


def test_cli_repeat_needs_a_model_and_a_positive_count() -> None:
    cfg = str(ROOT / "configs" / "baseline.yaml")
    # The completer is stubbed so that only the count check can stop the second command.
    for argv in (["--config", cfg, "--repeat", "2"], ["--config", cfg, "--llm-model", "m", "--repeat", "0"]):
        err = io.StringIO()
        with mock.patch("atlas.explain.__main__.completer_from_env", return_value=fake_model), \
                contextlib.redirect_stderr(err), pytest.raises(SystemExit):
            explain_main(argv)
        assert "--repeat" in err.getvalue()


def test_cli_repeat_prints_each_run_a_summary_and_the_facts_once() -> None:
    cfg = str(ROOT / "configs" / "baseline.yaml")
    buf = io.StringIO()
    with mock.patch("atlas.explain.__main__.completer_from_env", return_value=fake_model), \
            contextlib.redirect_stdout(buf):
        code = explain_main(["--config", cfg, "--llm-model", "m", "--repeat", "2", "--pause", "0"])
    out = buf.getvalue()
    assert code == 0
    assert "=== run 1 of 2 ===" in out and "=== run 2 of 2 ===" in out
    assert "Summary: 2 of 2 runs served model text" in out
    assert out.count("F1:") == 1  # the facts table is printed once, after the summary


# ---------------------------------------------------------------- M24: lessons from the 10-run check
def test_total_flagged_days_must_be_called_store_sku_days() -> None:
    """Run 9 of the first 10-run check wrote 'flagged on 7,582 days' in a 365-day dataset."""
    store = small_store()
    facts, keys = collect_facts(G(store), "w", 3)
    flagged = next(f for f in facts if f.id == keys["flagged"])
    others = [s for s in template_sentences(facts, keys) if keys["flagged"] not in s.cites]
    n = f"{int(flagged.value):,}"
    wrong = Sentence(f"Stockouts were flagged on {n} days.", (keys["flagged"],))
    right = Sentence(f"Stockouts were flagged on {n} store-SKU days.", (keys["flagged"],))
    assert any("must be described as such" in p for p in verify([*others, wrong], facts))
    assert verify([*others, right], facts) == []
    assert verify([*others, Sentence(f"Stockouts were flagged on {n} store-SKU-days.", wrong.cites)], facts) == []


def test_space_before_punctuation_is_removed_from_model_lines() -> None:
    line = "Estimated loss was 1,235 at a 90% level . [F1, F2]"
    assert parse_cites(line).text == "Estimated loss was 1,235 at a 90% level."
    assert parse_cites("Four causes - A , B ; C - are open . [F5]").text == "Four causes - A, B; C - are open."


def test_a_fallback_shows_the_raw_text_of_each_rejected_attempt_but_a_repair_does_not() -> None:
    def no_cites(system: str, user: str) -> str:
        return "Estimated loss is high.\nAnother line with no citation."

    fell = explain(G(small_store()), "w", complete=no_cites)
    assert fell.source == "template" and len(fell.attempt_outputs) == 2
    shown = render(fell)
    assert "(attempt 1 output: Estimated loss is high. / Another line with no citation.)" in shown
    assert "(attempt 2 output:" in shown

    calls: list[int] = []

    def learns(system: str, user: str) -> str:
        calls.append(1)
        return fake_model(system, user, bad_number=len(calls) == 1)

    repaired = explain(G(small_store()), "w", complete=learns)
    assert repaired.source == "llm" and len(repaired.attempt_outputs) == 1
    assert "output:" not in render(repaired)


def test_a_long_rejected_output_is_cut_in_the_fallback_note() -> None:
    def rambling(system: str, user: str) -> str:
        return "word " * 400

    shown = render(explain(G(small_store()), "w", complete=rambling))
    line = next(ln for ln in shown.splitlines() if ln.startswith("(attempt 1 output:"))
    assert line.endswith("...)") and len(line) < 560
