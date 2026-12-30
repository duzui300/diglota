"""Unit tests for the segmenters package split, Han vocab injection, and declarative lexicon morphology."""

from __future__ import annotations

import ast
import logging
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
CORE = ROOT / "packages" / "core"
TOOLS = ROOT / "tools"
for p in (CORE, TOOLS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import build_lexicons  # noqa: E402

from app.config import Settings  # noqa: E402
from app.diglot import parse_spans  # noqa: E402
from app.languages import (  # noqa: E402
    DE_PROFILE,
    EN_DE_PAIR,
    EN_ES_PAIR,
    EN_FR_PAIR,
    EN_PROFILE,
    ES_PROFILE,
    FR_PROFILE,
    IT_PROFILE,
    JA_PROFILE,
    PT_PROFILE,
    ZH_PROFILE,
    LanguageProfile,
    build_pair,
    get_pair,
    set_ja_lexicons_dir,
    set_zh_lexicons_dir,
)
from app.languages import segmenters as lang_segmenters  # noqa: E402
from app.languages.morphology import (  # noqa: E402
    DEFAULT_LATIN_LEXICON_RULES,
    LexiconMorphologyRules,
    PluralRule,
)
from app.languages.segmenters import (  # noqa: E402
    CrossScriptSegmenter,
    DiglotSegmenter,
    HanOverlapSegmenter,
    HanVocabProvider,
    HanVocabSet,
    SameScriptHMMSegmenter,
    build_han_vocab_set,
    build_han_vocab_with_fallbacks,
    default_han_vocab_set,
    get_default_han_vocab_provider,
    is_pure_han_compound,
    set_default_han_vocab_provider,
    split_han_run,
    split_han_unit,
    viterbi_decode,
)
from app.lexicon import (  # noqa: E402
    LexiconManager,
    PairLexicon,
    _load_han_vocab_cached,
    _singular_candidates,
    _stem_pos_compatible,
    load_han_vocab_set,
    make_han_vocab_provider,
)
from app.runtime import App  # noqa: E402

SEGMENTERS_DIR = CORE / "app" / "languages" / "segmenters"
LEXICON_DIR = CORE / "app" / "lexicon"


def _cyclomatic_complexity(node: ast.AST) -> int:
    cc = 1
    for child in ast.walk(node):
        if isinstance(
            child,
            (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp),
        ):
            cc += 1
        elif isinstance(child, ast.BoolOp):
            cc += len(child.values) - 1
        elif isinstance(child, ast.comprehension):
            cc += 1 + len(child.ifs)
    return cc


def _create_han_db(db_path: Path, terms: list[str]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE entries (term TEXT, lemma TEXT)")
        conn.executemany("INSERT INTO entries (term, lemma) VALUES (?, ?)", [(t, t) for t in terms])
        conn.commit()


# ------------------------------------------------------------------ Segmenters package --


def test_segmenters_package_structure_exports_purity_and_complexity() -> None:
    expected_modules = {
        "__init__.py",
        "protocol.py",
        "viterbi.py",
        "same_script.py",
        "cross_script.py",
        "han_overlap.py",
    }
    actual_modules = {p.name for p in SEGMENTERS_DIR.glob("*.py")}
    assert expected_modules.issubset(actual_modules)

    for symbol in (
        "DiglotSegmenter",
        "HanVocabProvider",
        "HanVocabSet",
        "viterbi_decode",
        "SameScriptHMMSegmenter",
        "CrossScriptSegmenter",
        "HanOverlapSegmenter",
        "build_han_vocab_with_fallbacks",
        "is_pure_han_compound",
        "split_han_run",
        "split_han_unit",
    ):
        assert hasattr(lang_segmenters, symbol), f"missing export {symbol!r}"

    private_exports = [name for name in lang_segmenters.__all__ if name.startswith("_")]
    assert private_exports == [], f"segmenters/__init__.py exports private symbols: {private_exports}"

    # Verify protocol/runtime symbols are exported identically.
    assert lang_segmenters.DiglotSegmenter is DiglotSegmenter
    assert lang_segmenters.HanVocabProvider is HanVocabProvider
    assert lang_segmenters.HanVocabSet is HanVocabSet
    assert lang_segmenters.viterbi_decode is viterbi_decode
    assert lang_segmenters.SameScriptHMMSegmenter is SameScriptHMMSegmenter
    assert lang_segmenters.CrossScriptSegmenter is CrossScriptSegmenter
    assert lang_segmenters.HanOverlapSegmenter is HanOverlapSegmenter

    for py_file in sorted(SEGMENTERS_DIR.glob("*.py")):
        source = py_file.read_text(encoding="utf-8")
        assert "parents[4]" not in source, f"hardcoded parents[4] found in {py_file.name}"
        tree = ast.parse(source, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "sqlite3", f"sqlite3 imported in {py_file.name}"
            elif isinstance(node, ast.ImportFrom):
                assert node.module != "sqlite3", f"sqlite3 imported in {py_file.name}"
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cc = _cyclomatic_complexity(node)
                assert cc <= 10, f"{py_file.name}:{node.name} has CC={cc} (> 10)"


def test_cross_script_segmenter_has_no_hardcoded_cjk_or_kana_checks() -> None:
    source = (SEGMENTERS_DIR / "cross_script.py").read_text(encoding="utf-8")
    tree = ast.parse(source, filename="cross_script.py")
    string_literals = {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    assert "cjk" not in string_literals
    assert "kana" not in string_literals

    seg = CrossScriptSegmenter(
        base_code="en",
        target_code="ko",
        base_script="latin",
        target_script="hangul",
    )
    assert seg.word_score("시장") == 2.5
    assert seg.word_score("market") == -2.5
    assert seg.word_score("123") == 0.0
    assert seg.has_target_language("visit 시장 today") is True
    assert seg.has_target_language("visit market today") is False


def test_han_overlap_injected_in_memory_vocab_and_fallback() -> None:
    prev_provider = get_default_han_vocab_provider()
    try:
        set_default_han_vocab_provider(None)
        fallback = default_han_vocab_set()
        assert "喫茶店" in fallback.ja_exclusive
        assert "茶馆" in fallback.zh_exclusive

        custom_vocab = build_han_vocab_set(
            zh_words=("星际飞船",),
            ja_words=("宇宙戦艦",),
        )
        # Direct HanVocabSet and callable HanVocabProvider both work cleanly.
        assert split_han_run("星际飞船宇宙戦艦", vocab=custom_vocab) == ["星际飞船", "宇宙戦艦"]
        assert split_han_unit("「星际飞船宇宙戦艦」", vocab=lambda: custom_vocab) == [
            "「星际飞船",
            "宇宙戦艦」",
        ]

        seg = HanOverlapSegmenter(
            base_code="ja",
            target_code="zh",
            base_script="kana",
            target_script="cjk",
            zh_words=ZH_PROFILE.stopwords,
            vocab_provider=lambda: custom_vocab,
        )
        assert seg.word_score("星际飞船") == 2.0
        assert seg.word_score("宇宙戦艦") == -2.0
        assert seg.has_target_language("星际飞船") is True

        custom_pair = build_pair(JA_PROFILE, ZH_PROFILE, segmenter=seg)
        spans = parse_spans("宇宙戦艦と星际飞船。", pair=custom_pair)
        assert any(s.lang == "zh" and "星际飞船" in s.text for s in spans)
        assert any(s.lang == "ja" and "宇宙戦艦" in s.text for s in spans)
    finally:
        set_default_han_vocab_provider(prev_provider)


def test_sqlite_han_vocab_loader_logs_warnings_and_app_wires_provider(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    prev_provider = get_default_han_vocab_provider()
    _load_han_vocab_cached.cache_clear()
    lex_dir = tmp_path / "lexicons"
    _create_han_db(lex_dir / "en-zh.db", ["星际迷航"])
    _create_han_db(lex_dir / "en-ja.db", ["銀河鉄道"])
    (lex_dir / "corrupt-zh.db").write_text("not a sqlite database", encoding="utf-8")

    try:
        with caplog.at_level(logging.WARNING, logger="diglot.lexicon"):
            vocab = load_han_vocab_set(lex_dir)

        assert "星际迷航" in vocab.zh_exclusive
        assert "銀河鉄道" in vocab.ja_exclusive
        assert any("unable to load Han vocabulary" in rec.message for rec in caplog.records)

        provider = make_han_vocab_provider(lex_dir)
        assert provider() is vocab

        settings = Settings(
            corpus_dir=tmp_path / "corpus",
            data_dir=tmp_path / "data",
            lexicons_dir=lex_dir,
        )
        settings.corpus_dir.mkdir(parents=True, exist_ok=True)
        application = App(settings)
        try:
            active_provider = get_default_han_vocab_provider()
            assert active_provider is not None
            assert "星际迷航" in active_provider().zh_exclusive
            assert split_han_run("星际迷航銀河鉄道") == ["星际迷航", "銀河鉄道"]
        finally:
            application.lexicons.close()
            application.jobs.stop()
            application.store.close()
            set_zh_lexicons_dir(None)
            set_ja_lexicons_dir(None)
    finally:
        set_default_han_vocab_provider(prev_provider)
        _load_han_vocab_cached.cache_clear()


# ------------------------------------------------------------------ Lexicon morphology & parity --


def test_public_han_vocab_helpers() -> None:
    assert is_pure_han_compound("星际迷航") is True
    assert is_pure_han_compound("星") is False
    assert is_pure_han_compound("星", min_len=1) is True
    assert is_pure_han_compound("星a") is False
    assert is_pure_han_compound("") is False

    vocab = build_han_vocab_with_fallbacks(["星际飞船"], ["宇宙戦艦"])
    assert "星际飞船" in vocab.zh_exclusive
    assert "宇宙戦艦" in vocab.ja_exclusive
    assert "茶馆" in vocab.zh_exclusive
    assert "喫茶店" in vocab.ja_exclusive


def test_lexicon_has_zero_language_code_branches_low_cc_and_leaf_entry_import() -> None:
    expected_modules = {"__init__.py", "morphology.py", "han_vocab.py", "reader.py", "manager.py"}
    assert not (CORE / "app" / "lexicon.py").exists()
    lexicon_files = sorted(LEXICON_DIR.glob("*.py"))
    assert expected_modules.issubset({p.name for p in lexicon_files})

    for py_file in lexicon_files:
        source = py_file.read_text(encoding="utf-8")
        loc = len(source.splitlines())
        assert loc < 250, f"lexicon/{py_file.name} has {loc} LOC (>= 250)"
        assert "target.code" not in source, f"target.code branch found in lexicon/{py_file.name}"

        tree = ast.parse(source, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if "glossary" in node.module:
                    assert node.module == "glossary.models", (
                        f"lexicon/{py_file.name} must import from glossary.models, got {node.module!r}"
                    )
                if "segmenters" in node.module:
                    private_imports = [
                        alias.name for alias in node.names if alias.name.startswith("_")
                    ]
                    assert private_imports == [], (
                        f"lexicon/{py_file.name} imports private segmenter symbols: {private_imports}"
                    )
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                cc = _cyclomatic_complexity(node)
                assert cc < 10, f"lexicon/{py_file.name}:{node.name} has CC={cc} (>= 10)"


def test_language_profiles_define_server_side_lexicon_rules_omitted_from_to_dict() -> None:
    assert DE_PROFILE.lexicon_rules is not None
    assert ("ß", "ss") in DE_PROFILE.lexicon_rules.orthographic_replacements

    assert ES_PROFILE.lexicon_rules is not None
    assert ES_PROFILE.lexicon_rules.noun_guard is not None
    assert ES_PROFILE.lexicon_rules.verb_guard is not None
    assert any(r.suffix == "ces" and r.replacement == "z" for r in ES_PROFILE.lexicon_rules.plural_rules)

    assert FR_PROFILE.lexicon_rules is not None
    assert any(r.suffix == "aux" and r.replacement == "al" for r in FR_PROFILE.lexicon_rules.plural_rules)

    assert EN_PROFILE.lexicon_rules is not None
    assert any(r.suffix == "ies" and r.replacement == "y" for r in EN_PROFILE.lexicon_rules.plural_rules)

    assert IT_PROFILE.lexicon_rules == DEFAULT_LATIN_LEXICON_RULES
    assert PT_PROFILE.lexicon_rules is not None
    assert any(r.suffix == "oes" and r.replacement == "ao" for r in PT_PROFILE.lexicon_rules.plural_rules)
    assert any(r.suffix == "is" and r.replacement == "l" for r in PT_PROFILE.lexicon_rules.plural_rules)

    for profile in (DE_PROFILE, ES_PROFILE, FR_PROFILE, EN_PROFILE, IT_PROFILE, PT_PROFILE):
        assert "lexicon_rules" not in profile.to_dict()
        assert "lexicon_rules" not in profile.to_summary_dict()

    # Custom Latin profile with declarative rules works without touching app/lexicon/.
    custom = LanguageProfile(
        code="xx",
        name="Testian",
        native_name="Testian",
        script="latin",
        lexicon_rules=LexiconMorphologyRules(
            plural_rules=(PluralRule(suffix="ix", replacement="a"),),
            non_verb_single_char_tails="aeiou",
        ),
    )
    assert _singular_candidates("florix", custom) == [("flora", "flora")]
    assert _stem_pos_compatible("florix", "flora", "noun", custom) is True


def test_single_and_batch_lookup_parity_across_morphology_rules(tmp_path: Path) -> None:
    # 1. Bundled lexicons parity for proclitics, plurals, German ß, ES guards, FR -aux.
    mgr = LexiconManager(ROOT / "lexicons")
    try:
        pair_terms = [
            (EN_FR_PAIR, ["l'eau", "d'été", "animaux", "eaux", "lieux", "maisons"]),
            (EN_DE_PAIR, ["gross", "heiss", "Hauses", "bildet"]),
            (EN_ES_PAIR, ["luces", "voces", "libros", "trabajadores", "sala", "distingue"]),
            (get_pair("es-en"), ["cities", "stories", "books", "water"]),
        ]
        for pair, terms in pair_terms:
            batch = mgr.lookup_many(terms, pair=pair)
            for term in terms:
                single = mgr.lookup(term, pair=pair)
                key = f"w:{pair.target.fold(term)}"
                assert batch.get(key) == single, f"parity mismatch for {pair.id} {term!r}"
    finally:
        mgr.close()

    # 2. Synthetic English -ies plural parity check.
    es_en = get_pair("es-en")
    db_path = tmp_path / "es-en.db"
    build_lexicons.compile_lexicon_db(
        es_en,
        [
            ("city", "city", "noun", "ciudad", 1),
            ("story", "story", "noun", "historia", 2),
        ],
        db_path,
        source_label="test",
    )
    lex = PairLexicon(db_path)
    try:
        for word, expected_term in (("cities", "city"), ("stories", "story")):
            single = lex.lookup(word, pair=es_en)
            batch = lex.lookup_many([word], pair=es_en)
            assert single is not None and single.term == expected_term
            assert batch.get(f"w:{es_en.target.fold(word)}") == single
    finally:
        lex.close()
