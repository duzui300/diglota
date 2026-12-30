"""Regression tests for Wave 34A: same-script ambiguous tables and Han-overlap CJK segmentation."""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.diglot import parse_article, parse_spans
from app.languages import BUILTIN_PROFILES, SameScriptHMMSegmenter, get_pair
from app.languages.builder import (
    FR_SUFFIXES_FOR_EN,
    SAME_SCRIPT_AMBIGUOUS_WORDS,
    SAME_SCRIPT_SUFFIX_OVERRIDES,
)
from app.languages.text import fold_text

# ------------------------------------------------------------------ Part 1 --


def _article_spans(text: str, pair_id: str) -> list[tuple[str, str]]:
    pair = get_pair(pair_id)
    article = parse_article(f"# Sample\n\n{text}", fallback_slug="sample", pair=pair)
    assert article is not None
    return [(span.lang, span.text) for block in article.blocks for span in (block.spans or [])]


@pytest.mark.parametrize(
    ("pair_id", "sentence", "expected_target_clause"),
    [
        (
            "en-pt",
            "She walked to the station para ver os amigos na cidade.",
            "para ver os",
        ),
        (
            "pt-es",
            "Ele caminhava pela rua sin tener muy claro cuando llegar al nuevo lugar.",
            "sin tener muy claro cuando llegar al nuevo lugar.",
        ),
        (
            "en-it",
            "He ran down the street per non arrivare tardi come sempre.",
            "per non arrivare tardi come",
        ),
        (
            "es-it",
            "Ella caminaba despacio come tutto fosse semplice oggi.",
            "come tutto",
        ),
        (
            "fr-it",
            "Elle est partie tôt per non mancare il treno della mattina.",
            "per non mancare",
        ),
        (
            "it-pt",
            "Lui parlava piano para com os amigos no jardim.",
            "para com os",
        ),
    ],
)
def test_repro_italian_portuguese_mixed_prose_segments_target_clause(
    pair_id: str,
    sentence: str,
    expected_target_clause: str,
) -> None:
    pair = get_pair(pair_id)
    spans = _article_spans(sentence, pair_id)
    target_text = "".join(text for lang, text in spans if lang == pair.target.code)
    base_text = "".join(text for lang, text in spans if lang == pair.base.code)
    assert expected_target_clause in target_text, spans
    assert base_text.strip(), spans


@pytest.mark.parametrize(
    ("pair_id", "sentence", "expected_base_word", "expected_target_word"),
    [
        ("en-pt", "We arrived early para falar com os amigos.", "arrived", "para"),
        ("pt-en", "Nós chegamos cedo com os amigos because the train was delayed.", "chegamos", "because"),
        ("es-pt", "Ellos caminan despacio com os amigos pela cidade.", "Ellos", "com"),
        ("pt-es", "Eles caminham devagar sin tener prisa hoy.", "Eles", "sin"),
        ("en-it", "She left early per non perdere il treno.", "She", "per"),
        ("it-en", "Lei cammina piano because the morning is cold.", "Lei", "because"),
        ("es-it", "Ellos hablan despacio per non svegliare nessuno.", "Ellos", "per"),
        ("it-es", "Loro parlano piano sin mirar hacia atrás.", "Loro", "sin"),
        ("fr-it", "Nous partons tôt per non arrivare tardi.", "Nous", "per"),
        ("it-fr", "Noi partiamo presto pour voir les amis.", "Noi", "pour"),
        ("it-pt", "Noi arriviamo presto para falar com eles.", "Noi", "para"),
        ("pt-it", "Nós chegamos cedo per non perdere tempo.", "Nós", "per"),
        ("de-it", "Wir gehen früh los per non arrivare tardi.", "Wir", "per"),
        ("it-de", "Noi partiamo presto weil der Zug pünktlich ist.", "Noi", "weil"),
        ("de-pt", "Wir fahren heute los para falar com os amigos.", "Wir", "para"),
        ("pt-de", "Nós saímos cedo weil das Wetter gut ist.", "Nós", "weil"),
        ("fr-pt", "Nous partons tôt para falar com os amigos.", "Nous", "para"),
        ("pt-fr", "Nós saímos cedo pour voir les amis demain.", "Nós", "pour"),
    ],
)
def test_all_italian_and_portuguese_pairs_segment_both_directions(
    pair_id: str,
    sentence: str,
    expected_base_word: str,
    expected_target_word: str,
) -> None:
    pair = get_pair(pair_id)
    spans = _article_spans(sentence, pair_id)
    base_text = "".join(text for lang, text in spans if lang == pair.base.code)
    target_text = "".join(text for lang, text in spans if lang == pair.target.code)
    assert expected_base_word in base_text, spans
    assert expected_target_word in target_text, spans


def test_true_shared_homographs_stay_neutral() -> None:
    for pair_id, word in (
        ("en-es", "no"),
        ("en-es", "a"),
        ("en-es", "me"),
        ("en-pt", "hotel"),
        ("en-pt", "radio"),
        ("en-it", "piano"),
        ("it-pt", "se"),
    ):
        assert get_pair(pair_id).segmenter.word_score(word) == 0.0


def test_pruned_exclusive_words_absent_from_ambiguous_tables() -> None:
    forbidden = {
        ("en", "pt"): {"para", "com", "um", "uma", "em", "por", "sem"},
        ("en", "it"): {"per", "non"},
        ("es", "it"): {"per", "di", "en", "de", "tutto", "tempo", "cuando"},
        ("es", "pt"): {"sin", "muy", "cuando", "tiempo", "tempo", "cosa", "coisa"},
        ("fr", "it"): {"per", "di", "par", "en", "de"},
        ("fr", "pt"): {"pour", "par", "en", "et", "du", "un", "une"},
        ("de", "it"): {"per", "di", "ma", "so"},
        ("de", "pt"): {"em", "de", "in", "no"},
        ("it", "pt"): {"para", "com", "per", "di", "cosa", "coisa", "tutto", "tudo", "um", "uma"},
    }
    for key, words in forbidden.items():
        overlap = SAME_SCRIPT_AMBIGUOUS_WORDS[key] & words
        assert not overlap, f"{key} should not contain language-exclusive words: {sorted(overlap)}"


# Verified genuine cross-language homographs that appear in only one profile's
# hmm_words list (so they are intentionally listed in SAME_SCRIPT_AMBIGUOUS_WORDS).
_VERIFIED_CROSS_LANGUAGE_HOMOGRAPHS: dict[tuple[str, str], frozenset[str]] = {
    ("de", "en"): frozenset(
        "all art hat kind man model name plan problem real solar system text war warm wind winter".split()
    ),
    ("de", "es"): frozenset("plan real solar tu".split()),
    ("de", "fr"): frozenset("art information mal plan ton".split()),
    ("de", "it"): frozenset("solo tempo".split()),
    ("de", "pt"): frozenset(),
    ("en", "es"): frozenset("a as has no sea son".split()),
    ("en", "fr"): frozenset("as par pour son".split()),
    ("en", "it"): frozenset("data me no solo tempo".split()),
    ("en", "pt"): frozenset("data real social".split()),
    ("es", "fr"): frozenset("a bien mal par si sur".split()),
    ("es", "it"): frozenset("a casa forma me musica si te ti uno".split()),
    ("es", "pt"): frozenset("a casa dar dia dos durante ir mal no querer saber semana tarde".split()),
    ("fr", "it"): frozenset("generale me non solo te tempo".split()),
    ("fr", "pt"): frozenset("general social".split()),
    ("it", "pt"): frozenset("forma me quanto solo te".split()),
}


def test_ambiguous_word_tables_contain_no_unverified_single_language_hmm_words() -> None:
    profiles = {p.code: p for p in BUILTIN_PROFILES}
    for (a, b), ambig in SAME_SCRIPT_AMBIGUOUS_WORDS.items():
        folded_a = {fold_text(w) for w in (profiles[a].hmm_words or profiles[a].stopwords)}
        folded_b = {fold_text(w) for w in (profiles[b].hmm_words or profiles[b].stopwords)}
        allowed = _VERIFIED_CROSS_LANGUAGE_HOMOGRAPHS.get((a, b), frozenset())
        single_lang = {
            w
            for w in ambig
            if (fold_text(w) in folded_a) != (fold_text(w) in folded_b)
        }
        unexpected = single_lang - allowed
        assert not unexpected, (
            f"SAME_SCRIPT_AMBIGUOUS_WORDS[({a!r}, {b!r})] has unverified single-language "
            f"hmm_words entries: {sorted(unexpected)}"
        )


# ------------------------------------------------------------------ Part 2 --


@pytest.mark.parametrize(
    ("sentence", "expected_zh_words"),
    [
        ("今日は茶馆で热茶を飲みました。", ["茶馆", "热茶"]),
        ("朝ごはんに包子を食べました。", ["包子"]),
        ("週末に茶馆へ行きました。", ["茶馆"]),
        ("駅で朋友に会いました。", ["朋友"]),
        ("もう早饭を食べましたか。", ["早饭"]),
    ],
)
def test_unbolded_ja_zh_sentences_detect_chinese_target_spans(
    sentence: str,
    expected_zh_words: list[str],
) -> None:
    pair = get_pair("ja-zh")
    assert pair.segmenter.has_target_language(sentence) is True
    spans = parse_spans(sentence, pair=pair)
    zh_texts = [s.text for s in spans if s.lang == "zh"]
    assert zh_texts == expected_zh_words, spans


@pytest.mark.parametrize(
    ("sentence", "expected_spans"),
    [
        (
            "今天下午去喫茶店で喝杯热茶。",
            [("zh", "今天下午去"), ("ja", "喫茶店で"), ("zh", "喝杯热茶。")],
        ),
        (
            "我每天坐電車で去公司。",
            [("zh", "我每天坐"), ("ja", "電車で"), ("zh", "去公司。")],
        ),
        (
            "周末去図書館で看书。",
            [("zh", "周末去"), ("ja", "図書館で"), ("zh", "看书。")],
        ),
    ],
)
def test_unbolded_zh_ja_sentences_preserve_surrounding_chinese_clauses(
    sentence: str,
    expected_spans: list[tuple[str, str]],
) -> None:
    pair = get_pair("zh-ja")
    assert pair.segmenter.has_target_language(sentence) is True
    spans = [(s.lang, s.text) for s in parse_spans(sentence, pair=pair)]
    assert spans == expected_spans


def test_han_overlap_word_score_and_has_target_language_semantics() -> None:
    ja_zh = get_pair("ja-zh").segmenter
    zh_ja = get_pair("zh-ja").segmenter

    # Simplified Chinese words score positive on ja-zh, negative on zh-ja.
    for zh_word in ("热茶", "包子", "茶馆", "朋友", "早饭"):
        assert ja_zh.word_score(zh_word) > 1.5
        assert zh_ja.word_score(zh_word) < -1.5

    # Japanese-exclusive kanji compounds score negative on ja-zh, positive on zh-ja.
    for ja_word in ("喫茶店", "電車", "図書館"):
        assert ja_zh.word_score(ja_word) < -1.5
        assert zh_ja.word_score(ja_word) > 1.5

    # Shared Sino-Japanese words stay neutral.
    for shared in ("非常", "自己", "大家", "所以", "今日"):
        assert ja_zh.word_score(shared) == 0.0
        assert zh_ja.word_score(shared) == 0.0

    # Pure Japanese sentences do not trigger false positives for ja-zh.
    assert ja_zh.has_target_language("今日はとてもいい天気です。") is False
    assert ja_zh.has_target_language("食べました") is False
    # Pure Chinese sentences do not trigger false positives for zh-ja.
    assert zh_ja.has_target_language("今天天气很好") is False


def test_han_overlap_fallback_works_without_sqlite_lexicons(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("DIGLOT_LEXICONS", str(tmp_path / "missing-lexicons"))

    ja_zh = get_pair("ja-zh")
    ja_zh_spans = [(s.lang, s.text) for s in parse_spans("今日は茶馆で热茶を飲みました。", pair=ja_zh)]
    assert ja_zh_spans == [
        ("ja", "今日は"),
        ("zh", "茶馆"),
        ("ja", "で"),
        ("zh", "热茶"),
        ("ja", "を飲みました。"),
    ]
    assert ja_zh.segmenter.has_target_language("朝ごはんに包子を食べました。") is True

    zh_ja = get_pair("zh-ja")
    zh_ja_spans = [(s.lang, s.text) for s in parse_spans("今天下午去喫茶店で喝杯热茶。", pair=zh_ja)]
    assert zh_ja_spans == [
        ("zh", "今天下午去"),
        ("ja", "喫茶店で"),
        ("zh", "喝杯热茶。"),
    ]


# ------------------------------------------------------------------ Part 3 --


@pytest.mark.parametrize(
    ("pair_id", "word"),
    [
        ("es-it", "lentamente"),
        ("it-es", "lentamente"),
        ("es-pt", "lentamente"),
        ("pt-es", "lentamente"),
        ("it-pt", "lentamente"),
        ("pt-it", "lentamente"),
        ("es-pt", "ciudades"),
        ("pt-es", "cidades"),
        ("it-pt", "bellissimo"),
        ("pt-it", "belissimo"),
    ],
)
def test_romance_shared_suffix_words_score_neutral(pair_id: str, word: str) -> None:
    assert get_pair(pair_id).segmenter.word_score(word) == 0.0


@pytest.mark.parametrize(
    ("pair_id", "sentence"),
    [
        ("es-it", "Ella camina lentamente por la calle hoy."),
        ("it-es", "Lei cammina lentamente per la strada oggi."),
        ("es-pt", "Ella camina lentamente por las ciudades hoy."),
        ("pt-es", "Ela caminha lentamente pelas cidades hoje."),
        ("it-pt", "Il giardino era bellissimo e camminava lentamente."),
        ("pt-it", "O jardim era belissimo e caminhava lentamente."),
    ],
)
def test_romance_pure_base_sentences_with_shared_suffixes_have_no_target_language(
    pair_id: str,
    sentence: str,
) -> None:
    assert get_pair(pair_id).segmenter.has_target_language(sentence) is False


def test_same_script_segmenter_subtracts_shared_folded_suffixes_symmetrically() -> None:
    seg = SameScriptHMMSegmenter(
        base_code="it",
        target_code="pt",
        base_words=frozenset(),
        target_words=frozenset(),
        ambiguous_words=frozenset(),
        target_accents=frozenset("ãç"),
        base_accents=frozenset("ì"),
        target_suffixes=("mente", "íssimo", "ção", "avam"),
        base_suffixes=("mente", "issimo", "zione", "rebbero"),
        word_re=re.compile(r"[A-Za-zÀ-ÿ]+"),
    )
    assert seg.word_score("lentamente") == 0.0
    assert seg.word_score("bellissimo") == 0.0
    assert seg.word_score("belissimo") == 0.0
    assert seg.word_score("belíssimo") == 0.0
    assert seg.word_score("falavam") == 0.9
    assert seg.word_score("parlerebbero") == -0.9
    assert seg.word_score("coração") == 2.5


def test_language_exclusive_suffixes_and_accent_scoring_remain_intact() -> None:
    # Accent-based scoring for Portuguese belíssimo still runs before suffix scoring.
    assert get_pair("en-pt").segmenter.word_score("belíssimo") == 2.5
    assert get_pair("fr-pt").segmenter.word_score("belíssimo") == 2.5

    # Exclusive suffixes score symmetrically: +0.9 for target and -0.9 for base.
    assert get_pair("it-es").segmenter.word_score("hablaban") == 0.9
    assert get_pair("es-it").segmenter.word_score("parlerebbero") == 0.9
    assert get_pair("es-pt").segmenter.word_score("falavam") == 0.9
    assert get_pair("en-fr").segmenter.word_score("classique") == 0.9
    assert get_pair("en-fr").segmenter.word_score("parlaient") == 0.9
    assert get_pair("en-fr").segmenter.word_score("qualité") == 2.5
    assert get_pair("en-fr").segmenter.word_score("walking") == -0.9
    assert get_pair("en-fr").segmenter.word_score("through") == -0.9
    assert get_pair("en-fr").segmenter.word_score("kindness") == -0.9


def test_en_fr_and_fr_en_cognate_suffixes_score_neutral() -> None:
    assert SAME_SCRIPT_SUFFIX_OVERRIDES[("en", "fr")]["fr"] == FR_SUFFIXES_FOR_EN
    for shared in ("tion", "tions", "ment", "ments"):
        assert shared not in FR_SUFFIXES_FOR_EN

    en_fr = get_pair("en-fr").segmenter
    fr_en = get_pair("fr-en").segmenter

    for word in ("station", "stations", "direction", "tradition", "moment", "moments", "environment"):
        assert en_fr.word_score(word) == 0.0, f"en-fr scored {word!r} non-zero"
        assert fr_en.word_score(word) == 0.0, f"fr-en scored {word!r} non-zero"

    pure_en = "The station near the monument preserved the direction and tradition of the environment."
    assert en_fr.has_target_language(pure_en) is False

    mixed_en_fr = "We walked to the station pour voir les amis pendant le moment calme."
    spans = _article_spans(mixed_en_fr, "en-fr")
    base_text = "".join(text for lang, text in spans if lang == "en")
    target_text = "".join(text for lang, text in spans if lang == "fr")
    assert "station" in base_text, spans
    assert "voir les amis pendant le moment calme" in target_text, spans


def test_en_fr_lexicon_tion_and_ment_lemmas_score_neutral() -> None:
    lexicon_path = Path(__file__).resolve().parents[3] / "lexicons" / "pivot.db"
    assert lexicon_path.is_file(), f"Missing lexicon: {lexicon_path}"

    conn = sqlite3.connect(f"file:{lexicon_path}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT DISTINCT lemma FROM terms_en").fetchall()
    finally:
        conn.close()

    en_fr = get_pair("en-fr").segmenter
    tion_ment_lemmas = [
        lemma.strip()
        for (lemma,) in rows
        if lemma
        and " " not in lemma.strip()
        and lemma.strip().lower().endswith(("tion", "tions", "ment", "ments"))
    ]
    assert len(tion_ment_lemmas) >= 27
    offenders = [w for w in tion_ment_lemmas if en_fr.word_score(w) != 0.0]
    assert offenders == []


# ------------------------------------------------------------------ Part 4 --


def test_wave48f_cross_romance_homographs_score_neutral_and_stay_in_base() -> None:
    for pair_id, word in (
        ("es-pt", "dos"),
        ("pt-es", "dos"),
        ("es-pt", "semana"),
        ("es-pt", "tarde"),
        ("fr-it", "generale"),
        ("fr-it", "générale"),
        ("it-fr", "generale"),
    ):
        assert get_pair(pair_id).segmenter.word_score(word) == 0.0

    es_pt_spans = parse_spans(
        'Ella pone **um prato quente** (*un plato caliente*) con dos bollos dorados junto a la cesta.',
        pair=get_pair("es-pt"),
    )
    es_pt_target = [s.text for s in es_pt_spans if s.lang == "pt"]
    es_pt_base = "".join(s.text for s in es_pt_spans if s.lang == "es")
    assert es_pt_target == ["um prato quente "]
    assert "dos bollos dorados" in es_pt_base

    fr_it_spans = parse_spans(
        "Le rapport mentionne **la produzione locale** (*la production locale*) de manière générale. **Molti edifici** (*de nombreux bâtiments*) participent.",
        pair=get_pair("fr-it"),
    )
    fr_it_unbold_target = [s.text for s in fr_it_spans if s.lang == "it" and not s.bold and any(c.isalpha() for c in s.text)]
    fr_it_base = "".join(s.text for s in fr_it_spans if s.lang == "fr")
    assert fr_it_unbold_target == []
    assert "générale." in fr_it_base


@pytest.mark.parametrize(
    ("pair_id", "line", "expected_base_fragment"),
    [
        (
            "fr-es",
            "Le boulanger pose un plateau de **pan caliente** (*pain chaud*) sur le comptoir.",
            "Le boulanger pose un plateau de",
        ),
        (
            "es-it",
            "Ella caminaba despacio. Marco cerró **il suo ombrello nero** (*su paraguas negro*) al entrar.",
            "Marco cerró",
        ),
        (
            "de-es",
            "Am Morgen warteten **algunos viajeros tranquilos** (*einige ruhige Reisende*) am Gleis.",
            "warteten",
        ),
        (
            "pt-es",
            "Marcos guardou rapidamente **su libro en la mochila** (*o seu livro na mochila*) antes de subir.",
            "Marcos guardou rapidamente",
        ),
    ],
)
def test_wave48f_bold_target_entry_isolates_adjacent_base_words(
    pair_id: str,
    line: str,
    expected_base_fragment: str,
) -> None:
    pair = get_pair(pair_id)
    spans = parse_spans(line, pair=pair)
    base_text = "".join(s.text for s in spans if s.lang == pair.base.code)
    unbold_word_targets = [
        s.text for s in spans if s.lang == pair.target.code and not s.bold and any(c.isalpha() for c in s.text)
    ]
    assert expected_base_fragment in base_text, spans
    assert unbold_word_targets == [], spans


def test_wave48f_balanced_suffix_min_length_four_for_base_and_target() -> None:
    seg = SameScriptHMMSegmenter(
        base_code="en",
        target_code="es",
        base_words=frozenset(),
        target_words=frozenset(),
        ambiguous_words=frozenset(),
        target_accents=frozenset(),
        base_accents=frozenset(),
        target_suffixes=("ando",),
        base_suffixes=("ing",),
        word_re=re.compile(r"[A-Za-z]+"),
    )
    # 5-char words (> min_len 4) match symmetrically for both target and base.
    assert seg.word_score("dando") == 0.9
    assert seg.word_score("going") == -0.9
    # 4-char words (<= min_len 4) stay neutral.
    assert seg.word_score("ando") == 0.0
    assert seg.word_score("sing") == 0.0


def test_wave48f_segment_qa_strict_catches_leaked_neutral_base_word(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import importlib.util

    from app.diglot import spans as spans_mod

    qa_path = Path(__file__).resolve().parents[3] / "tools" / "segment_qa.py"
    spec = importlib.util.spec_from_file_location("segment_qa_wave48f", qa_path)
    assert spec is not None and spec.loader is not None
    qa = importlib.util.module_from_spec(spec)
    sys.modules["segment_qa_wave48f"] = qa
    spec.loader.exec_module(qa)

    lesson = tmp_path / "de-es-leak-fixture.md"
    lesson.write_text(
        """### Article Identification & Preview

- **Article Title:** Leak Fixture
- **Language Pair:** de-es
- **Register:** fiction
- **Level:** A1
- **Weave:** Mixed
- **Spanish:** about 40% (Gentle)

# Leak Fixture

Auf **el andén húmedo** (*dem feuchten Bahnsteig*) warteten **algunos viajeros tranquilos** (*einige ruhige Reisende*) in der Kälte.
""",
        encoding="utf-8",
    )

    # With target_enter enabled, the neutral base word 'warteten' stays in German base text.
    clean_report = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert not any("unbolded base/neutral word leaked" in e for e in clean_report.errors), clean_report.errors

    # When target_enter is suppressed, 'warteten' (neutral score 0.0) leaks into target span and --strict catches it.
    monkeypatch.setattr(spans_mod, "_target_enters", lambda units, han_overlap=False: [False] * len(units))
    leaked_report = qa.run_qa(tmp_path, strict=True, check_coverage=False)
    assert any("unbolded base/neutral word leaked" in e for e in leaked_report.errors), leaked_report.errors
