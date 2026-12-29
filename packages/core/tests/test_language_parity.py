"""Cross-runtime Python-vs-Node parity tests for language stemming and sentence splitting."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.languages.registry import get_pair, get_profile

ROOT = Path(__file__).resolve().parents[3]
LANGUAGE_JS = ROOT / "packages" / "ui" / "static" / "js" / "lib" / "language.js"


def _require_node() -> str:
    node = shutil.which("node")
    if not node:
        pytest.skip("node executable not available on PATH")
    return node


def _run_node_parity_batch(payload: dict) -> dict:
    node = _require_node()
    script = r"""
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const input = JSON.parse(Buffer.concat(chunks).toString('utf8'));

const langUrl = pathToFileURL(path.join(process.cwd(), 'packages/ui/static/js/lib/language.js')).href;
const langMod = await import(langUrl);

const results = {};

// 1. Default fallback check BEFORE hydrating any pair.
if (input.defaultFallback) {
  results.defaultFallback = {
    stems: input.defaultFallback.words.map((w) => langMod.stemWord(w)),
    sentences: input.defaultFallback.sentences.map((s) => langMod.splitSentencePieces(s)),
  };
}

// 2. Per-pair parity checks using Python-serialized pair dicts.
results.pairs = {};
for (const entry of input.pairs || []) {
  langMod.setLanguagePair(entry.pairDict);
  results.pairs[entry.pairId] = {
    stems: entry.words.map((w) => langMod.stemWord(w)),
    sentences: entry.sentences.map((s) => langMod.splitSentencePieces(s)),
  };
}

process.stdout.write(JSON.stringify(results));
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        cwd=ROOT,
        input=json.dumps(payload, ensure_ascii=False),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert proc.returncode == 0, f"Node parity runner failed:\n{proc.stdout}\n{proc.stderr}"
    return json.loads(proc.stdout)


def test_language_profile_to_dict_serializes_abbreviations() -> None:
    en = get_profile("en").to_dict()
    es = get_profile("es").to_dict()
    fr = get_profile("fr").to_dict()
    ja = get_profile("ja").to_dict()
    ko = get_profile("ko").to_dict()
    de = get_profile("de").to_dict()
    zh = get_profile("zh").to_dict()

    assert "abbreviations" in en and "Mr" in en["abbreviations"] and "Dr" in en["abbreviations"]
    assert "abbreviations" in es and "Sr" in es["abbreviations"] and "Sra" in es["abbreviations"]
    assert "abbreviations" in fr and "Mme" in fr["abbreviations"] and "M" in fr["abbreviations"]
    assert "abbreviations" in ja and isinstance(ja["abbreviations"], list)
    assert "abbreviations" in ko and isinstance(ko["abbreviations"], list)
    assert "abbreviations" in de and "Dr" in de["abbreviations"]
    assert "abbreviations" in zh and isinstance(zh["abbreviations"], list)


def test_python_and_node_language_parity_across_multilingual_fixtures() -> None:
    fixtures: dict[str, dict[str, list[str]]] = {
        "en-es": {
            "words": [
                # Irregulars
                "tuvo",
                "hizo",
                "dijo",
                "estuvo",
                "puso",
                "pudo",
                "quiso",
                "supo",
                "vino",
                "trajo",
                "fue",
                "visto",
                "escrito",
                "abierto",
                "vuelto",
                "muerto",
                "roto",
                # Regular suffixes & tenses
                "hablando",
                "comiendo",
                "caminábamos",
                "estudiaron",
                "escribirían",
                "casas",
                # Clitics
                "levantarse",
                "diciéndolo",
                "contármelo",
                # Orthographic shifts
                "busqué",
                "llegué",
                "saqué",
                # Diphthong stem changes
                "puedo",
                "quiero",
                "vuelve",
                "piensa",
                # Multi-word phrases (content_word pre-extraction)
                "poner en marcha",
                "el corazón",
                "dar la vuelta",
                "sin embargo",
            ],
            "sentences": [
                "Dr. Smith met Sr. García in Madrid. They talked all afternoon.",
                "La Sra. López escribió p. ej. tres cartas, etc. Luego descansó.",
                "El Dr. Ruiz vive en EE. UU. desde enero. Ahora visita a la Dra. Vega.",
                "J. K. Rowling wrote a book. Readers loved it!",
                "Consulte el núm. 42, aprox. diez páginas. Gracias.",
            ],
        },
        "en-fr": {
            "words": [
                # Irregulars
                "pris",
                "fait",
                "dit",
                "vu",
                "suis",
                "était",
                "avait",
                "vécu",
                "compris",
                "appris",
                "ouvert",
                "reçu",
                # Proclitics
                "l'homme",
                "d'accord",
                "jusqu'à",
                "qu'il",
                "l’histoire",
                "n'avait",
                # Regular suffixes
                "parlaient",
                "finissons",
                "mangé",
                "chercherait",
                "chantaient",
                "grands",
                # Multi-word phrases
                "faire attention",
                "tout de suite",
                "en train de",
                "au revoir",
            ],
            "sentences": [
                "M. Dupont a rencontré Mme. Curie à Paris. Ils ont discuté.",
                "Mlle. Laurent et le Pr. Martin arrivent, cf. la note. Merci!",
                "Dr. House lives near St. Michel, env. deux kilomètres. C'est loin?",
            ],
        },
        "en-ja": {
            "words": [
                # Conjugation suffixes
                "食べませんでした",
                "読んでいます",
                "見なかった",
                "高かった",
                "書きます",
                "話していた",
                "歩いている",
                # Short endings
                "食べる",
                "飲む",
                "高い",
                "書く",
                "見る",
                # Kana-only short words (must not over-strip to 1 char)
                "みる",
                "ある",
                "する",
                # Multi-word / compound phrases
                "本を読む",
                "新しい 本",
                "日本語を勉強します",
            ],
            "sentences": [
                "東京に行った。とても楽しかった！本当に？",
                "「こんにちは。」と彼は言った。それから歩いた。",
                "Mr. Tanaka visited Kyoto. とても静かだった。また行きたい！",
            ],
        },
        "en-ko": {
            "words": [
                # Irregulars (ㄷ/ㅂ/르/ㅎ/ㅅ/-ㅂ니다)
                "걸었다",
                "들었어요",
                "들으면서",
                "마셨다",
                "추웠다",
                "추운",
                "아름다웠다",
                "아름다운",
                "갔다",
                "갑니다",
                "했다",
                "몰랐다",
                "올랐다",
                "빨간",
                "하얘요",
                "지었다",
                "지은",
                "어려웠어요",
                # Verb endings, -하다 verbs & dictionary -다
                "먹었다",
                "먹었어요",
                "바라보다",
                "이야기하다",
                "파악하다",
                "파악했다",
                "파악해요",
                "파악해서",
                "파악합니다",
                "도착합니다",
                "평범한",
                "먹다",
                "가셨다",
                "읽고",
                "읽지만",
                "견디려면",
                # Preserved 2-char noun ending in 다
                "바다",
                # Compound particles (incl. 1-char stems & stacked plural -들)
                "학교에서",
                "친구에게",
                "집에서",
                "집으로",
                "밖에서는",
                "안으로",
                "아침부터",
                "학생들이",
                "상인들은",
                "주민들에게",
                "책들",
                # Single-char particles
                "집에",
                "책이",
                "물을",
                "마을의",
                # Multi-word phrases
                "물을 마셨다",
                "한국어를 공부하다",
            ],
            "sentences": [
                "오늘 학교에서 친구를 만났다. 정말 즐거웠다!",
                "Dr. Kim visited Seoul. 날씨가 추웠다. 하지만 재미있었다!",
            ],
        },
        "es-en": {
            "words": [
                "walked",
                "walking",
                "walk",
                "studies",
                "studied",
                "study",
                "running",
                "ran",
                "run",
                "went",
                "go",
                "bought",
                "buy",
                "children",
                "child",
                "better",
                "good",
                "cities",
                "city",
                "stopped",
                "stopping",
                "stop",
                "don't",
                "it's",
                "we've",
            ],
            "sentences": [
                "Dr. Smith arrived early. She didn't rush at all!",
            ],
        },
        "fr-en": {
            "words": [
                "written",
                "writing",
                "spoke",
                "spoken",
                "happier",
                "libraries",
                "planned",
            ],
            "sentences": [
                "Mme. Dupont met Mr. Reed at 8 a.m. They walked home.",
            ],
        },
        "en-de": {
            "words": [
                "gehen",
                "gingen",
                "gegangen",
                "Haus",
                "Hauses",
                "Häuser",
                "Buch",
                "Bücher",
                "Stadt",
                "Städte",
                "Mann",
                "Männer",
                "Licht",
                "klein",
                "kleine",
                "gut",
                "besser",
                "groß",
                "gross",
                "große",
                "heiß",
                "heiss",
                "spricht",
                "geschrieben",
                "Straße",
                "Strasse",
                "wächst",
            ],
            "sentences": [
                "Dr. Weber ging langsam nach Hause. Es regnete stark!",
            ],
        },
        "en-zh": {
            "words": [
                "时间",
                "今天",
                "早茶",
                "灯笼",
                "高铁",
                "缓解",
            ],
            "sentences": [
                "今天天气很好。我们去茶馆喝早茶吧！",
            ],
        },
        "en-ru": {
            "words": [
                "новый",
                "новая",
                "синий",
                "синяя",
                "большой",
                "большая",
                "читать",
                "читаю",
                "читаешь",
                "читает",
                "читали",
                "ребёнок",
                "ребёнка",
                "дети",
                "детей",
                "хороший",
                "лучший",
            ],
            "sentences": [
                "Он читает новую книгу. Дети играют во дворе!",
            ],
        },
        "en-pt": {
            "words": [
                "coração",
                "corações",
                "pão",
                "pães",
                "animal",
                "animais",
                "papel",
                "papéis",
                "ficar",
                "fiquei",
                "falar",
                "falei",
                "dar",
                "dar-se",
                "dão-se",
                "falar-me",
                "falar-te",
                "falar-nos",
                "falá-la",
                "comê-lo",
                "água",
                "d'água",
            ],
            "sentences": [
                "Eles dão-se bem. Bebi um copo d'água com o Sr. Silva.",
            ],
        },
        "en-ar": {
            "words": [
                "كتاب",
                "الكتاب",
                "الكِتَابِ",
                "والكتاب",
                "بِالْكِتَابِ",
                "وبالكتاب",
                "إنسان",
                "الإنسان",
                "والإنسان",
                "بائع",
                "الْبَائِع",
                "الْبَائِعُون",
                "وادي",
                "الْوَادِي",
                "بارد",
                "الْبَارِد",
                "بداية",
                "البداية",
                "فناء",
                "الفناء",
                "ولد",
                "بيت",
                "فهم",
                "يوم",
                "حي",
                "الْحَي",
                "بِالْحَي",
                "أب",
                "الأب",
                "يد",
                "اليد",
                "الله",
                "الذي",
                "التي",
                "الآن",
                "إلى",
                "ألف",
                "ألم",
            ],
            "sentences": [
                "قرأ الكتاب الجديد. هل فهمت الدرس؟",
            ],
        },
        "en-it": {
            "words": [
                "parlare",
                "parlarsi",
                "parlando",
                "vedere",
                "vederlo",
                "sentire",
                "sentirmi",
                "aprire",
                "aprirlo",
                "mettere",
                "mettersi",
                "l'acqua",
            ],
            "sentences": [
                "Il Dott. Rossi vuole parlargliene oggi. Possiamo vederlo domani?",
            ],
        },
    }

    en_es = get_pair("en-es")
    payload = {
        "defaultFallback": {
            "words": fixtures["en-es"]["words"],
            "sentences": fixtures["en-es"]["sentences"],
        },
        "pairs": [
            {
                "pairId": pair_id,
                "pairDict": get_pair(pair_id).to_dict(),
                "words": data["words"],
                "sentences": data["sentences"],
            }
            for pair_id, data in fixtures.items()
        ],
    }

    node_out = _run_node_parity_batch(payload)

    # Verify default fallback (without hydrating) matches Python en-es.
    py_default_stems = [en_es.target.stem(w) for w in fixtures["en-es"]["words"]]
    py_default_sentences = [en_es.split_sentences(s) for s in fixtures["en-es"]["sentences"]]
    assert node_out["defaultFallback"]["stems"] == py_default_stems
    assert node_out["defaultFallback"]["sentences"] == py_default_sentences

    # Verify every pair matches Python for both stemming and sentence splitting.
    for pair_id, data in fixtures.items():
        pair = get_pair(pair_id)
        for word, js_stem in zip(data["words"], node_out["pairs"][pair_id]["stems"], strict=True):
            py_stem = pair.target.stem(word)
            assert js_stem == py_stem, f"[{pair_id}] stem mismatch for {word!r}: JS={js_stem!r} != PY={py_stem!r}"

        for sentence, js_pieces in zip(
            data["sentences"], node_out["pairs"][pair_id]["sentences"], strict=True
        ):
            py_pieces = pair.split_sentences(sentence)
            assert js_pieces == py_pieces, (
                f"[{pair_id}] sentence split mismatch for {sentence!r}: JS={js_pieces!r} != PY={py_pieces!r}"
            )


def test_sync_extension_assets_check_handles_crlf_default_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    tools_dir = str(ROOT / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import sync_extension_assets

    fake_root = tmp_path
    fake_pair = fake_root / "packages" / "ui" / "static" / "js" / "lib" / "default-pair.js"
    fake_pair.parent.mkdir(parents=True, exist_ok=True)
    expected = sync_extension_assets.expected_default_pair_js()
    fake_pair.write_bytes(expected.replace(b"\n", b"\r\n"))

    monkeypatch.setattr(sync_extension_assets, "ROOT", fake_root)
    monkeypatch.setattr(sync_extension_assets, "DEFAULT_PAIR_JS", fake_pair)
    monkeypatch.setattr(sync_extension_assets, "SYNC_MAP", ())
    monkeypatch.setattr(sync_extension_assets, "ICON_SIZES", ())

    assert sync_extension_assets.check_assets() == []

    fake_pair.write_bytes(expected.replace(b"en-es", b"en-xx"))
    problems = sync_extension_assets.check_assets()
    assert len(problems) == 1
    assert problems[0].startswith("DRIFTED GENERATED:")


def test_python_and_node_edge_case_stemming_parity() -> None:
    """All previously diverging edge cases across es, zh, ja, and ko match 100% across Python and Node."""
    edge_cases: dict[str, list[str]] = {
        "en-es": [
            # Iterative suffix fallback (longest suffix yields < min_stem, shorter suffix succeeds)
            "iras",
            "eres",
            "aria",
            "caba",
            "cada",
            "vida",
            "lado",
            # Stripped-gated post_suffix_replacements (qu->c / gu->g only when a suffix was stripped)
            "busqu",
            "llegu",
            "busqué",
            "llegué",
            "saqué",
            "pagué",
            # Punctuation-adjacent Spanish tokens
            "casas,",
            "¿hablas?",
        ],
        "en-zh": [
            # Punctuation-adjacent Chinese words (must trim punctuation, not run JA_TOKEN_RE)
            "时间。",
            "「茶馆」",
            "（高铁）",
            "看了。",
            "人们！",
            # Aspect / plural particles & 1-char guard
            "走了",
            "看着",
            "去过",
            "朋友们",
            "了",
            # Fullwidth & ASCII loanwords (NFKC + lowercase)
            "ＡＩ",
            "App",
        ],
        "en-ja": [
            # Fullwidth & ASCII loanwords and punctuation-adjacent loanwords (NFKC + lowercase)
            "AI",
            "ＦＵＬＬ",
            "「OK」",
            "Wi-Fi",
            # Punctuation-adjacent Japanese tokens
            "「食べる」",
            "本を読む。",
            # Godan polite, negative, passive, causative, desiderative, and 6-to-8-char okurigana
            "書く",
            "書きます",
            "書かない",
            "書かれ",
            "書かれる",
            "書かれた",
            "書かせる",
            "書かせた",
            "書きたい",
            "書きませんでした",
            "話す",
            "話します",
            "話さない",
            "読む",
            "読みます",
            "読まない",
            "読んで",
            "飲む",
            "飲んでいる",
            "飲んでいて",
            "飲んでいます",
            "飲んでいました",
            "泳ぐ",
            "泳いで",
            "泳いでいる",
            "泳いでいて",
            "泳いでいます",
            "泳いでいました",
            # 〜する compound verbs
            "注目する",
            "注目します",
            "注目しない",
            "注目した",
            "注目している",
            "注目していた",
            "注目しています",
            "注目していました",
            "注目される",
            "注目された",
            "注目されて",
            "注目されます",
            "注目されない",
            "注目せず",
            "注目せば",
            # i-adjectives
            "新しい",
            "新しくて",
            "新しくない",
            "新しくなかった",
            "新しくありません",
            # Ichidan e-row & i-row verbs (plus れる/せる Ichidan roots)
            "食べる",
            "食べます",
            "食べない",
            "食べた",
            "食べませんでした",
            "起きる",
            "起きます",
            "起きない",
            "起きた",
            "忘れる",
            "忘れます",
            "忘れない",
            "忘れた",
            "見せる",
            "見せます",
            "見せた",
            # Copula and standalone で particle
            "静かです",
            "静かでした",
            "電車で行く",
            # Kana-only short-word guard
            "いる",
            "猫",
        ],
        "en-ko": [
            # Fullwidth & ASCII loanwords and punctuation-adjacent tokens (NFKC + lowercase)
            "Cafe",
            "ＫＯＲＥＡ",
            "「바다」",
            # Preserved word
            "바다",
            # Contracted honorific endings (셨다 / 셨어요 / 셨습니다)
            "가셨다",
            "가셨어요",
            "가셨습니다",
            "보셨어요",
            # Dictionary -다 & compound particles
            "먹다",
            "걷다",
            "바라보다",
            "학교에서",
            "친구에게",
        ],
    }

    payload = {
        "pairs": [
            {
                "pairId": pair_id,
                "pairDict": get_pair(pair_id).to_dict(),
                "words": words,
                "sentences": [],
            }
            for pair_id, words in edge_cases.items()
        ],
    }
    node_out = _run_node_parity_batch(payload)

    for pair_id, words in edge_cases.items():
        pair = get_pair(pair_id)
        for word, js_stem in zip(words, node_out["pairs"][pair_id]["stems"], strict=True):
            py_stem = pair.target.stem(word)
            assert js_stem == py_stem, (
                f"[{pair_id}] edge-case stem mismatch for {word!r}: JS={js_stem!r} != PY={py_stem!r}"
            )

    # Spot-check expected canonical outcomes for key edge cases.
    assert get_profile("es").stem("vida") == "vid"
    assert get_profile("es").stem("busqu") == "busqu"
    assert get_profile("es").stem("busqué") == "busc"
    assert get_profile("zh").stem("时间。") == "时间"
    assert get_profile("zh").stem("看了。") == "看"
    assert get_profile("zh").stem("ＡＩ") == "ai"
    assert get_profile("ja").stem("ＦＵＬＬ") == "full"
    assert get_profile("ja").stem("「OK」") == "ok"
    assert get_profile("ko").stem("Cafe") == "cafe"
    assert get_profile("ko").stem("바다") == "바다"
    assert get_profile("ko").stem("가셨습니다") == "가시"


def test_declarative_only_profile_python_and_node_parity() -> None:
    """A synthetic declarative-only LanguageProfile (stemmer=None) matches Node 100%."""
    from app.languages.types import LanguageProfile

    synth = LanguageProfile(
        code="xx",
        name="Synthetic",
        native_name="Synthetic",
        script="latin",
        min_stem_length=3,
        stemmer=None,
        stem_rules={
            "normalize": "fold",
            "pre_replacements": [["ß", "ss"]],
            "preserve_words": ["stasis"],
            "strip_proclitics": ["d'"],
            "pre_suffixes": ["ment"],
            "pre_suffix_min_len": 7,
            "irregulars": {"went": "go"},
            "suffixes": ["ations", "ing", "ed", "s"],
            "post_suffix_replacements": [["qu", "c"]],
            "replacements": [["ae", "e"]],
            "min_stem": 3,
            "max_len": 0,
        },
    )

    words = [
        "stasis",        # preserve_words
        "d'went",        # proclitic + irregular
        "rapidement",    # pre_suffixes
        "attaquing",     # suffix + post_suffix_replacements
        "caesarations",  # suffix + replacements
        "großs",         # pre_replacements + suffix
    ]
    pair_dict = {
        "id": "en-xx",
        "base": get_profile("en").to_dict(),
        "target": synth.to_dict(),
    }
    node_out = _run_node_parity_batch(
        {"pairs": [{"pairId": "en-xx", "pairDict": pair_dict, "words": words, "sentences": []}]}
    )
    py_stems = [synth.stem(w) for w in words]
    js_stems = node_out["pairs"]["en-xx"]["stems"]
    assert js_stems == py_stems == ["stasis", "go", "rapide", "attac", "cesar", "gross"]


def test_builtin_profiles_use_declarative_stemmer_and_explicit_ko_schema() -> None:
    """All 11 built-in profiles set stemmer=None and Korean uses explicit structured stem_rules."""
    from app.api.schemas.common import StemRulesInfo
    from app.languages.profiles import BUILTIN_PROFILES

    assert len(BUILTIN_PROFILES) == 11
    for profile in BUILTIN_PROFILES:
        assert profile.stemmer is None, f"Expected {profile.code} profile to set stemmer=None"
        assert profile.stem_rules, f"Expected {profile.code} profile to define stem_rules"

    ko_rules = get_profile("ko").stem_rules
    assert "suffixes" not in ko_rules or "다" not in ko_rules["suffixes"]
    assert isinstance(ko_rules.get("verb_endings"), list) and "었어요" in ko_rules["verb_endings"]
    assert ko_rules.get("dictionary_ending") == "다"
    assert isinstance(ko_rules.get("compound_particles"), list) and "에서" in ko_rules["compound_particles"]
    assert ko_rules.get("contracted_endings") == {"셨다": "시", "셨어요": "시", "셨습니다": "시"}
    assert "바다" in ko_rules.get("preserve_words", [])

    # Verify API response schema preserves the explicit Korean fields.
    validated = StemRulesInfo.model_validate(ko_rules).model_dump(exclude_none=True)
    assert validated["dictionary_ending"] == "다"
    assert validated["contracted_endings"] == {"셨다": "시", "셨어요": "시", "셨습니다": "시"}
    assert validated["min_compound_particle_stem"] == 1
    assert "에서" in validated["compound_particles"]
    assert "었어요" in validated["verb_endings"]

    # Verify language-stemmer.js has no hardcoded KO_CONTRACTED_ENDINGS or JA_TOKEN_RE constants,
    # and stemmer.py has no hardcoded _JA_TOKEN_RE constant.
    stemmer_js = (ROOT / "packages" / "ui" / "static" / "js" / "lib" / "language-stemmer.js").read_text(
        encoding="utf-8"
    )
    assert "KO_CONTRACTED_ENDINGS" not in stemmer_js
    assert "JA_TOKEN_RE" not in stemmer_js

    stemmer_py = (ROOT / "packages" / "core" / "app" / "languages" / "stemmer.py").read_text(
        encoding="utf-8"
    )
    assert "_JA_TOKEN_RE" not in stemmer_py

    # Verify API response schema preserves the explicit Japanese declarative fields.
    ja_rules = get_profile("ja").stem_rules
    validated_ja = StemRulesInfo.model_validate(ja_rules).model_dump(exclude_none=True)
    assert validated_ja["token_pattern"] == get_profile("ja").word_pattern
    assert validated_ja["godan_i_row"] == "いきぎしちりびみに"
    assert validated_ja["godan_a_row"] == "わかがさたらばまな"
    assert "ます" in validated_ja["godan_i_suffixes"]
    assert "ない" in validated_ja["godan_a_suffixes"]
    assert "れる" in validated_ja["godan_a_required_suffixes"]


def test_japanese_lexicon_conjugation_match_rates_and_node_parity() -> None:
    """Godan -ます/-ない and 〜する verb match rates exceed 95% on lexicons/en-ja.db with 100% JS parity."""
    import sqlite3

    ja = get_profile("ja")
    db_path = ROOT / "lexicons" / "en-ja.db"
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute("SELECT term, pos FROM entries").fetchall()
    finally:
        conn.close()

    godan_map = {
        "う": ("い", "わ"),
        "く": ("き", "か"),
        "ぐ": ("ぎ", "が"),
        "す": ("し", "さ"),
        "つ": ("ち", "た"),
        "ぬ": ("に", "な"),
        "ぶ": ("び", "ば"),
        "む": ("み", "ま"),
    }
    godan_verbs = [
        term
        for term, pos in rows
        if pos == "verb" and term and term[-1] in godan_map and term != "います"
    ]
    assert len(godan_verbs) >= 50

    masu_matches = sum(
        1
        for verb in godan_verbs
        if ja.stem(verb[:-1] + godan_map[verb[-1]][0] + "ます") == ja.stem(verb)
    )
    nai_matches = sum(
        1
        for verb in godan_verbs
        if ja.stem(verb[:-1] + godan_map[verb[-1]][1] + "ない") == ja.stem(verb)
    )
    assert masu_matches / len(godan_verbs) > 0.95
    assert nai_matches / len(godan_verbs) > 0.95

    suru_verbs = [
        term for term, pos in rows if pos == "verb" and term.endswith("する") and term != "する"
    ]
    assert len(suru_verbs) >= 20
    suru_matches = sum(
        1
        for verb in suru_verbs
        if len(
            {
                ja.stem(verb),
                ja.stem(verb[:-2] + "します"),
                ja.stem(verb[:-2] + "しない"),
                ja.stem(verb[:-2] + "した"),
            }
        )
        == 1
    )
    assert suru_matches / len(suru_verbs) > 0.95

    # Verify all key conjugation invariants match identically in Python and Node.
    canonical_groups = [
        ("書く", ["書きます", "書かない", "書かれる", "書かれた", "書かせる", "書かせた", "書きませんでした"]),
        ("話す", ["話します", "話さない", "話した", "話している"]),
        ("読む", ["読みます", "読まない", "読んで"]),
        ("飲む", ["飲みます", "飲まない", "飲んでいる", "飲んでいて", "飲んでいます", "飲んでいました"]),
        ("泳ぐ", ["泳ぎます", "泳がない", "泳いで", "泳いでいる", "泳いでいて", "泳いでいます", "泳いでいました"]),
        ("注目する", ["注目します", "注目しない", "注目した", "注目している", "注目される", "注目せず", "注目せば"]),
        ("新しい", ["新しくて", "新しくない", "新しくなかった", "新しくありません"]),
        ("食べる", ["食べます", "食べない", "食べた", "食べませんでした"]),
        ("起きる", ["起きます", "起きない", "起きた"]),
        ("静か", ["静かです", "静かでした", "静かだった"]),
    ]
    all_words = [w for base, forms in canonical_groups for w in (base, *forms)]
    node_out = _run_node_parity_batch(
        {
            "pairs": [
                {
                    "pairId": "en-ja",
                    "pairDict": get_pair("en-ja").to_dict(),
                    "words": all_words,
                    "sentences": [],
                }
            ]
        }
    )
    js_by_word = dict(zip(all_words, node_out["pairs"]["en-ja"]["stems"], strict=True))
    for base, forms in canonical_groups:
        expected = ja.stem(base)
        assert js_by_word[base] == expected
        for form in forms:
            assert ja.stem(form) == expected, f"Expected {form!r} -> {expected!r}, got {ja.stem(form)!r}"
            assert js_by_word[form] == expected, f"JS mismatch for {form!r}: {js_by_word[form]!r} != {expected!r}"


def test_korean_lexicon_hada_verbs_one_char_stems_and_node_parity() -> None:
    """All single-word -하다 verbs in en-ko.db match conjugated forms and resolve, with 100% Python/JS parity."""
    import sqlite3

    from app.lexicon import LexiconManager

    ko = get_profile("ko")
    en_ko = get_pair("en-ko")
    assert ko.min_stem_length == 1
    assert ko.min_source_length == 1

    # Zero *-ko.db rows blocked by KO_PROFILE.min_stem_length.
    for db_path in sorted((ROOT / "lexicons").glob("*-ko.db")):
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            blocked = conn.execute(
                "SELECT COUNT(*) FROM entries WHERE LENGTH(stem) < ?", (ko.min_stem_length,)
            ).fetchone()[0]
        finally:
            conn.close()
        assert blocked == 0, f"{db_path.name} has {blocked} rows blocked by min_stem_length"

    db_path = ROOT / "lexicons" / "en-ko.db"
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        hada_verbs = [
            row[0]
            for row in conn.execute(
                "SELECT term FROM entries WHERE term LIKE '%하다' AND term != '하다' AND term NOT LIKE '% %'"
            ).fetchall()
        ]
    finally:
        conn.close()
    assert len(hada_verbs) >= 51

    all_words: list[str] = []
    mgr = LexiconManager(ROOT / "lexicons")
    try:
        for verb in hada_verbs:
            root = verb[:-2]
            forms = [root + "했다", root + "해요", root + "해서", root + "합니다"]
            expected = ko.stem(verb)
            assert expected == root
            all_words.append(verb)
            for form in forms:
                assert ko.stem(form) == expected, f"{form!r} stemmed to {ko.stem(form)!r} != {expected!r}"
                assert mgr.lookup(form, pair=en_ko) is not None, f"en-ko lookup missed {form!r}"
                all_words.append(form)
    finally:
        mgr.close()

    node_out = _run_node_parity_batch(
        {
            "pairs": [
                {
                    "pairId": "en-ko",
                    "pairDict": en_ko.to_dict(),
                    "words": all_words,
                    "sentences": [],
                }
            ]
        }
    )
    for word, js_stem in zip(all_words, node_out["pairs"]["en-ko"]["stems"], strict=True):
        assert js_stem == ko.stem(word), f"JS mismatch for {word!r}: {js_stem!r} != {ko.stem(word)!r}"


def test_hangul_stage_edge_cases_python_and_node_parity() -> None:
    """Hangul stage helpers preserve tier priority, coda guards, length guards, and suffixes fallback across runtimes."""
    from app.languages.types import LanguageProfile

    ko_expected: list[tuple[str, str]] = [
        # 1-char words are never stripped
        ("집", "집"),
        ("다", "다"),
        ("에", "에"),
        ("가", "가"),
        # 1-char stems before -다 strip regardless of jongseong; preserved non-verbs stay intact
        ("먹다", "먹"),
        ("걷다", "걷"),
        ("읽다", "읽"),
        ("가다", "가"),
        ("보다", "보"),
        ("자다", "자"),
        ("바다", "바다"),
        ("마다", "마다"),
        ("소다", "소다"),
        # Multi-char verb root before -다 runs before compound particle 보다
        ("바라보다", "바라보"),
        # Contracted endings without a coda restore 시; with a coda do not
        ("가셨다", "가시"),
        ("가셨어요", "가시"),
        ("가셨습니다", "가시"),
        ("보셨어요", "보시"),
        ("먹셨다", "먹"),
        ("받셨어요", "받"),
        ("읽셨습니다", "읽"),
        # 2-char words skip compound particles (len < 3)
        ("에서", "에서"),
        ("부터", "부터"),
        ("책들", "책"),
    ]

    # Synthetic Hangul profile exercising verb_endings fallback to suffixes.
    fallback_profile = LanguageProfile(
        code="ko-fallback",
        name="Korean Fallback",
        native_name="한국어",
        script="hangul",
        min_stem_length=1,
        stemmer=None,
        stem_rules={
            "normalize": "nfkc",
            "suffixes": ["었어요", "었다"],
            "single_char_suffixes": ["에"],
            "min_stem": 1,
            "max_len": 0,
        },
    )
    fallback_expected: list[tuple[str, str]] = [
        ("먹었어요", "먹"),
        ("먹었다", "먹"),
        ("집에", "집"),
        ("집", "집"),
    ]

    # Synthetic Hangul profile verifying 2-char words skip compound_particles even with min_compound_particle_stem=1.
    compound_guard_profile = LanguageProfile(
        code="ko-compound",
        name="Korean Compound Guard",
        native_name="한국어",
        script="hangul",
        min_stem_length=1,
        stemmer=None,
        stem_rules={
            "normalize": "nfkc",
            "compound_particles": ["들"],
            "min_compound_particle_stem": 1,
            "min_stem": 1,
            "max_len": 0,
        },
    )
    compound_guard_expected: list[tuple[str, str]] = [
        ("집들", "집들"),
        ("학생들", "학생"),
    ]

    base_en = get_profile("en").to_dict()
    en_ko = get_pair("en-ko")
    node_out = _run_node_parity_batch(
        {
            "pairs": [
                {
                    "pairId": "en-ko",
                    "pairDict": en_ko.to_dict(),
                    "words": [w for w, _ in ko_expected],
                    "sentences": [],
                },
                {
                    "pairId": "en-ko-fallback",
                    "pairDict": {"id": "en-ko-fallback", "base": base_en, "target": fallback_profile.to_dict()},
                    "words": [w for w, _ in fallback_expected],
                    "sentences": [],
                },
                {
                    "pairId": "en-ko-compound",
                    "pairDict": {"id": "en-ko-compound", "base": base_en, "target": compound_guard_profile.to_dict()},
                    "words": [w for w, _ in compound_guard_expected],
                    "sentences": [],
                },
            ]
        }
    )

    for pair_id, profile, cases in (
        ("en-ko", en_ko.target, ko_expected),
        ("en-ko-fallback", fallback_profile, fallback_expected),
        ("en-ko-compound", compound_guard_profile, compound_guard_expected),
    ):
        for (word, expected), js_stem in zip(cases, node_out["pairs"][pair_id]["stems"], strict=True):
            py_stem = profile.stem(word)
            assert py_stem == expected, f"[{pair_id}] PY stem mismatch for {word!r}: {py_stem!r} != {expected!r}"
            assert js_stem == expected, f"[{pair_id}] JS stem mismatch for {word!r}: {js_stem!r} != {expected!r}"


def test_ru_pt_ar_it_inflection_and_tokenization_parity() -> None:
    """Russian, Portuguese, Arabic, and Italian inflection rules and PT tokenization match across Python and Node."""
    from app.api.schemas.common import StemRulesInfo

    inflection_groups: dict[str, list[tuple[str, ...]]] = {
        "en-ru": [
            ("новый", "новая", "новое", "новые", "новыи\u0306"),
            ("синий", "синяя"),
            ("большой", "большая"),
            ("хороший", "хорошая", "лучший", "лучше"),
            ("читать", "читаю", "читаешь", "читает", "читаем", "читаете", "читают", "читали"),
            ("работать", "работаю", "работает"),
            ("ребёнок", "ребёнка", "ребёнку", "дети", "детей", "детям"),
        ],
        "en-pt": [
            ("coração", "corações"),
            ("pão", "pães"),
            ("cão", "cães"),
            ("animal", "animais"),
            ("papel", "papéis"),
            ("fácil", "fáceis"),
            ("ficar", "fiquei"),
            ("falar", "falei", "falar-me", "falar-te", "falar-nos", "falá-la"),
            ("chegar", "cheguei"),
            ("comer", "comê-lo"),
            ("dar", "dar-se", "dão-se"),
            ("água", "d'água", "d’água"),
        ],
        "en-ar": [
            ("كتاب", "الكتاب", "الكِتَابِ", "والكتاب", "بالكتاب", "فالكتاب", "وبالكتاب", "بِالْكِتَابِ"),
            ("إنسان", "الإنسان", "والإنسان"),
            ("بائع", "البائع", "الْبَائِع", "الْبَائِعُون"),
            ("وادي", "الوادي", "الْوَادِي"),
            ("بارد", "البارد", "الْبَارِد"),
            ("بداية", "البداية"),
            ("فناء", "الفناء"),
            ("يوم", "اليوم"),
            ("حي", "الحي", "الْحَي", "بِالْحَي"),
            ("أب", "الأب"),
            ("يد", "اليد"),
        ],
        "en-it": [
            ("parlare", "parlarsi", "parlando"),
            ("vedere", "vederlo"),
            ("sentire", "sentirmi"),
            ("aprire", "aprirlo"),
            ("mettere", "mettersi"),
        ],
    }

    ar_exact_guards: list[tuple[str, str]] = [
        ("إنسان", "انسان"),
        ("الإنسان", "انسان"),
        ("والإنسان", "انسان"),
        ("ولد", "ولد"),
        ("بيت", "بيت"),
        ("فهم", "فهم"),
        ("يوم", "يوم"),
        ("بائع", "بايع"),
        ("الْبَائِع", "بايع"),
        ("الْبَائِعُون", "بايع"),
        ("وادي", "واد"),
        ("الْوَادِي", "واد"),
        ("بارد", "بارد"),
        ("الْبَارِد", "بارد"),
        ("بداية", "بداي"),
        ("البداية", "بداي"),
        ("حي", "حي"),
        ("الْحَي", "حي"),
        ("أب", "اب"),
        ("الأب", "اب"),
        ("يد", "يد"),
        ("اليد", "يد"),
        ("الله", "الله"),
        ("الذي", "الذي"),
        ("التي", "التي"),
        ("الآن", "الان"),
        ("إلى", "الي"),
        ("ألف", "الف"),
        ("ألم", "الم"),
    ]

    # Validate StemRulesInfo preserves every rule field for all four profiles.
    for code in ("ru", "pt", "ar", "it"):
        rules = get_profile(code).stem_rules
        validated = StemRulesInfo.model_validate(rules).model_dump(exclude_none=True)
        for key in rules:
            assert key in validated, f"StemRulesInfo dropped key {key!r} for profile {code!r}"
        if code == "ar":
            assert validated["min_proclitic_stem"] == 2

    words_by_pair: dict[str, list[str]] = {}
    for pair_id, groups in inflection_groups.items():
        words_by_pair[pair_id] = [w for group in groups for w in group]
    words_by_pair["en-ar"].extend(w for w, _ in ar_exact_guards)

    node_out = _run_node_parity_batch(
        {
            "pairs": [
                {
                    "pairId": pair_id,
                    "pairDict": get_pair(pair_id).to_dict(),
                    "words": words,
                    "sentences": [],
                }
                for pair_id, words in words_by_pair.items()
            ]
        }
    )

    for pair_id, groups in inflection_groups.items():
        profile = get_pair(pair_id).target
        js_by_word = dict(zip(words_by_pair[pair_id], node_out["pairs"][pair_id]["stems"], strict=True))
        for group in groups:
            expected = profile.stem(group[0])
            for word in group:
                py_stem = profile.stem(word)
                js_stem = js_by_word[word]
                assert py_stem == expected, f"[{pair_id}] {word!r} PY stem {py_stem!r} != {expected!r} ({group[0]!r})"
                assert js_stem == py_stem, f"[{pair_id}] {word!r} JS stem {js_stem!r} != PY {py_stem!r}"

    ar_profile = get_profile("ar")
    ar_js = dict(zip(words_by_pair["en-ar"], node_out["pairs"]["en-ar"]["stems"], strict=True))
    for word, expected in ar_exact_guards:
        assert ar_profile.stem(word) == expected, f"[en-ar] guard failed for {word!r}: {ar_profile.stem(word)!r} != {expected!r}"
        assert ar_js[word] == expected, f"[en-ar] JS guard failed for {word!r}: {ar_js[word]!r} != {expected!r}"

    # Verify Portuguese tokenization parity (hyphens and apostrophes stay intact in Python and JS).
    pt_samples = [
        "Eles dão-se bem, dar-se conta, copo d'água e d’água.",
        "falar-me falar-te falar-nos falá-la comê-lo",
    ]
    pt_pair = get_pair("en-pt")
    node = _require_node()
    tok_script = r"""
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const input = JSON.parse(Buffer.concat(chunks).toString('utf8'));

const tokUrl = pathToFileURL(path.join(process.cwd(), 'packages/ui/static/js/lib/language-tokenize.js')).href;
const tokMod = await import(tokUrl);

const out = input.samples.map((text) => ({
  tokenizeWords: tokMod.tokenizeWords(text, 'target', input.pairDict),
  splitTargetTokens: tokMod.splitTargetTokens(text, input.pairDict).filter((t) => t.isWord).map((t) => t.word),
  mixedScript: tokMod.tokenizeWords(`한글 ${text}`, 'target', input.pairDict).slice(1),
}));
process.stdout.write(JSON.stringify(out));
"""
    proc = subprocess.run(
        [node, "--input-type=module", "-e", tok_script],
        cwd=ROOT,
        input=json.dumps({"pairDict": pt_pair.to_dict(), "samples": pt_samples}, ensure_ascii=False),
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert proc.returncode == 0, f"Node PT tokenizer parity runner failed:\n{proc.stdout}\n{proc.stderr}"
    js_tok_out = json.loads(proc.stdout)

    for sample, js_res in zip(pt_samples, js_tok_out, strict=True):
        py_tokens = pt_pair.target.tokenize(sample)
        assert js_res["tokenizeWords"] == py_tokens
        assert js_res["splitTargetTokens"] == py_tokens
        assert js_res["mixedScript"] == py_tokens
    assert "dão-se" in pt_pair.target.tokenize(pt_samples[0])
    assert "dar-se" in pt_pair.target.tokenize(pt_samples[0])
    assert "d'água" in pt_pair.target.tokenize(pt_samples[0])


def test_int_rule_non_numeric_fallbacks_python_and_node_parity() -> None:
    """None/null, booleans, empty strings, and non-finite floats fall back to defaults in Python and JS."""
    from app.languages.stemmer import _int_rule
    from app.languages.types import LanguageProfile

    # Direct Python _int_rule checks including non-finite floats.
    for bad_value in (None, False, True, "", "5", float("nan"), float("inf"), float("-inf")):
        assert _int_rule(bad_value, 7) == 7
    assert _int_rule(0, 7) == 0
    assert _int_rule(4.9, 7) == 4

    invalid_values: list[object] = [None, False, True, ""]
    batch_pairs: list[dict[str, object]] = []
    expected_by_pair: dict[str, tuple[LanguageProfile, list[str], list[str]]] = {}

    for idx, bad in enumerate(invalid_values):
        latin_id = f"en-xlat{idx}"
        latin_profile = LanguageProfile(
            code=f"xlat{idx}",
            name="Synthetic Latin",
            native_name="Synthetic Latin",
            script="latin",
            min_stem_length=3,
            stemmer=None,
            stem_rules={
                "normalize": "fold",
                "strip_proclitics": ["al"],
                "min_proclitic_stem": bad,
                "pre_suffixes": ["ment"],
                "pre_suffix_min_len": bad,
                "suffixes": ["ed"],
                "single_char_suffixes": ["s"],
                "min_single_char_stem": bad,
                "min_stem": bad,
                "min_word_len_for_suffix": bad,
                "max_len": bad,
            },
        )
        latin_words = [
            "abcdefgh",  # max_len falls back to 6 -> "abcdef"
            "bed",       # min_stem falls back to 3 -> "bed" (not "b")
            "s",         # min_single_char_stem falls back to 1 -> "s" (not "")
            "ament",     # pre_suffix_min_len falls back to 7 -> "ament" (not "a")
            "alba",      # min_proclitic_stem falls back to 0 -> uses min_stem=3 -> "alba" (not "ba")
        ]
        latin_expected = ["abcdef", "bed", "s", "ament", "alba"]
        expected_by_pair[latin_id] = (latin_profile, latin_words, latin_expected)
        batch_pairs.append(
            {
                "pairId": latin_id,
                "pairDict": {
                    "id": latin_id,
                    "base": get_profile("en").to_dict(),
                    "target": latin_profile.to_dict(),
                },
                "words": latin_words,
                "sentences": [],
            }
        )

        ko_id = f"en-xko{idx}"
        ko_profile = LanguageProfile(
            code=f"xko{idx}",
            name="Synthetic Hangul",
            native_name="Synthetic Hangul",
            script="hangul",
            min_stem_length=1,
            stemmer=None,
            stem_rules={
                "compound_particles": ["에서"],
                "min_compound_particle_stem": bad,
            },
        )
        ko_words = ["집에서", "학교에서"]  # min_compound_particle_stem defaults to 2 -> "집에서", "학교"
        ko_expected = ["집에서", "학교"]
        expected_by_pair[ko_id] = (ko_profile, ko_words, ko_expected)
        batch_pairs.append(
            {
                "pairId": ko_id,
                "pairDict": {
                    "id": ko_id,
                    "base": get_profile("en").to_dict(),
                    "target": ko_profile.to_dict(),
                },
                "words": ko_words,
                "sentences": [],
            }
        )

    node_out = _run_node_parity_batch({"pairs": batch_pairs})
    for pair_id, (profile, words, expected) in expected_by_pair.items():
        py_stems = [profile.stem(w) for w in words]
        js_stems = node_out["pairs"][pair_id]["stems"]
        assert py_stems == expected, f"[{pair_id}] PY stems {py_stems!r} != {expected!r}"
        assert js_stems == py_stems, f"[{pair_id}] JS stems {js_stems!r} != PY {py_stems!r}"


def test_kana_godan_ichidan_and_mutated_rules_cache_safety() -> None:
    """Japanese godan/ichidan conjugations match across runtimes and mutated kana rules never use stale caches."""
    from app.languages.stemmer import apply_stem_rules

    ja = get_profile("ja")
    godan_and_ichidan = [
        ("書く", ["書きます", "書かない", "書かれる", "書かれた", "書かせる"]),
        ("読む", ["読みます", "読まない", "読まれる"]),
        ("話す", ["話します", "話さない", "話される"]),
        ("泳ぐ", ["泳ぎます", "泳がない"]),
        ("食べる", ["食べます", "食べない", "食べた", "食べませんでした"]),
        ("起きる", ["起きます", "起きない", "起きた"]),
    ]
    words = [w for base, forms in godan_and_ichidan for w in (base, *forms)]
    node_out = _run_node_parity_batch(
        {
            "pairs": [
                {
                    "pairId": "en-ja",
                    "pairDict": get_pair("en-ja").to_dict(),
                    "words": words,
                    "sentences": [],
                }
            ]
        }
    )
    js_by_word = dict(zip(words, node_out["pairs"]["en-ja"]["stems"], strict=True))
    for base, forms in godan_and_ichidan:
        expected = ja.stem(base)
        for form in (base, *forms):
            assert ja.stem(form) == expected, f"PY kana stem mismatch for {form!r} vs {base!r}"
            assert js_by_word[form] == expected, f"JS kana stem mismatch for {form!r} vs {base!r}"

    # Mutated and ad-hoc kana rule dicts must reflect updates immediately without stale cached sets.
    ad_hoc_rules: dict[str, object] = {
        "suffixes": ["ます", "たい", "れる"],
        "godan_i_row": "きみ",
        "godan_a_row": "かま",
        "godan_i_suffixes": ["ます"],
        "godan_a_suffixes": ["れる"],
        "godan_a_required_suffixes": ["れる"],
    }
    assert apply_stem_rules("書きます", ad_hoc_rules, ja) == "書"
    assert apply_stem_rules("書きたい", ad_hoc_rules, ja) == "書き"
    assert apply_stem_rules("書かれる", ad_hoc_rules, ja) == "書"
    assert apply_stem_rules("食べれる", ad_hoc_rules, ja) == "食べれる"

    # Mutate in-place: add "たい" to godan_i_suffixes.
    assert isinstance(ad_hoc_rules["godan_i_suffixes"], list)
    ad_hoc_rules["godan_i_suffixes"].append("たい")
    assert apply_stem_rules("書きたい", ad_hoc_rules, ja) == "書"

    # Mutate in-place: replace element at same length.
    ad_hoc_rules["godan_i_suffixes"][1] = "ない"
    assert apply_stem_rules("書きたい", ad_hoc_rules, ja) == "書き"

    # Reassign key with a new list.
    ad_hoc_rules["godan_a_required_suffixes"] = []
    assert apply_stem_rules("食べれる", ad_hoc_rules, ja) == "食べ"


def test_korean_cv_da_irregular_verbs_lexicon_and_node_parity() -> None:
    """2-syllable CV+다 verbs/adjectives strip to 1-char stems matching irregulars across Python, JS, and *-ko.db."""
    import sqlite3

    from app.lexicon import LexiconManager

    ko = get_profile("ko")
    en_ko = get_pair("en-ko")

    core_irregular_groups: list[tuple[str, str, tuple[str, ...]]] = [
        ("되다", "되", ("됐다", "됐어요", "돼요", "됩니다")),
        ("가다", "가", ("갔다", "갔어요", "가요", "갑니다")),
        ("오다", "오", ("왔다", "왔어요", "와요", "옵니다")),
        ("보다", "보", ("봤다", "봤어요", "봐요", "봅니다")),
        ("하다", "하", ("했다", "했어요", "해요", "합니다")),
        ("쓰다", "쓰", ("썼다", "썼어요", "써요", "씁니다")),
    ]
    regular_cv_da: list[tuple[str, str]] = [
        ("타다", "타"),
        ("서다", "서"),
        ("사다", "사"),
        ("주다", "주"),
        ("쉬다", "쉬"),
        ("자다", "자"),
        ("피다", "피"),
        ("크다", "크"),
        ("이다", "이"),
        ("깨다", "깨"),
        ("내다", "내"),
    ]
    preserved_non_verbs: tuple[str, ...] = ("바다", "마다", "소다")

    assert set(preserved_non_verbs).issubset(set(ko.stem_rules.get("preserve_words", [])))

    all_words: list[str] = []
    for lemma, _stem, forms in core_irregular_groups:
        all_words.append(lemma)
        all_words.extend(forms)
    all_words.extend(lemma for lemma, _stem in regular_cv_da)
    all_words.extend(preserved_non_verbs)

    node_out = _run_node_parity_batch(
        {
            "pairs": [
                {
                    "pairId": "en-ko",
                    "pairDict": en_ko.to_dict(),
                    "words": all_words,
                    "sentences": [],
                }
            ]
        }
    )
    js_by_word = dict(zip(all_words, node_out["pairs"]["en-ko"]["stems"], strict=True))

    # All 24 conjugated forms of the 6 core irregular CV+다 verbs match their dictionary headwords.
    for lemma, expected_stem, forms in core_irregular_groups:
        assert ko.stem(lemma) == expected_stem
        assert js_by_word[lemma] == expected_stem
        for form in forms:
            assert ko.stem(form) == expected_stem, f"PY mismatch for {form!r}: {ko.stem(form)!r} != {expected_stem!r}"
            assert js_by_word[form] == expected_stem, f"JS mismatch for {form!r}: {js_by_word[form]!r} != {expected_stem!r}"

    # All 11 regular CV+다 verbs and adjectives in en-ko.db strip cleanly to 1-char stems.
    for lemma, expected_stem in regular_cv_da:
        assert ko.stem(lemma) == expected_stem
        assert js_by_word[lemma] == expected_stem

    # Preserved non-verbs remain unstripped in Python and JavaScript.
    for word in preserved_non_verbs:
        assert ko.stem(word) == word
        assert js_by_word[word] == word

    # All 10 rebuilt *-ko.db databases store 1-char stems for CV+다 verbs/adjectives and preserve 바다/마다.
    ko_dbs = sorted((ROOT / "lexicons").glob("*-ko.db"))
    assert len(ko_dbs) == 10
    for db_path in ko_dbs:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            rows = conn.execute(
                "SELECT term, stem, pos FROM entries WHERE LENGTH(term) = 2 AND term LIKE '%다'"
            ).fetchall()
        finally:
            conn.close()
        cv_rows = [
            (term, stem, pos)
            for term, stem, pos in rows
            if 0xAC00 <= ord(term[0]) <= 0xD7A3 and (ord(term[0]) - 0xAC00) % 28 == 0
        ]
        assert cv_rows, f"{db_path.name} has no 2-syllable CV+다 entries"
        for term, stem, pos in cv_rows:
            if term in preserved_non_verbs:
                assert stem == term, f"{db_path.name} corrupted preserved word {term!r} -> {stem!r}"
            else:
                assert pos in ("verb", "adj"), f"{db_path.name} unexpected non-verb CV+다 entry {term!r} ({pos})"
                assert stem == term[:-1], f"{db_path.name} unstripped CV+다 entry {term!r} -> {stem!r}"

    # Verify offline PairLexicon resolves conjugated forms of all 6 core irregular verbs via 1-char stems.
    mgr = LexiconManager(ROOT / "lexicons")
    try:
        for lemma, _stem, forms in core_irregular_groups:
            for form in forms:
                entry = mgr.lookup(form, pair=en_ko)
                assert entry is not None, f"en-ko lookup missed {form!r} (expected {lemma!r})"
        for lemma, forms in (
            ("되다", ("됐다", "됐어요", "돼요", "됩니다")),
            ("오다", ("왔다", "왔어요", "와요", "옵니다")),
            ("보다", ("봤다", "봐요")),
            ("하다", ("했다", "했어요", "해요", "합니다")),
            ("쓰다", ("썼다", "썼어요", "써요", "씁니다")),
        ):
            for form in forms:
                entry = mgr.lookup(form, pair=en_ko)
                assert entry is not None and entry.lemma == lemma, (
                    f"en-ko lookup for {form!r} returned {entry.lemma if entry else None!r}, expected {lemma!r}"
                )
        bada = mgr.lookup("바다", pair=en_ko)
        assert bada is not None and bada.term == "바다"
        mada = mgr.lookup("마다", pair=en_ko)
        assert mada is not None and mada.term == "마다"
    finally:
        mgr.close()






