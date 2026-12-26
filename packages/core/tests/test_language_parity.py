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
                # Irregulars
                "걸었다",
                "들었어요",
                "마셨다",
                "추웠다",
                "갔다",
                "했다",
                "몰랐다",
                "어려웠어요",
                # Verb endings & dictionary -다
                "먹었다",
                "먹었어요",
                "바라보다",
                "이야기하다",
                "먹다",
                "가셨다",
                "읽고",
                "읽지만",
                # Preserved 2-char noun ending in 다
                "바다",
                # Compound particles
                "학교에서",
                "친구에게",
                "집으로",
                "아침부터",
                # Single-char particles
                "집에",
                "책이",
                "물을",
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

