"""Tests for the local glossary.

The point of this module is that a click should not cost a model call, so the
tests are mostly about *coverage*: that the corpus's own translations are
actually found, that inflections find them, and that the index prefers the
article's curated translation over an incidental one.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.diglot import parse_article
from app.glossary import Glossary, build_glossary
from app.languages import DEFAULT_PAIR

ARTICLE = """### Article Identification & Preview

- **Article Title:** A Test Article
- **Author:** Someone

# A Test Article

**By Someone**

El arte se vuelve **más personal** (*more personal*) cada vez, y los anales (*annals*)
de la historia del arte **pintan** (*they paint*) un panorama diferente. Siguiendo esta
tendencia, **podemos esperar que** la IA empuje a los artistas.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **volverse** / **se vuelve, se volverá** (*to become*)

**Grammar Breakdown**

1. **Future Tense:** Something about *será*.
"""


def build(text: str = ARTICLE, deck: list[dict] | None = None) -> tuple[Glossary, object]:
    article = parse_article(text, fallback_slug="a-test-article")
    assert article is not None
    return build_glossary(DEFAULT_PAIR, [article], deck or []), article


# ---------------------------------------------------------------- indexing --


def test_keys_cover_form_content_word_and_stem():
    keys = Glossary.keys_for("se vuelve")
    assert "w:se vuelve" in keys
    assert "c:vuelve" in keys                   # the word that carries the meaning
    assert any(key.startswith("s:") for key in keys)
    # ...and *not* the clitic. Keying a phrase under its first word made every
    # reflexive phrase in a library a candidate for every other: "se vuelve" could be
    # answered with another lesson's "se han debilitado".
    assert "w:se" not in keys


def test_a_clitic_never_keys_an_entry():
    """The same rule from the other side: an entry whose first word is a clitic is
    findable by its own form and by the word that carries its meaning, and by nothing
    else."""
    keys = Glossary.keys_for("se han debilitado")
    assert "w:se han debilitado" in keys
    assert "c:debilitado" in keys
    assert "w:se" not in keys


def test_lookup_finds_an_exact_form():
    glossary, _ = build()
    entry = glossary.lookup("pintan")
    assert entry is not None
    assert entry.gloss == "they paint" or "paint" in entry.gloss


def test_lookup_sees_through_an_inflection():
    """The vocabulary box gives "volverse / se vuelve, se volverá"; clicking any
    of those three forms must find it."""
    glossary, _ = build()
    for form in ("volverse", "se vuelve", "se volverá", "vuelve"):
        entry = glossary.lookup(form)
        assert entry is not None, form
        assert entry.gloss == "to become"


def test_lookup_misses_return_none():
    glossary, _ = build()
    assert glossary.lookup("hipopótamo") is None
    assert glossary.lookup("") is None


def test_focus_phrases_are_indexed():
    glossary, _ = build()
    entry = glossary.lookup("más personal")
    assert entry is not None
    assert entry.source == "focus"
    assert entry.gloss == "more personal"


def test_inline_gloss_maps_to_the_word_before_it():
    """The parser ends a Spanish span where its gloss begins, so the gloss
    describes the last word of that span -- here, "anales"."""
    glossary, _ = build()
    entry = glossary.lookup("anales")
    assert entry is not None
    assert entry.gloss == "annals"
    assert entry.source == "article"


def test_vocabulary_box_entries_are_split_into_forms():
    glossary, _ = build()
    entries = {glossary.lookup(form).term for form in ("volverse", "se vuelve", "se volverá")}
    assert entries == {"volverse", "se vuelve", "se volverá"}


def test_curated_entries_win_over_incidental_ones():
    """A phrase the lesson bolds is a better answer than a gloss it happened to
    pass through, so the index prefers it."""
    glossary, _ = build()
    entry = glossary.lookup("más personal")
    assert entry.source == "focus"


def test_deck_words_are_indexed():
    deck = [{"term": "el genoma", "lemma": "genoma", "gloss": "the genome"}]
    glossary, _ = build(deck=deck)
    assert glossary.lookup("el genoma").gloss == "the genome"
    assert glossary.lookup("genoma").gloss == "the genome"


def test_glossless_deck_words_are_skipped():
    deck = [{"term": "el genoma", "lemma": "genoma", "gloss": None}]
    glossary, _ = build(deck=deck)
    assert glossary.lookup("el genoma") is None


def test_entries_record_where_they_came_from():
    glossary, _ = build()
    entry = glossary.lookup("anales")
    assert entry.article == "a-test-article"
    assert entry.article_title == "A Test Article"


def test_compact_ships_only_whole_word_keys():
    """The browser cannot compute a Spanish stem, so stem keys would be dead
    weight on the wire."""
    glossary, _ = build()
    compact = glossary.compact()
    assert compact
    assert all(key.startswith("w:") for key in compact)
    assert "w:pintan" in compact


def test_compact_entries_are_plain_json():
    glossary, _ = build()
    payload = glossary.compact()["w:pintan"]
    # A key maps to a list because two lessons can gloss the same form, and the
    # browser picks the one from the lesson being read -- exactly as the server does.
    assert isinstance(payload, list) and payload
    assert set(payload[0]) >= {"term", "gloss", "source"}
    assert isinstance(payload[0]["term"], str)


def test_accumulating_rebuild_replaces_rather_than_merges():
    glossary, _ = build()
    before = len(glossary)
    glossary.replace_from(build_glossary(glossary.pair, [], []))  # rebuild with nothing
    assert len(glossary) == 0
    assert before > 0


def test_a_derivation_is_not_answered_from_its_root():
    """The corpus box says "profundizar / profundizando, profundiza (to deepen)". A
    click on **profundamente** -- the adverb, in an article that does not gloss it --
    was answered "to deepen", because all of those share the stem ``profun``. That is
    a different word, and an instant wrong answer is worse than a slow right one: it
    teaches the reader to distrust every instant lookup."""
    with_verb = ARTICLE.replace(
        "- **volverse** / **se vuelve, se volverá** (*to become*)",
        "- **volverse** / **se vuelve, se volverá** (*to become*)\n"
        "- **profundizar** / **profundizando, profundiza** (*to deepen*)")
    glossary, _ = build(with_verb)
    assert glossary.lookup("profundizar") is not None, "the word the lesson teaches"
    assert glossary.lookup("profundiza") is not None, "an inflection of it"
    assert glossary.lookup("profundizando") is not None, "and another"
    # ...and the ones it does not: the shapes are what gives them away.
    assert glossary.lookup("profundamente") is None, "the adverb is another word"
    assert glossary.lookup("profundidad") is None, "so is the noun"


def test_the_lesson_being_read_wins_over_another_lesson():
    """The same form can be glossed differently by two lessons -- ``se vuelve`` is
    *becomes* in one and part of ``se vuelve a estudiar`` in another -- and a click in
    the second used to be answered with the first lesson's sense."""
    from app.diglot import parse_article

    # Different titles, because the slug comes from the title: two lessons with the
    # same name are one lesson as far as the index is concerned.
    one = parse_article(ARTICLE, fallback_slug="one")
    other = parse_article(ARTICLE.replace("A Test Article", "Another Test Article")
                                 .replace("(*to become*)", "(*to go back to studying*)"),
                          fallback_slug="other")
    glossary = build_glossary(DEFAULT_PAIR, [one, other], [])

    assert glossary.lookup("se vuelve", article="a-test-article").gloss == "to become"
    assert glossary.lookup("se vuelve", article="another-test-article").gloss == "to go back to studying"
    # With no lesson named, the best-sourced entry stands -- first seen among equals.
    assert glossary.lookup("se vuelve") is not None
    # And the browser is sent both, so it can make the same choice the server would.
    assert len(glossary.compact()["w:se vuelve"]) == 2


def test_batch_build_deduplicates_ranks_and_preserves_tie_breaking():
    from app.glossary import Entry

    art1 = parse_article(
        ARTICLE.replace("A Test Article", "First Lesson")
        .replace("**pintan** (*they paint*)", "**pintan** (*first inline*)"),
        fallback_slug="first-lesson",
    )
    art2 = parse_article(
        ARTICLE.replace("A Test Article", "Second Lesson")
        .replace("**pintan** (*they paint*)", "**pintan** (*second inline*)"),
        fallback_slug="second-lesson",
    )
    deck = [
        {"term": "pintan", "lemma": "pintar", "gloss": "deck paint"},
        {"term": "pintan", "lemma": "pintar", "gloss": "deck paint"},  # duplicate
        {"term": "anales", "lemma": "anales", "gloss": "deck annals"},
    ]
    glossary = build_glossary(DEFAULT_PAIR, [art1, art2, art1], deck)

    # Deduplicated: art1 passed twice does not create duplicate entries.
    bucket = glossary.entries["w:pintan"]
    assert [(e.term, e.gloss, e.source, e.article) for e in bucket] == [
        ("pintan", "first inline", "focus", "first-lesson"),
        ("pintan", "second inline", "focus", "second-lesson"),
        ("pintan", "deck paint", "your deck", None),
    ]
    # First-seen tie-breaking among equal _SOURCE_RANK entries.
    assert glossary.lookup("pintan").gloss == "first inline"
    assert glossary.lookup("pintan", article="second-lesson").gloss == "second inline"

    # Direct _add() outside build() still deduplicates and sorts by _SOURCE_RANK.
    standalone = Glossary()
    standalone._add(Entry(term="prueba", gloss="deck gloss", source="your deck"))
    standalone._add(Entry(term="prueba", gloss="deck gloss", source="your deck"))
    standalone._add(Entry(term="prueba", gloss="focus gloss", source="focus", article="a1"))
    assert [(e.gloss, e.source) for e in standalone.entries["w:prueba"]] == [
        ("focus gloss", "focus"),
        ("deck gloss", "your deck"),
    ]


# ----------------------------------------- unit-aware inline gloss guards --


def test_source_rank_places_lexicon_below_deck():
    from app.glossary import _SOURCE_RANK

    assert _SOURCE_RANK["focus"] < _SOURCE_RANK["vocabulary box"]
    assert _SOURCE_RANK["vocabulary box"] < _SOURCE_RANK["article"]
    assert _SOURCE_RANK["article"] < _SOURCE_RANK["your deck"]
    assert _SOURCE_RANK["your deck"] < _SOURCE_RANK["lexicon"]


def test_ja_ko_multi_word_clauses_do_not_collapse_onto_last_word():
    """Unspaced base languages like Japanese must never bind a full-clause gloss
    onto the final Korean word."""
    from app.languages import JA_KO_PAIR

    doc = """### Article Identification & Preview

- **Article Title:** 市場の朝
- **Language Pair:** ja-ko

# 市場の朝

土曜日の朝、광장 쪽으로 천천히 걸어가 (*広場の方へゆっくり歩いて*)角で止まった。
店主は「아저씨 (*おじさん*)」と笑い、따뜻한 커피 (*温かいコーヒー*)を注いだ。
"""
    art = parse_article(doc, fallback_slug="ja-ko-guards")
    assert art is not None
    glossary = build_glossary(JA_KO_PAIR, [art], [])

    # Long clause (>4 Japanese units) must not bind onto the final verb 걸어가.
    assert glossary.lookup("걸어가", pair=JA_KO_PAIR) is None
    # Single-word inline gloss (<=2 units) is preserved.
    uncle = glossary.lookup("아저씨", pair=JA_KO_PAIR)
    assert uncle is not None
    assert uncle.gloss == "おじさん"
    assert uncle.source == "article"
    # Short unbolded phrase (len(words) <= 4 and gloss_units <= 4) indexes the full phrase, not words[-1].
    coffee_phrase = glossary.lookup("따뜻한 커피", pair=JA_KO_PAIR)
    assert coffee_phrase is not None
    assert coffee_phrase.gloss == "温かいコーヒー"
    assert "w:커피" not in glossary.entries


def test_bold_multi_word_focus_idioms_do_not_collapse_onto_final_word():
    """Step 1 already indexes bold focus spans; Step 3 must skip span.target == True."""
    from app.languages import EN_FR_PAIR, JA_KO_PAIR

    es_doc = """### Article Identification & Preview

- **Article Title:** Idiom ES
- **Language Pair:** en-es

# Idiom ES

El cambio **sin embargo** (*however*) llega pronto, y **a menudo** (*often*) pasa.
"""
    es_art = parse_article(es_doc, fallback_slug="idiom-es")
    es_g = build_glossary(DEFAULT_PAIR, [es_art], [])
    assert es_g.lookup("sin embargo").source == "focus"
    assert "w:embargo" not in es_g.entries
    assert "w:menudo" not in es_g.entries

    fr_doc = """### Article Identification & Preview

- **Article Title:** Idiom FR
- **Language Pair:** en-fr

# Idiom FR

Nous lisons **tout à coup** (*suddenly*) dans le jardin.
"""
    fr_art = parse_article(fr_doc, fallback_slug="idiom-fr")
    fr_g = build_glossary(EN_FR_PAIR, [fr_art], [])
    assert fr_g.lookup("tout à coup", pair=EN_FR_PAIR).source == "focus"
    assert "w:coup" not in fr_g.entries

    ko_doc = """### Article Identification & Preview

- **Article Title:** Idiom KO
- **Language Pair:** ja-ko

# Idiom KO

今日は **아침 시장** (*朝市*)へ行きました。
"""
    ko_art = parse_article(ko_doc, fallback_slug="idiom-ko")
    ko_g = build_glossary(JA_KO_PAIR, [ko_art], [])
    assert ko_g.lookup("아침 시장", pair=JA_KO_PAIR).source == "focus"
    assert "w:시장" not in ko_g.entries


def test_spaced_base_inline_gloss_guards_function_words_phrases_and_drops():
    doc = """### Article Identification & Preview

- **Article Title:** Spaced Guards
- **Language Pair:** en-es

# Spaced Guards

Vimos el puente (*the bridge*), bebimos café oscuro (*dark roast*),
y caminamos por la ciudad antigua (*walking through the old sunlit city at dawn*).
También hubo un gesto (*...*).
"""
    art = parse_article(doc, fallback_slug="spaced-guards")
    glossary = build_glossary(DEFAULT_PAIR, [art], [])

    # 2-unit gloss starting with a base function word ("the") binds to words[-1].
    bridge = glossary.lookup("puente")
    assert bridge is not None
    assert bridge.gloss == "the bridge"
    assert bridge.source == "article"

    # 2-unit gloss NOT starting with a function word binds to the 2-word phrase, not words[-1].
    roast = glossary.lookup("café oscuro")
    assert roast is not None
    assert roast.gloss == "dark roast"
    assert "w:oscuro" not in glossary.entries

    # >4 gloss units is dropped completely.
    assert "w:antigua" not in glossary.entries
    assert "w:ciudad antigua" not in glossary.entries

    # Punctuation-only gloss (0 units) is skipped safely.
    assert "w:gesto" not in glossary.entries


def test_single_character_kanji_retained_via_target_min_word_length():
    """Replacing hardcoded _MIN_WORD = 2 with target.min_word_length retains 1-char kanji."""
    from app.languages import EN_PROFILE, JA_PROFILE, build_pair

    en_ja = build_pair(EN_PROFILE, JA_PROFILE)
    doc = """### Article Identification & Preview

- **Article Title:** Mountain Stream

# Mountain Stream

We walked near 山 (*mountain*) and rested beside the water.

---

### POST-READING ANCHORS

**Recycled Vocabulary Box**

- **川** (*river*)
"""
    art = parse_article(doc, fallback_slug="en-ja-kanji", pair=en_ja)
    assert art is not None
    glossary = build_glossary(en_ja, [art], [])

    mountain = glossary.lookup("山", pair=en_ja)
    assert mountain is not None
    assert mountain.gloss == "mountain"

    river = glossary.lookup("川", pair=en_ja)
    assert river is not None
    assert river.gloss == "river"
    assert river.source == "vocabulary box"


def test_fold_text_ascii_fast_path_matches_unicode_nfd_reference():
    import unicodedata

    from app.languages import fold_text

    def ref_fold(text: str) -> str:
        decomposed = unicodedata.normalize("NFD", (text or "").lower())
        return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")

    samples = [
        "",
        "Hello World!",
        "simple-ascii_123",
        "atención",
        "El Niño",
        "cafe\u0301",  # decomposed NFD
        "Ёжик в тумане",
        "se vuelve / volverse",
    ]
    for sample in samples:
        assert fold_text(sample) == ref_fold(sample), sample
    assert fold_text(None) == ""  # type: ignore[arg-type]


def test_fold_text_preserves_hangul_nfc_and_kana_voicing_marks():
    import unicodedata

    from app.languages import fold_text

    # Composed Hangul syllables remain NFC and never collide with batchim variants.
    assert fold_text("가") == "가"
    assert fold_text("가족") == "가족"
    assert fold_text("가") in fold_text("가족")
    for closed in ("강", "감", "각", "간", "갈", "갑"):
        assert fold_text("가") not in fold_text(closed), closed

    assert fold_text("하") in fold_text("하다")
    for closed in ("학교", "한국", "할머니", "함께"):
        assert fold_text("하") not in fold_text(closed), closed

    # Decomposed NFD Hangul input recomposes to NFC.
    assert fold_text(unicodedata.normalize("NFD", "가족")) == "가족"

    # Hiragana and Katakana dakuten (U+3099) and handakuten (U+309A) are preserved.
    assert fold_text("か") == "か"
    assert fold_text("が") == "が"
    assert fold_text("がき") == "がき"
    assert fold_text("か") not in fold_text("が")
    assert fold_text("か") not in fold_text("がき")
    assert fold_text("が") in fold_text("がき")
    assert fold_text("は") not in fold_text("ば")
    assert fold_text("は") not in fold_text("ぱ")
    assert fold_text("カ") not in fold_text("ガ")
    assert fold_text("ハ") not in fold_text("パ")
    assert fold_text("ウ") not in fold_text("ヴ")
    # Decomposed Kana with combining voicing marks recompose to NFC.
    assert fold_text("か\u3099き") == "がき"
    assert fold_text("は\u309a") == "ぱ"

    # Mixed-script strings preserve Hangul/Kana while folding Latin and Cyrillic accents.
    assert fold_text("가족 — Atención / Café") == "가족 — atencion / cafe"
    assert fold_text("がき (Ёжик)") == "がき (ежик)"


def test_keys_for_and_vocab_deduplicate_stem_calls_and_match_stems():
    from dataclasses import replace

    from app import vocab
    from app.languages import DEFAULT_PAIR

    stem_calls = 0
    orig_stem = DEFAULT_PAIR.target.stem

    def counting_stem(word: str) -> str:
        nonlocal stem_calls
        stem_calls += 1
        return orig_stem(word)

    counted_pair = replace(
        DEFAULT_PAIR,
        target=replace(DEFAULT_PAIR.target, stemmer=counting_stem),
    )

    # Single-word entry in Glossary.keys_for calls stem once.
    stem_calls = 0
    keys = Glossary.keys_for("pintan", pair=counted_pair)
    assert keys == Glossary.keys_for("pintan", pair=DEFAULT_PAIR)
    assert stem_calls == 1, f"expected 1 stem call, got {stem_calls}"

    # Equal term/lemma entry in known_stems and known_stage_map_with_next_due stems once.
    single_deck = [{"term": "pintan", "lemma": "pintan", "stage": "young"}]
    stem_calls = 0
    stems_only = vocab.known_stems(single_deck, pair=counted_pair)
    assert stem_calls == 1, f"expected 1 stem call in known_stems, got {stem_calls}"

    stem_calls = 0
    stage_map, _ = vocab.known_stage_map_with_next_due(single_deck, pair=counted_pair)
    assert stem_calls == 1, f"expected 1 stem call in known_stage_map_with_next_due, got {stem_calls}"
    assert set(stage_map["stems"].keys()) == stems_only

    # Exact stem parity across single-word, multi-word, and accented entries.
    mixed_deck = [
        {"term": "atención", "lemma": "atención", "stage": "mature"},
        {"term": "se vuelve", "lemma": "volverse", "stage": "learning"},
        {"term": "los anales", "lemma": "anal", "stage": "young"},
        {"term": "había", "lemma": "haber", "stage": "new"},
        {"term": "pintan", "lemma": "", "stage": "new"},
    ]
    full_stage_map, _ = vocab.known_stage_map_with_next_due(mixed_deck, pair=DEFAULT_PAIR)
    assert set(full_stage_map["stems"].keys()) == vocab.known_stems(mixed_deck, pair=DEFAULT_PAIR)


def test_glossary_compact_keys_and_cached_len_invalidation():
    from app.glossary import Entry

    glossary, _ = build()
    keys = glossary.compact_keys()
    assert isinstance(keys, frozenset)
    assert keys == frozenset(glossary.compact().keys())
    initial_len = len(glossary)
    assert initial_len == len({id(e) for b in glossary.entries.values() for e in b})

    # Mutating via _add invalidates both caches accurately.
    glossary._add(Entry(term="estrellita", gloss="little star", source="your deck"))
    assert "w:estrellita" in glossary.compact_keys()
    assert len(glossary) == initial_len + 1



