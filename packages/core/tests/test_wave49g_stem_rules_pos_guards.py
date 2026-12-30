"""Unit and regression tests for Wave 49G declarative stem rules and profile POS guards."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.api.schemas.common import StemRulesInfo
from app.languages import (
    AR_PROFILE,
    DE_PROFILE,
    EN_AR_PAIR,
    EN_DE_PAIR,
    EN_ES_PAIR,
    EN_FR_PAIR,
    EN_JA_PAIR,
    EN_KO_PAIR,
    EN_PROFILE,
    EN_PT_PAIR,
    ES_PROFILE,
    FR_PROFILE,
    JA_PROFILE,
    KO_PROFILE,
    PT_PROFILE,
    get_pair,
    get_profile,
)
from app.lexicon import PairLexicon, _stem_pos_compatible

ROOT = Path(__file__).resolve().parents[3]
LEXICONS_DIR = ROOT / "lexicons"


def _run_node_stems(pairs_payload: list[dict]) -> dict[str, list[str]]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available on PATH")
    script = r"""
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const input = JSON.parse(Buffer.concat(chunks).toString('utf8'));

const langUrl = pathToFileURL(path.join(process.cwd(), 'packages/ui/static/js/lib/language.js')).href;
const langMod = await import(langUrl);

const out = {};
for (const entry of input.pairs) {
  langMod.setLanguagePair(entry.pairDict);
  out[entry.pairId] = entry.words.map((w) => langMod.stemWord(w));
}
process.stdout.write(JSON.stringify(out));
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        input=json.dumps({"pairs": pairs_payload}, ensure_ascii=False),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert proc.returncode == 0, f"Node parity runner failed:\n{proc.stdout}\n{proc.stderr}"
    return json.loads(proc.stdout)


def test_stem_rules_schema_preserves_new_prefix_and_infix_fields() -> None:
    ar_validated = StemRulesInfo.model_validate(AR_PROFILE.stem_rules).model_dump(exclude_none=True)
    assert "و" in ar_validated["bare_proclitics"]
    assert ar_validated["min_bare_proclitic_stem"] == 4
    assert "ي" in ar_validated["strip_prefixes"]
    assert ar_validated["min_prefix_stem"] == 3
    assert "بدايه" in ar_validated["prefix_preserve_words"]

    de_validated = StemRulesInfo.model_validate(DE_PROFILE.stem_rules).model_dump(exclude_none=True)
    assert de_validated["strip_prefixes"] == ["ge"]
    assert de_validated["min_prefix_stem"] == 4
    assert ("auf", "ge") in de_validated["strip_infixes"]
    assert de_validated["min_infix_stem"] == 4
    assert de_validated["prefix_strip_suffixes"] == ["t"]


def test_arabic_proclitics_imperfectives_duals_and_paradigm_hit_rate() -> None:
    # Bare proclitics, imperfective prefixes, duals, and irregulars
    assert AR_PROFILE.stem("وَفِي") == "في"
    assert AR_PROFILE.stem("بِهُدُوء") == "هدوء"
    assert AR_PROFILE.stem("وبهدوء") == "هدوء"
    assert AR_PROFILE.stem("يكتب") == "كتب"
    assert AR_PROFILE.stem("تكتب") == "كتب"
    assert AR_PROFILE.stem("أكتب") == "كتب"
    assert AR_PROFILE.stem("نكتب") == "كتب"
    assert AR_PROFILE.stem("يكتبون") == "كتب"
    assert AR_PROFILE.stem("كتابان") == "كتاب"
    assert AR_PROFILE.stem("مدرستان") == "مدرس"
    assert AR_PROFILE.stem("يكون") == "كان"
    assert AR_PROFILE.stem("يقول") == "قال"

    # Paradigm lookup hit rate on en-ar.db must be >= 85%
    paradigm = [
        "وَفِي", "بِهُدُوء", "وبهدوء", "وَمِن", "وَعَلَى",
        "يكتب", "تكتب", "أكتب", "نكتب", "يكتبون",
        "يذهب", "تذهب", "أذهب", "نذهب",
        "يفتح", "تفتح", "أفتح", "نفتح",
        "كتابان", "مدرستان", "طالبان", "معلمان",
        "يكون", "تكون", "يقول", "تقول",
    ]
    lex = PairLexicon(LEXICONS_DIR / "en-ar.db")
    try:
        hits = lex.lookup_many(paradigm, pair=EN_AR_PAIR)
        matched = sum(1 for w in paradigm if f"w:{AR_PROFILE.fold(w)}" in hits)
        assert matched / len(paradigm) >= 0.85, f"Arabic paradigm hit rate {matched}/{len(paradigm)} < 85%"
        assert AR_PROFILE.fold(hits[f"w:{AR_PROFILE.fold('وَفِي')}"].term) == "في"
        assert AR_PROFILE.fold(hits[f"w:{AR_PROFILE.fold('بِهُدُوء')}"].term) == "هدوء"
        assert AR_PROFILE.fold(hits[f"w:{AR_PROFILE.fold('وبهدوء')}"].term) == "هدوء"
        assert AR_PROFILE.fold(hits[f"w:{AR_PROFILE.fold('كتابان')}"].term) == "كتاب"
        assert AR_PROFILE.fold(hits[f"w:{AR_PROFILE.fold('مدرستان')}"].term) == "مدرسة"
    finally:
        lex.close()


def test_german_past_participles_and_preservation_guards() -> None:
    assert DE_PROFILE.stem("gemacht") == DE_PROFILE.stem("machen") == "mach"
    assert DE_PROFILE.stem("gesagt") == DE_PROFILE.stem("sagen") == "sag"
    assert DE_PROFILE.stem("gearbeitet") == DE_PROFILE.stem("arbeiten") == "arbei"
    assert DE_PROFILE.stem("aufgemacht") == DE_PROFILE.stem("aufmachen") == "aufmach"
    assert DE_PROFILE.stem("verstanden") == DE_PROFILE.stem("verstehen") == "versteh"

    # Non-participle words ending in -t and Ge- nouns stay intact
    assert DE_PROFILE.stem("Licht") == "licht"
    assert DE_PROFILE.stem("Stadt") == "stadt"
    assert DE_PROFILE.stem("gut") == "gut"
    assert DE_PROFILE.stem("Gesicht") == "gesicht"

    lex = PairLexicon(LEXICONS_DIR / "en-de.db")
    try:
        participles = {
            "gemacht": "machen",
            "gesagt": "sagen",
            "gearbeitet": "arbeiten",
            "aufgemacht": "aufmachen",
            "verstanden": "verstehen",
        }
        hits = lex.lookup_many(participles.keys(), pair=EN_DE_PAIR)
        for form, expected_lemma in participles.items():
            entry = hits.get(f"w:{DE_PROFILE.fold(form)}")
            assert entry is not None, f"en-de.db missed {form!r}"
            assert entry.lemma == expected_lemma
    finally:
        lex.close()


def test_french_spanish_and_portuguese_irregulars_modals_and_plurals() -> None:
    # French irregulars & modal verb pouvoir
    assert FR_PROFILE.stem("est") == FR_PROFILE.stem("c'est") == FR_PROFILE.stem("n'est") == "etr"
    assert FR_PROFILE.stem("ai") == "avo"
    assert FR_PROFILE.stem("va") == "all"
    fr_lex = PairLexicon(LEXICONS_DIR / "en-fr.db")
    try:
        fr_hits = fr_lex.lookup_many(["est", "c'est", "n'est", "ai", "va", "peut", "peuvent"], pair=EN_FR_PAIR)
        for form in ("est", "c'est", "n'est", "ai", "va", "peut", "peuvent"):
            assert f"w:{FR_PROFILE.fold(form)}" in fr_hits, f"en-fr.db missed {form!r}"
        assert fr_hits["w:peut"].lemma == "pouvoir"
        assert fr_hits["w:peut"].pos == "verb"
        assert fr_hits["w:peuvent"].lemma == "pouvoir"
    finally:
        fr_lex.close()

    # Spanish irregulars
    assert ES_PROFILE.stem("es") == ES_PROFILE.stem("siendo") == ES_PROFILE.stem("son") == "ser"
    assert ES_PROFILE.stem("va") == ES_PROFILE.stem("van") == "ir"
    es_lex = PairLexicon(LEXICONS_DIR / "en-es.db")
    try:
        es_hits = es_lex.lookup_many(["es", "siendo", "son", "va", "van"], pair=EN_ES_PAIR)
        for form, expected in (("es", "ser"), ("siendo", "ser"), ("son", "ser"), ("va", "ir"), ("van", "ir")):
            entry = es_hits.get(f"w:{ES_PROFILE.fold(form)}")
            assert entry is not None and entry.lemma == expected
    finally:
        es_lex.close()

    # Portuguese plurals & modal verb poder
    assert _stem_pos_compatible("jornais", "jornal", "noun", PT_PROFILE) is True
    assert _stem_pos_compatible("locais", "local", "adj", PT_PROFILE) is True
    assert _stem_pos_compatible("corações", "coração", "noun", PT_PROFILE) is True
    pt_lex = PairLexicon(LEXICONS_DIR / "en-pt.db")
    try:
        pt_hits = pt_lex.lookup_many(["jornais", "locais", "corações", "pode", "podem"], pair=EN_PT_PAIR)
        assert pt_hits["w:jornais"].lemma == "jornal"
        assert pt_hits["w:locais"].lemma == "local"
        assert pt_hits["w:coracoes"].lemma == "coração"
        assert pt_hits["w:pode"].lemma == "poder"
        assert pt_hits["w:pode"].pos == "verb"
        assert pt_hits["w:podem"].lemma == "poder"
    finally:
        pt_lex.close()


def test_cross_pos_stem_collisions_blocked() -> None:
    # Direct _stem_pos_compatible checks
    assert _stem_pos_compatible("not", "note", "noun", EN_PROFILE) is False
    assert _stem_pos_compatible("not", "note down", "verb", EN_PROFILE) is False
    assert _stem_pos_compatible("onde", "onda", "noun", PT_PROFILE) is False
    assert _stem_pos_compatible("제", "제도", "noun", KO_PROFILE) is False
    assert _stem_pos_compatible("또", "또는", "conj", KO_PROFILE) is False
    assert _stem_pos_compatible("食べました", "食べ物", "noun", JA_PROFILE) is False
    assert _stem_pos_compatible("食べている", "食べ物", "noun", JA_PROFILE) is False
    assert _stem_pos_compatible("食べない", "食べ物", "noun", JA_PROFILE) is False
    assert _stem_pos_compatible("食べました", "食べる", "verb", JA_PROFILE) is True

    # End-to-end PairLexicon.lookup_many checks
    es_en = get_pair("es-en")
    with PairLexicon(LEXICONS_DIR / "es-en.db") if hasattr(PairLexicon, "__enter__") else _open_lex("es-en") as lex:
        assert "w:not" not in lex.lookup_many(["not"], pair=es_en)

    with _open_lex("en-pt") as lex:
        assert "w:onde" not in lex.lookup_many(["onde"], pair=EN_PT_PAIR)

    with _open_lex("en-ko") as lex:
        ko_hits = lex.lookup_many(["제", "또"], pair=EN_KO_PAIR)
        assert "w:제" not in ko_hits
        assert "w:또" not in ko_hits

    with _open_lex("en-ja") as lex:
        ja_hits = lex.lookup_many(["食べました", "食べている", "食べない"], pair=EN_JA_PAIR)
        for form in ("食べました", "食べている", "食べない"):
            entry = ja_hits.get(f"w:{JA_PROFILE.fold(form)}")
            assert entry is not None and entry.lemma == "食べる" and entry.pos == "verb"


class _open_lex:
    def __init__(self, pair_id: str) -> None:
        self._lex = PairLexicon(LEXICONS_DIR / f"{pair_id}.db")

    def __enter__(self) -> PairLexicon:
        return self._lex

    def __exit__(self, *_args: object) -> None:
        self._lex.close()


def test_python_and_node_parity_for_wave49g_rules() -> None:
    cases = {
        "en-ar": [
            "وَفِي", "بِهُدُوء", "وبهدوء", "يكتب", "تكتب", "أكتب", "نكتب",
            "يكتبون", "كتابان", "مدرستان", "يكون", "يقول", "إنسان", "الإنسان", "بداية",
        ],
        "en-de": [
            "gemacht", "gesagt", "gearbeitet", "aufgemacht", "verstanden",
            "Licht", "Stadt", "gut", "Gesicht", "eingekauft", "abgeholt",
        ],
        "en-fr": ["est", "c'est", "n'est", "ai", "va", "peut", "peuvent", "pouvoir"],
        "en-es": ["es", "siendo", "son", "va", "van", "ser", "ir"],
        "en-pt": ["onde", "onda", "jornais", "locais", "corações", "pode", "podem"],
        "es-en": ["not", "note", "cities", "happier"],
        "en-ko": ["제", "제도", "또", "또는", "먹었어요", "집에"],
        "en-ja": ["食べました", "食べている", "食べない", "食べる", "食べ物"],
    }
    payload = [
        {"pairId": pid, "pairDict": get_pair(pid).to_dict(), "words": words}
        for pid, words in cases.items()
    ]
    js_out = _run_node_stems(payload)
    for pid, words in cases.items():
        profile = get_profile(pid.split("-", 1)[1])
        for word, js_stem in zip(words, js_out[pid], strict=True):
            assert js_stem == profile.stem(word), f"[{pid}] {word!r}: JS={js_stem!r} != PY={profile.stem(word)!r}"
