"""Direct unit and parity tests for LayeredGlossary and unified Glossary indexing."""

from __future__ import annotations

from typing import Any

from app import diglot
from app.diglot import Article
from app.glossary import Entry, Glossary, LayeredGlossary, build_glossary
from app.languages import DEFAULT_PAIR, get_pair_or_default

ARTICLE_ONE_MD = """# First Lesson

Los **anales** (*annals*) muestran **estrellas** (*stars*) brillantes.

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **volverse / se vuelva, se volverá** (*to become*)
"""

ARTICLE_ONE_EDITED_MD = """# First Lesson Revised

Los **anales** (*chronicles*) muestran **cometas** (*comets*) brillantes.
"""

ARTICLE_TWO_MD = """# Second Lesson

El **océano** (*ocean*) guarda **corrientes** (*currents*) profundas.
"""


def _parse(md: str, slug: str, pair_id: str = "en-es") -> Article:
    pair = get_pair_or_default(pair_id)
    article = diglot.parse_article(md, fallback_slug=slug, pair=pair)
    assert article is not None
    return article


def _assert_parity(
    layered: LayeredGlossary,
    articles: list[Article],
    deck: list[dict[str, Any]],
    probes: list[str],
) -> None:
    expected = build_glossary(layered.pair, articles, deck)
    actual = layered.glossary
    assert len(actual) == len(expected)
    assert actual.compact_keys() == expected.compact_keys()
    assert actual.compact() == expected.compact()
    for term in probes:
        got = actual.lookup(term)
        want = expected.lookup(term)
        assert (got.to_dict() if got else None) == (want.to_dict() if want else None), term


def test_layered_glossary_sync_corpus_add_edit_remove_and_parity() -> None:
    art1 = _parse(ARTICLE_ONE_MD, "lesson-one")
    art2 = _parse(ARTICLE_TWO_MD, "lesson-two")
    probes = ["anales", "estrellas", "cometas", "vuelve", "océano", "corrientes"]

    layered = LayeredGlossary(DEFAULT_PAIR)

    # Initial corpus sync.
    layered.sync_corpus([art1])
    _assert_parity(layered, [art1], [], probes)
    assert layered.glossary.lookup("anales") is not None
    assert layered.glossary.lookup("océano") is None

    # Adding a second article preserves the first and indexes the second.
    layered.sync_corpus([art1, art2])
    _assert_parity(layered, [art1, art2], [], probes)
    assert layered.glossary.lookup("océano") is not None

    # Editing an existing article (new object with same slug) removes stale terms and adds new ones.
    art1_edited = _parse(ARTICLE_ONE_EDITED_MD, "lesson-one")
    layered.sync_corpus([art1_edited, art2])
    _assert_parity(layered, [art1_edited, art2], [], probes)
    assert layered.glossary.lookup("estrellas") is None
    assert layered.glossary.lookup("cometas") is not None
    assert layered.glossary.lookup("anales").gloss == "chronicles"  # type: ignore[union-attr]

    # Removing an article cleans up its buckets and compact keys.
    layered.sync_corpus([art1_edited])
    _assert_parity(layered, [art1_edited], [], probes)
    assert layered.glossary.lookup("océano") is None
    assert "w:oceano" not in layered.glossary.compact_keys()


def test_layered_glossary_rebuild_deck_and_deltas_ordering_parity() -> None:
    art1 = _parse(ARTICLE_ONE_MD, "lesson-one")
    probes = ["anales", "banco", "genoma", "hablar", "hablaba"]

    word_1 = {"id": 1, "term": "banco", "lemma": "banco", "gloss": "bench"}
    word_2 = {"id": 2, "term": "banco", "lemma": "banco", "gloss": "bank"}
    word_3 = {"id": 3, "term": "hablaba", "lemma": "hablar", "gloss": "used to speak"}

    layered = LayeredGlossary(DEFAULT_PAIR)
    layered.sync_corpus([art1])

    # Rebuild deck in store order (descending id: [word_2, word_1]).
    layered.rebuild_deck([word_2, word_1])
    _assert_parity(layered, [art1], [word_2, word_1], probes)
    assert [e["gloss"] for e in layered.glossary.compact()["w:banco"]] == ["bank", "bench"]

    # Incremental upsert of an older word_id preserves relative ordering with newer word_id.
    word_1_updated = {"id": 1, "term": "banco", "lemma": "banco", "gloss": "wooden bench"}
    layered.apply_deck_deltas([{"op": "upsert", "word_id": 1, "word": word_1_updated}])
    _assert_parity(layered, [art1], [word_2, word_1_updated], probes)
    assert [e["gloss"] for e in layered.glossary.compact()["w:banco"]] == ["bank", "wooden bench"]

    # Incremental upsert of a newer word_id sharing the same key places it first, matching rebuild.
    word_4 = {"id": 4, "term": "banco", "lemma": "banco", "gloss": "shoal"}
    layered.apply_deck_deltas([
        {"op": "upsert", "word_id": 3, "word": word_3},
        {"op": "upsert", "word_id": 4, "word": word_4},
    ])
    expected_deck = [word_4, word_3, word_2, word_1_updated]
    _assert_parity(layered, [art1], expected_deck, probes)
    assert [e["gloss"] for e in layered.glossary.compact()["w:banco"]] == [
        "shoal",
        "bank",
        "wooden bench",
    ]
    assert layered.glossary.lookup("hablar") is not None

    # Deleting a word and deleting an unknown id both stay clean and match rebuild.
    layered.apply_deck_deltas([
        {"op": "delete", "word_id": 2},
        {"op": "delete", "word_id": 999},
    ])
    _assert_parity(layered, [art1], [word_4, word_3, word_1_updated], probes)
    assert [e["gloss"] for e in layered.glossary.compact()["w:banco"]] == ["shoal", "wooden bench"]


def test_layered_glossary_donor_override_add_update_and_remove() -> None:
    art1 = _parse(ARTICLE_ONE_MD, "lesson-one")
    probes = ["anales", "estrellas"]

    layered = LayeredGlossary(DEFAULT_PAIR)
    layered.sync_corpus([art1])

    initial_hit = layered.glossary.lookup("anales")
    assert initial_hit is not None
    assert initial_hit.source == "focus"
    assert initial_hit.reading is None
    assert initial_hit.hanja is None
    assert initial_hit.pronunciation_note is None

    # Adding a donor deck word propagates phonetic fields to the same-surface corpus entry.
    donor_v1 = {
        "id": 10,
        "term": "anales",
        "lemma": "anales",
        "gloss": "historical annals",
        "reading": "a-na-les",
        "hanja": "年代記",
        "ipa": "/aˈnales/",
        "pronunciation_note": "stress on second syllable",
    }
    layered.apply_deck_deltas([{"op": "upsert", "word_id": 10, "word": donor_v1}])
    _assert_parity(layered, [art1], [donor_v1], probes)
    enriched = layered.glossary.lookup("anales")
    assert enriched is not None
    assert enriched.source == "focus"
    assert enriched.reading == "a-na-les"
    assert enriched.hanja == "年代記"
    assert enriched.pronunciation_note == "stress on second syllable"

    # Updating the donor propagates the updated fields across all keys of the corpus entry.
    donor_v2 = {**donor_v1, "reading": "ah-nah-les", "pronunciation_note": "updated note"}
    layered.apply_deck_deltas([{"op": "upsert", "word_id": 10, "word": donor_v2}])
    _assert_parity(layered, [art1], [donor_v2], probes)
    updated = layered.glossary.lookup("anales")
    assert updated is not None
    assert updated.reading == "ah-nah-les"
    assert updated.pronunciation_note == "updated note"

    # Removing the donor reverts corpus entries cleanly without mutating the underlying raw Entry.
    layered.apply_deck_deltas([{"op": "delete", "word_id": 10}])
    _assert_parity(layered, [art1], [], probes)
    reverted = layered.glossary.lookup("anales")
    assert reverted is not None
    assert reverted.source == "focus"
    assert reverted.reading is None
    assert reverted.hanja is None
    assert reverted.pronunciation_note is None


def test_glossary_apply_bucket_updates_maintains_counts_and_compact_keys() -> None:
    glossary = Glossary(pair=DEFAULT_PAIR)
    entry_a = Entry(term="sol", gloss="sun", source="your deck")
    entry_b = Entry(term="luna", gloss="moon", source="your deck")

    glossary.apply_bucket_updates({"w:sol": [entry_a], "s:sol": [entry_a]})
    assert len(glossary) == 1
    assert glossary.compact_keys() == frozenset({"w:sol"})

    glossary.apply_bucket_updates({"w:luna": [entry_b]})
    assert len(glossary) == 2
    assert glossary.compact_keys() == frozenset({"w:sol", "w:luna"})

    glossary.apply_bucket_updates({"w:sol": [], "s:sol": []})
    assert len(glossary) == 1
    assert glossary.compact_keys() == frozenset({"w:luna"})
    assert glossary.lookup("sol") is None
    assert glossary.lookup("luna") is entry_b
