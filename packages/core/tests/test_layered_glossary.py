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


def test_lexicon_donors_skips_populated_latin_entries_and_uses_exact_lookup() -> None:
    class _SpyLexicons:
        def __init__(self, responses: dict[str, Entry]) -> None:
            self.responses = responses
            self.exact_calls: list[list[str]] = []

        def lookup_many(self, terms: list[str], *, pair: Any) -> dict[str, Entry]:
            raise AssertionError("donor enrichment must call lookup_exact_many, not lookup_many")

        def lookup_exact_many(self, terms: list[str], *, pair: Any) -> dict[str, Entry]:
            batch = list(terms)
            self.exact_calls.append(batch)
            return {
                f"w:{pair.target.fold(term)}": self.responses[term]
                for term in batch
                if term in self.responses
            }

    spy = _SpyLexicons(
        {
            "plaza": Entry(
                term="plaza",
                gloss="square",
                source="lexicon",
                ipa="/ˈplasa/",
                pronunciation_note="stress on first syllable",
            ),
        }
    )
    layered = LayeredGlossary(DEFAULT_PAIR, lexicons=spy)  # type: ignore[arg-type]

    # Latin-script deck entries with ipa + pronunciation_note populated must trigger zero lexicon queries.
    populated_deck = [
        {
            "id": 1,
            "term": "mesa",
            "lemma": "mesa",
            "gloss": "table",
            "ipa": "/ˈmesa/",
            "pronunciation_note": "stress on first syllable",
        },
        {
            "id": 2,
            "term": "silla",
            "lemma": "silla",
            "gloss": "chair",
            "ipa": "/ˈsiʝa/",
            "pronunciation_note": "stress on first syllable",
        },
    ]
    layered.rebuild_deck(populated_deck)
    assert spy.exact_calls == []

    # Entry missing ipa/pronunciation_note queries via lookup_exact_many (never lookup_many).
    layered.apply_deck_deltas([
        {"op": "upsert", "word_id": 3, "word": {"id": 3, "term": "plaza", "lemma": "plaza", "gloss": "town square"}},
    ])
    assert spy.exact_calls == [["plaza"]]
    enriched = layered.glossary.lookup("plaza")
    assert enriched is not None
    assert enriched.ipa == "/ˈplasa/"
    assert enriched.pronunciation_note == "stress on first syllable"


def test_lexicon_donors_respects_script_specific_fields_for_non_latin_pairs() -> None:
    class _SpyLexicons:
        def __init__(self) -> None:
            self.exact_calls: list[list[str]] = []

        def lookup_exact_many(self, terms: list[str], *, pair: Any) -> dict[str, Entry]:
            self.exact_calls.append(list(terms))
            return {}

    # Korean expects reading, hanja, and pronunciation_note.
    ko_spy = _SpyLexicons()
    ko_layered = LayeredGlossary(get_pair_or_default("en-ko"), lexicons=ko_spy)  # type: ignore[arg-type]
    ko_layered.rebuild_deck([
        {
            "id": 1,
            "term": "시간",
            "lemma": "시간",
            "gloss": "time",
            "ipa": "/ɕiɡan/",
            "pronunciation_note": "plain",
        },
    ])
    assert ko_spy.exact_calls == [["시간"]]

    ko_spy.exact_calls.clear()
    ko_layered.rebuild_deck([
        {
            "id": 2,
            "term": "시간",
            "lemma": "시간",
            "gloss": "time",
            "reading": "si-gan",
            "hanja": "時間",
            "pronunciation_note": "plain",
        },
    ])
    assert ko_spy.exact_calls == []

    # Japanese expects reading and pronunciation_note.
    ja_spy = _SpyLexicons()
    ja_layered = LayeredGlossary(get_pair_or_default("en-ja"), lexicons=ja_spy)  # type: ignore[arg-type]
    ja_layered.rebuild_deck([
        {
            "id": 1,
            "term": "時間",
            "lemma": "時間",
            "gloss": "time",
            "reading": "じかん",
            "pronunciation_note": "flat",
        },
    ])
    assert ja_spy.exact_calls == []


def test_deck_layer_deferred_sort_ordering_parity_and_edge_cases() -> None:
    # 1. Out-of-order word_id inputs produce descending word_id order.
    layered = LayeredGlossary(DEFAULT_PAIR)
    deck_out_of_order = [
        {"id": 5, "term": "banco", "lemma": "banco", "gloss": "five"},
        {"id": 20, "term": "banco", "lemma": "banco", "gloss": "twenty"},
        {"id": 10, "term": "banco", "lemma": "banco", "gloss": "ten"},
    ]
    layered.rebuild_deck(deck_out_of_order)
    assert [e["gloss"] for e in layered.glossary.compact()["w:banco"]] == ["twenty", "ten", "five"]

    # 2. Missing IDs use fallback -1 - idx ordering (preserves input order).
    deck_no_ids = [
        {"term": "banco", "lemma": "banco", "gloss": "first"},
        {"term": "banco", "lemma": "banco", "gloss": "second"},
        {"term": "banco", "lemma": "banco", "gloss": "third"},
    ]
    layered.rebuild_deck(deck_no_ids)
    assert [e["gloss"] for e in layered.glossary.compact()["w:banco"]] == ["first", "second", "third"]

    # 3. Same-word_id tie-breaking stability preserves insertion order.
    deck_tied = [
        {"id": 7, "term": "banco", "lemma": "banco", "gloss": "alpha"},
        {"id": 7, "term": "banco", "lemma": "banco", "gloss": "beta"},
        {"id": 9, "term": "banco", "lemma": "banco", "gloss": "top"},
    ]
    layered.rebuild_deck(deck_tied)
    assert [e["gloss"] for e in layered.glossary.compact()["w:banco"]] == ["top", "alpha", "beta"]

    # 4. Multi-upsert delta batch + upsert followed by delete removing a bucket before sort_buckets.
    layered.rebuild_deck([])
    layered.apply_deck_deltas([
        {"op": "upsert", "word_id": 2, "word": {"id": 2, "term": "banco", "lemma": "banco", "gloss": "two"}},
        {"op": "upsert", "word_id": 8, "word": {"id": 8, "term": "banco", "lemma": "banco", "gloss": "eight"}},
        {"op": "upsert", "word_id": 4, "word": {"id": 4, "term": "banco", "lemma": "banco", "gloss": "four"}},
        {"op": "upsert", "word_id": 99, "word": {"id": 99, "term": "efimero", "lemma": "efimero", "gloss": "ephemeral"}},
        {"op": "delete", "word_id": 99},
    ])
    assert [e["gloss"] for e in layered.glossary.compact()["w:banco"]] == ["eight", "four", "two"]
    assert "w:efimero" not in layered.glossary.compact()


def test_deck_layer_rebuild_sorts_shared_buckets_once_not_per_insert() -> None:
    import cProfile

    from app.glossary.layered import _DeckLayer

    n = 60
    deck = [{"id": i, "term": f"palabr{i}", "lemma": "palabra", "gloss": f"g{i}"} for i in range(1, n + 1)]
    layer = _DeckLayer(DEFAULT_PAIR)

    sort_buckets_calls = 0
    orig_sort_buckets = layer._index.sort_buckets

    def _counting_sort_buckets(keys: Any) -> None:
        nonlocal sort_buckets_calls
        sort_buckets_calls += 1
        orig_sort_buckets(keys)

    layer._index.sort_buckets = _counting_sort_buckets  # type: ignore[method-assign]

    profiler = cProfile.Profile()
    profiler.enable()
    layer.rebuild(deck)
    profiler.disable()

    list_sort_calls = sum(
        entry.callcount
        for entry in profiler.getstats()
        if isinstance(entry.code, str) and "method 'sort' of 'list' objects" in entry.code
    )
    assert sort_buckets_calls == 1
    # Shared stem/lemma buckets (s:palabr, w:palabra) are each sorted once, not N - 1 times.
    assert 1 <= list_sort_calls <= 5, f"expected deferred sorting (<=5 list.sort calls), got {list_sort_calls}"
    # Verify final descending word_id order in the shared lemma and stem buckets.
    assert [e.gloss for e in layer.entries["w:palabra"][:3]] == [f"g{n}", f"g{n - 1}", f"g{n - 2}"]
    assert layer.entries["s:palabr"][0].gloss == f"g{n}"
    assert layer.entries["s:palabr"][-1].gloss == "g1"

