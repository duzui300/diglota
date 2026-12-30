"""Unit tests for precompiled stemmer rules and last-character suffix indexing."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.languages import get_profile, list_profiles
from app.languages.stemmer import (
    _extract_content_word,
    _int_rule,
    _trim_punct,
    apply_compiled_stem_rules,
    apply_stem_rules,
)
from app.languages.stemmer_compiler import (
    CompiledStemRules,
    build_suffix_family_index,
    compile_stem_rules,
    match_suffix_families,
)
from app.languages.types import LanguageProfile


def _cyclomatic_complexity(node: ast.AST) -> int:
    cc = 1
    for child in ast.walk(node):
        if isinstance(
            child, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.AsyncWith, ast.IfExp)
        ):
            cc += 1
        elif isinstance(child, ast.BoolOp):
            cc += len(child.values) - 1
        elif isinstance(child, ast.comprehension):
            cc += 1 + len(child.ifs)
    return cc


def _linear_matched_suffix_families(
    word: str,
    folded_families: tuple[tuple[str, ...], ...],
    min_stem_length: int,
) -> frozenset[int]:
    best_len = 0
    matched: set[int] = set()
    for idx, family in enumerate(folded_families):
        fam_len = max(
            (
                len(variant)
                for variant in family
                if word.endswith(variant) and len(word) - len(variant) >= min_stem_length
            ),
            default=0,
        )
        if fam_len > best_len:
            best_len = fam_len
            matched = {idx}
        elif fam_len == best_len and fam_len > 0:
            matched.add(idx)
    return frozenset(matched)


def test_compiled_profile_stem_matches_apply_stem_rules_across_all_profiles() -> None:
    """Every registered profile's precompiled stem() matches apply_stem_rules() 100%."""
    samples_by_code: dict[str, list[str]] = {
        "en": ["", "   ", "running", "studies", "happily", "children", "went", "don't", "(beautiful!)", "a/b"],
        "es": ["hablando", "comieron", "estábamos", "dámelo", "árboles", "fue", "naciones", "¡felicidades!", "corazón"],
        "fr": ["l'homme", "d'aujourd'hui", "parlaient", "allons", "chevaux", "être", "qu'est-ce", "«bonjour»"],
        "de": ["gegangen", "aufgemacht", "abzuschließen", "Häuser", "Straße", "gesprochen", "Bücher", "wunderschön"],
        "it": ["l'acqua", "parlavano", "andarono", "andiamoci", "dammelo", "città", "uomini", "bellissimo"],
        "pt": ["falando", "comíamos", "dão-se", "d'água", "corações", "melhores", "fizeram", "informação"],
        "ru": ["говорили", "читаешь", "дома́", "люди", "дети", "красивый", "книгами", "молодёжь"],
        "ja": ["書きます", "書かない", "書かれる", "食べませんでした", "泳ぎます", "「美しい」", "カタカナ", "が"],
        "ko": ["학교에서", "집에서", "먹었어요", "됐어요", "갑니다", "했습니다", "사람들은", "보다", "책이"],
        "zh": ["孩子们", "看着", "走了", "好的", "「学习」", "中国"],
        "ar": ["الكتاب", "والكتاب", "بالمدرسة", "يَكْتُبُونَ", "مَكْتُوبٌ", "كِتَابًا", "المدرسة", "في"],
    }

    for profile in list_profiles():
        assert isinstance(profile._compiled_stem_rules, CompiledStemRules)
        words = samples_by_code.get(profile.code, ["test", "testing", ""])
        for word in words:
            compiled_out = profile.stem(word)
            direct_out = apply_stem_rules(word, profile.stem_rules, profile)
            assert compiled_out == direct_out, (
                f"[{profile.code}] profile.stem({word!r})={compiled_out!r} != apply_stem_rules={direct_out!r}"
            )


def test_last_char_bucket_preserves_original_first_match_order() -> None:
    """Suffix buckets preserve list order rather than sorting by length."""
    profile = LanguageProfile(
        code="xord",
        name="Order Test",
        native_name="Order Test",
        script="latin",
        min_stem_length=3,
        stem_rules={
            "min_stem": 3,
            "min_word_len_for_suffix": 4,
            "max_len": 0,
            # Deliberately put shorter "es" before longer "iones" in same 's' bucket
            "suffixes": ["es", "iones", "s"],
            "post_suffix_replacements": [["on", "o"], ["ion", "i"]],
        },
    )
    assert profile._compiled_stem_rules.suffixes_by_last["s"] == ("es", "iones", "s")
    assert profile._compiled_stem_rules.post_suffix_replacements_by_last["n"] == (("on", "o"), ("ion", "i"))
    # "naciones" matches "es" first -> "nacion", then post_suffix_replacement "on" -> "o" => "nacio"
    assert profile.stem("naciones") == "nacio"
    assert profile.stem("naciones") == apply_stem_rules("naciones", profile.stem_rules, profile)


def test_suffix_family_index_longest_match_and_tie_breaking() -> None:
    """match_suffix_families matches linear scan including longest-match ties and min_stem_length."""
    folded_families = (
        ("ion", "cion", "acion"),
        ("cion", "siones"),
        ("on",),
        ("able", "ible"),
        ("",),
    )
    index = build_suffix_family_index(folded_families)
    # Within the 'n' bucket, variants must be ordered by descending length
    n_lengths = [vlen for _v, vlen, _idx in index["n"]]
    assert n_lengths == sorted(n_lengths, reverse=True)

    test_words = [
        "",
        "on",          # too short for min_stem_length=3
        "cion",        # len 4 - 4 = 0 < 3
        "nacion",      # matches "cion" (len 4) in BOTH family 0 and family 1 -> tie {0, 1}
        "creacion",    # matches "acion" (len 5) in family 0 only -> {0}
        "corazon",     # matches "on" (len 2) in family 2 -> {2}
        "amable",      # matches "able" (len 4) in family 3 -> {3}
        "xyz",         # no match -> empty
    ]
    for word in test_words:
        assert match_suffix_families(word, index, 3) == _linear_matched_suffix_families(word, folded_families, 3)

    # Also verify parity across all registered profiles with derived_suffix_families
    for profile in list_profiles():
        if not profile._folded_derived_suffix_families:
            continue
        probe_words = [
            f"base{variant}"
            for family in profile._folded_derived_suffix_families
            for variant in family[:2]
        ] + ["", "a", "abc", "zzzzzz"]
        for word in probe_words:
            assert profile._matched_suffix_families(word) == _linear_matched_suffix_families(
                word, profile._folded_derived_suffix_families, profile.min_stem_length
            )


def test_trim_punct_and_extract_content_word_preserve_combining_marks() -> None:
    """isalnum() fast paths keep Unicode category M combining marks intact."""
    # Arabic harakat (category Mn) at end of word
    arabic_with_haraka = "كِتَابٌ"
    assert _trim_punct(f"«{arabic_with_haraka}»") == arabic_with_haraka
    assert _trim_punct(arabic_with_haraka) == arabic_with_haraka
    assert _extract_content_word(f"({arabic_with_haraka})", "arabic") == arabic_with_haraka

    # Kana decomposed combining dakuten U+3099 (category Mn) at end of word
    kana_decomposed = "か\u3099"
    assert _trim_punct(f"「{kana_decomposed}」") == kana_decomposed
    assert _trim_punct(kana_decomposed) == kana_decomposed

    # Plain alphanumeric fast path
    assert _trim_punct("hablando") == "hablando"
    assert _extract_content_word("hablando", "latin") == "hablando"
    assert _trim_punct("") == ""
    assert _trim_punct("!!!") == ""
    assert _extract_content_word("   ", "latin") == ""


def test_ad_hoc_rules_mutation_and_edge_cases() -> None:
    """Ad-hoc rules dicts are compiled fresh without stale caching and handle malformed values."""
    ko = get_profile("ko")
    # Hangul verb_endings fallback to suffixes when verb_endings is absent
    ad_hoc_ko: dict[str, object] = {
        "suffixes": ["어요", "아요"],
        "contracted_endings": {"어요": "다"},
        "dictionary_ending": "다",
        "single_char_suffixes": ["은"],
    }
    assert apply_stem_rules("먹어요", ad_hoc_ko, ko) == "먹"
    assert apply_stem_rules("가어요", ad_hoc_ko, ko) == "가다"

    # Mutate in place: change contracted ending and add suffix
    assert isinstance(ad_hoc_ko["contracted_endings"], dict)
    ad_hoc_ko["contracted_endings"]["어요"] = "하"
    assert apply_stem_rules("가어요", ad_hoc_ko, ko) == "가하"

    # Non-mapping rules and malformed entries must not crash
    en = get_profile("en")
    compiled_none = compile_stem_rules(None, en)
    assert apply_compiled_stem_rules("running", compiled_none) == "runnin"
    assert _int_rule(None, 5) == 5

    # pre_replacements reducing a word to empty string must not crash on bucket lookup
    empty_rules: dict[str, object] = {
        "pre_replacements": [["abc", ""]],
        "suffixes": ["s"],
        "post_suffix_replacements": [["a", "b"]],
    }
    assert apply_stem_rules("abc", empty_rules, en) == ""


def test_stemmer_modules_loc_and_mccabe_complexity() -> None:
    """stemmer.py, stemmer_compiler.py, and types.py stay under 450 LOC and new/edited functions McCabe <= 12."""
    lang_dir = Path(__file__).resolve().parents[1] / "app" / "languages"
    for filename in ("stemmer.py", "stemmer_compiler.py", "types.py"):
        path = lang_dir / filename
        source = path.read_text(encoding="utf-8")
        lines = source.splitlines()
        assert len(lines) < 450, f"{filename} has {len(lines)} LOC (>= 450)"
        tree = ast.parse(source, filename=filename)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if filename == "types.py" and node.name not in ("stem", "_matched_suffix_families"):
                continue
            cc = _cyclomatic_complexity(node)
            assert cc <= 12, f"{filename}:{node.name} has McCabe CC={cc} (> 12)"
