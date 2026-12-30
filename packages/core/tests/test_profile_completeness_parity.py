"""Profile completeness parity tests across BUILTIN_PROFILES, lexicons, corpus, and UI presets.

Blocks any future language profile added to ``BUILTIN_PROFILES`` from shipping
without synchronized seed lexicon entries, compiled SQLite databases across all
directed pairs, curated starter corpus lessons, and native base-language starter
presets in ``packages/ui/static/js/views/library/starter-presets.js``.

Also validates Russian Cyrillic and Arabic non-Latin inflection + diacritic-tolerant
lookup matching against ``LexiconManager`` so stemmed lookups match true inflections
and do not return false-positive stems.
"""

from __future__ import annotations

import importlib.util
import re
import sqlite3
import sys
from pathlib import Path

from app import diglot
from app.config import corpus_dir
from app.languages import BUILTIN_PAIRS, BUILTIN_PROFILES, get_pair
from app.lexicon import LexiconManager

REPO_ROOT = Path(__file__).resolve().parents[3]
LEXICONS_DIR = REPO_ROOT / "lexicons"
STARTER_PRESETS_JS_PATH = (
    REPO_ROOT / "packages" / "ui" / "static" / "js" / "views" / "library" / "starter-presets.js"
)
TOOLS_DIR = REPO_ROOT / "tools"
REQUIRED_STARTER_LEVELS = frozenset({"A1", "A2", "B1"})


def _load_seed_lexicons() -> dict[str, list[tuple[str, str, str, str]]]:
    if str(TOOLS_DIR) not in sys.path:
        sys.path.insert(0, str(TOOLS_DIR))
    spec = importlib.util.spec_from_file_location(
        "lexicon_seed_data", TOOLS_DIR / "lexicon_seed_data.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["lexicon_seed_data"] = mod
    spec.loader.exec_module(mod)
    return mod.SEED_LEXICONS


def _extract_starter_preset_base_codes(js_source: str) -> set[str]:
    match = re.search(
        r"const STARTER_PRESETS_BY_BASE\s*=\s*(?:Object\.freeze\()?\{(.*?)\n\}\)?;",
        js_source,
        re.DOTALL,
    )
    assert match is not None, "STARTER_PRESETS_BY_BASE definition not found in starter-presets.js"
    body = match.group(1)
    return set(re.findall(r"^\s{2}([a-z]{2,3}):\s*\[", body, re.MULTILINE))


def test_every_builtin_profile_has_curated_pair_and_seed_lexicon() -> None:
    seed_lexicons = _load_seed_lexicons()
    builtin_pair_ids = {pair.id for pair in BUILTIN_PAIRS}

    for profile in BUILTIN_PROFILES:
        if profile.code == "en":
            continue
        pair_id = f"en-{profile.code}"
        assert pair_id in builtin_pair_ids, (
            f"Profile {profile.code!r} is missing curated pair {pair_id!r} in BUILTIN_PAIRS"
        )
        assert pair_id in seed_lexicons, (
            f"Profile {profile.code!r} is missing seed table {pair_id!r} in SEED_LEXICONS"
        )
        assert len(seed_lexicons[pair_id]) >= 500, (
            f"Seed table {pair_id!r} has only {len(seed_lexicons[pair_id])} rows (expected >= 500)"
        )


def test_every_directed_profile_pair_has_compiled_sqlite_lexicon() -> None:
    codes = [profile.code for profile in BUILTIN_PROFILES]
    expected_pairs = [f"{base}-{target}" for base in codes for target in codes if base != target]
    assert len(expected_pairs) == len(codes) * (len(codes) - 1)

    pivot_path = LEXICONS_DIR / "pivot.db"
    assert pivot_path.is_file(), f"Missing unified concept-pivot lexicon DB: {pivot_path}"
    with sqlite3.connect(str(pivot_path)) as conn:
        ver_row = conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        assert ver_row is not None and ver_row[0] == "3", (
            f"pivot.db expected schema_version=3, got {ver_row}"
        )
        for code in codes:
            count = conn.execute(f"SELECT COUNT(*) FROM terms_{code}").fetchone()[0]
            assert count >= 500, f"pivot.db terms_{code} has only {count} entries (expected >= 500)"

    mgr = LexiconManager(LEXICONS_DIR)
    try:
        for pair_id in expected_pairs:
            assert mgr.get(pair_id) is not None, f"LexiconManager could not resolve {pair_id}"
    finally:
        mgr.close()


def test_every_builtin_profile_has_native_starter_presets() -> None:
    js_source = STARTER_PRESETS_JS_PATH.read_text(encoding="utf-8")
    assert "STARTER_PRESETS_BY_BASE" not in js_source, (
        "starter-presets.js must not hardcode STARTER_PRESETS_BY_BASE"
    )
    assert "FALLBACK_STARTER_PAIR_IDS" not in js_source, (
        "starter-presets.js must not hardcode FALLBACK_STARTER_PAIR_IDS"
    )
    for profile in BUILTIN_PROFILES:
        presets = profile.starter_presets
        assert len(presets) >= 3, (
            f"Profile {profile.code!r} must define at least 3 native starter_presets"
        )
        levels = {item["level"] for item in presets}
        assert REQUIRED_STARTER_LEVELS.issubset(levels), (
            f"Profile {profile.code!r} starter_presets missing CEFR levels: "
            f"{sorted(REQUIRED_STARTER_LEVELS - levels)}"
        )


def test_every_non_english_profile_has_bidirectional_a1_to_b1_starter_corpus() -> None:
    levels_by_pair: dict[str, set[str]] = {}
    for md_path in sorted(corpus_dir().glob("*.md")):
        for article in diglot.parse_file(md_path):
            assert article.blocks, f"{md_path.name} parsed with zero content blocks"
            levels_by_pair.setdefault(article.language_pair, set()).add(article.level)

    for profile in BUILTIN_PROFILES:
        if profile.code == "en":
            continue
        for pair_id in (f"en-{profile.code}", f"{profile.code}-en"):
            levels = levels_by_pair.get(pair_id, set())
            missing_levels = sorted(REQUIRED_STARTER_LEVELS - levels)
            assert not missing_levels, (
                f"Starter corpus for {pair_id!r} is missing CEFR level(s): {missing_levels} "
                f"(found: {sorted(levels)})"
            )


def test_arabic_diacritic_tolerant_and_inflection_lookups() -> None:
    mgr = LexiconManager(LEXICONS_DIR)
    try:
        en_ar = get_pair("en-ar")
        assert en_ar is not None

        # Diacritic-tolerant lookups: vocalized (harakat/tashkeel) and unvocalized forms resolve
        vocalized_and_plain = [
            ("خُبْز", "bread"),
            ("خبز", "bread"),
            ("الْقِطَار", "train"),
            ("القطار", "train"),
            ("الْمَحَطَّة", "station"),
            ("المحطة", "station"),
            ("الشَّارِع", "street"),
            ("بِالْمِظَلَّات", "umbrella"),
            ("الْمَقْعَد", "bench"),
            ("الْبَيْت", "house"),
        ]
        for surface, expected_gloss_part in vocalized_and_plain:
            hit = mgr.lookup(surface, pair=en_ar)
            assert hit is not None, f"en-ar failed to match Arabic surface {surface!r}"
            assert expected_gloss_part in hit.gloss.lower(), (
                f"en-ar lookup {surface!r} returned unexpected gloss {hit.gloss!r} "
                f"(expected {expected_gloss_part!r})"
            )

        # Nonsense Arabic stems must not produce false-positive matches
        for bogus in ("زقفلون", "الخشبزت", "بالمقرفضون"):
            assert mgr.lookup(bogus, pair=en_ar) is None, (
                f"en-ar returned false-positive match for bogus Arabic word {bogus!r}"
            )
    finally:
        mgr.close()


def test_russian_cyrillic_inflection_lookups_and_no_false_positives() -> None:
    mgr = LexiconManager(LEXICONS_DIR)
    try:
        en_ru = get_pair("en-ru")
        assert en_ru is not None

        # True Russian Cyrillic base + inflected lookups
        inflected_cases = [
            ("хлеб", "bread"),
            ("хлеба", "bread"),
            ("станция", "station"),
            ("станцию", "station"),
            ("книга", "book"),
            ("книги", "book"),
            ("улица", "street"),
            ("улице", "street"),
            ("поезд", "train"),
            ("библиотеки", "library"),
        ]
        for surface, expected_gloss_part in inflected_cases:
            hit = mgr.lookup(surface, pair=en_ru)
            assert hit is not None, f"en-ru failed to match Russian surface {surface!r}"
            assert expected_gloss_part in hit.gloss.lower(), (
                f"en-ru lookup {surface!r} returned unexpected gloss {hit.gloss!r} "
                f"(expected {expected_gloss_part!r})"
            )

        # Nonsense Russian Cyrillic words must not produce false-positive matches
        for bogus in ("фывапролдж", "зщшгневками", "брюквозаврами"):
            assert mgr.lookup(bogus, pair=en_ru) is None, (
                f"en-ru returned false-positive match for bogus Russian word {bogus!r}"
            )
    finally:
        mgr.close()
