"""Explain layer: facts, verifier, template writer, model fallback, doc retrieval."""

import contextlib
import io
import json
import os
import pathlib

import pytest

from atlas.api import Dataset, DatasetStore, handle_request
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
from atlas.explain.llm import anthropic_completer
from atlas.explain.narrate import Explanation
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
    facts, keys = collect_facts(store, "w", top=3)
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
    facts, keys = collect_facts(small_store(), "w")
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
        collect_facts(store, "t1")


# ---------------------------------------------------------------- template writer
def test_template_explanation_is_verified_and_complete() -> None:
    store = small_store()
    expl = explain(store, "w")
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
    expl = explain(small_store(synthetic=False), "w")
    assert not any("simulated" in s.text for s in expl.sentences)
    assert verify(expl.sentences, expl.facts) == []


def test_explanation_is_deterministic_and_renders_citations() -> None:
    a, b = explain(small_store(), "w"), explain(small_store(), "w")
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
        ("Estimated loss was 1,234.6.", ("F1",)),
        ("An estimated 6.3% of revenue.", ("F2",)),
        ("S004/K0031 had 67 flagged days.", ("F3", "F4")),
    ],
)
def test_verifier_accepts_faithful_sentences(text: str, cites: tuple) -> None:
    assert check(text, *cites) == []


@pytest.mark.parametrize(
    "text, cites",
    [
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
def _good_lines(store: DatasetStore) -> str:
    facts, keys = collect_facts(store, "w")
    lost = value(facts, keys, "lost")
    return (
        f"This is simulated data, not real revenue. [{keys['synthetic']}]\n"
        f"- Estimated revenue lost to stockouts was {lost:,.0f}. [{keys['lost']}]\n"
    )


def test_model_output_is_used_when_it_passes_verification() -> None:
    store = small_store()
    expl = explain(store, "w", complete=lambda _s, _u: _good_lines(store))
    assert expl.source == "llm" and expl.fallback_reason is None
    assert len(expl.sentences) == 2


def test_fabricated_number_falls_back_to_template() -> None:
    store = small_store()
    bad = _good_lines(store).replace("Estimated revenue lost to stockouts was ", "Estimated revenue lost to stockouts was 9")
    expl = explain(store, "w", complete=lambda _s, _u: bad)
    assert expl.source == "template"
    assert "rejected" in (expl.fallback_reason or "")
    assert verify(expl.sentences, expl.facts) == []


def test_model_failure_falls_back_to_template() -> None:
    def broken(_s: str, _u: str) -> str:
        raise OSError("network down")

    expl = explain(small_store(), "w", complete=broken)
    assert expl.source == "template" and "failed" in (expl.fallback_reason or "")


def test_model_sees_only_the_facts() -> None:
    store = small_store()
    seen: list[str] = []

    def spy(system: str, user: str) -> str:
        seen.extend([system, user])
        return ""

    expl = explain(store, "w", complete=spy)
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
