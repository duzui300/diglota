"""Unit and integration tests for Wave 34F content language detection."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.fetch.blocks import blocks_from_text
from app.fetch.lang_detect import (
    SUPPORTED_LANGS,
    detect_language,
    detect_language_detail,
    primary_lang_subtag,
)
from app.fetch.readability import extract_article
from app.ingest import HtmlSource, TextSource
from app.languages import get_pair
from app.library import Library
from app.services.imports import inspect_import_source

# Representative multi-sentence samples in all 11 built-in Diglota languages.
SAMPLES_11: dict[str, str] = {
    "en": (
        "Reading longer stories every morning is one of the most reliable ways to build "
        "vocabulary without feeling tired. When learners encounter familiar words in new "
        "contexts, their brains connect meaning and grammar naturally over time.\n\n"
        "Because the habit relies on curiosity rather than rote memorization, people who "
        "read for pleasure often keep going for years and notice steady progress across "
        "every chapter they finish."
    ),
    "es": (
        "Leer historias extensas cada mañana es una de las maneras más eficaces de ampliar "
        "el vocabulario sin sentir cansancio. Cuando los lectores encuentran palabras "
        "conocidas en contextos nuevos, su mente conecta el significado con naturalidad.\n\n"
        "Como este hábito depende de la curiosidad y no de la memorización mecánica, "
        "quienes leen por placer suelen continuar durante años y notar un progreso firme "
        "en cada capítulo que terminan."
    ),
    "fr": (
        "Lire de longs récits chaque matin est l'une des méthodes les plus efficaces pour "
        "enrichir son vocabulaire sans ressentir de fatigue. Lorsque les lecteurs "
        "retrouvent des mots connus dans de nouveaux contextes, leur esprit associe "
        "naturellement le sens et la grammaire.\n\n"
        "Comme cette habitude repose sur la curiosité plutôt que sur la mémorisation "
        "mécanique, ceux qui lisent pour le plaisir poursuivent souvent pendant des années "
        "et constatent des progrès constants au fil des chapitres."
    ),
    "de": (
        "Jeden Morgen längere Geschichten zu lesen ist eine der zuverlässigsten Methoden, "
        "um den Wortschatz ohne Ermüdung zu erweitern. Wenn Leser bekannte Wörter in neuen "
        "Zusammenhängen entdecken, verknüpft ihr Gehirn Bedeutung und Grammatik ganz "
        "natürlich mit der Zeit.\n\n"
        "Weil diese Gewohnheit auf Neugier statt auf mechanischem Auswendiglernen beruht, "
        "bleiben Menschen, die zum Vergnügen lesen, oft jahrelang dabei und bemerken bei "
        "jedem abgeschlossenen Kapitel stetige Fortschritte."
    ),
    "it": (
        "Leggere storie più lunghe ogni mattina è uno dei modi più affidabili per ampliare "
        "il vocabolario senza provare stanchezza. Quando i lettori incontrano parole note "
        "in contesti nuovi, la loro mente collega significato e grammatica in modo "
        "naturale nel corso del tempo.\n\n"
        "Poiché questa abitudine si basa sulla curiosità piuttosto che sulla memorizzazione "
        "meccanica, chi legge per piacere continua spesso per anni e nota progressi "
        "costanti dopo ogni capitolo completato."
    ),
    "pt": (
        "Ler histórias mais longas todas as manhãs é uma das formas mais confiáveis de "
        "ampliar o vocabulário sem sentir cansaço. Quando os leitores encontram palavras "
        "conhecidas em novos contextos, o cérebro conecta significado e gramática com "
        "naturalidade ao longo do tempo.\n\n"
        "Como esse hábito depende da curiosidade e não da memorização mecânica, as pessoas "
        "que leem por prazer costumam continuar por muitos anos e percebem um progresso "
        "constante em cada capítulo concluído."
    ),
    "ru": (
        "Чтение длинных рассказов каждое утро является одним из самых надёжных способов "
        "расширить словарный запас без усталости. Когда читатели встречают знакомые слова "
        "в новых контекстах, их мозг естественно связывает значение и грамматику.\n\n"
        "Поскольку эта привычка опирается на любопытство, а не на механическое заучивание, "
        "люди, которые читают для удовольствия, часто продолжают заниматься годами и "
        "замечают устойчивый прогресс в каждой прочитанной главе."
    ),
    "ar": (
        "تعد قراءة القصص الطويلة كل صباح واحدة من أكثر الطرق موثوقية لبناء المفردات دون "
        "الشعور بالتعب. عندما يصادف القراء كلمات مألوفة في سياقات جديدة، يربط الدماغ بين "
        "المعنى والقواعد بشكل طبيعي مع مرور الوقت.\n\n"
        "ولأن هذه العادة تعتمد على الفضول وليس على الحفظ الآلي، فإن الأشخاص الذين يقرؤون "
        "للمتعة غالباً ما يستمرون لسنوات طويلة ويلاحظون تقدماً مستمراً في كل فصل ينهونه."
    ),
    "ja": (
        "毎朝長い物語を読むことは、疲れを感じずに語彙力を伸ばす最も確実な方法の一つです。"
        "学習者が新しい文脈の中で見覚えのある言葉に出会うと、脳は意味と文法を自然に結びつけます。\n\n"
        "この習慣は機械的な暗記ではなく好奇心に基づいているため、楽しみのために読む人は何年も続けやすく、"
        "一章を読み終えるごとに着実な上達を実感できます。"
    ),
    "ko": (
        "매일 아침 긴 이야기를 읽는 것은 피로감을 느끼지 않으면서 어휘력을 넓히는 가장 믿을 만한 "
        "방법 중 하나입니다. 학습자가 새로운 문맥에서 익숙한 단어를 만나면 두뇌는 의미와 문법을 "
        "시간이 지나며 자연스럽게 연결합니다.\n\n"
        "이 습관은 단순한 암기가 아니라 호기심에 바탕을 두고 있기 때문에 즐거움을 위해 책을 읽는 "
        "사람들은 오랫동안 꾸준히 이어 가며 한 장을 끝낼 때마다 분명한 발전을 느낍니다."
    ),
    "zh": (
        "每天早晨阅读较长的故事，是在不感到疲倦的情况下积累词汇最可靠的方法之一。"
        "当学习者在新的语境中再次遇到熟悉的词语时，大脑会随着时间的推移自然地把词义和语法联系起来。\n\n"
        "由于这种习惯依靠的是好奇心而不是机械背诵，为了兴趣而阅读的人往往能够坚持很多年，"
        "并在读完每一章之后感受到稳定而持续的进步。"
    ),
}


def _wrap_html(body_text: str, *, html_attrs: str = "", head_extra: str = "") -> str:
    paras = "".join(f"<p>{p.strip()}</p>" for p in body_text.split("\n\n") if p.strip())
    return (
        f"<!doctype html><html{html_attrs}><head><title>Article</title>{head_extra}</head>"
        f"<body><article>{paras}</article></body></html>"
    )


def test_supported_langs_match_all_11_samples() -> None:
    assert set(SAMPLES_11) == SUPPORTED_LANGS
    assert len(SUPPORTED_LANGS) == 11


@pytest.mark.parametrize("expected_lang", sorted(SAMPLES_11))
def test_blocks_from_text_detects_all_11_languages(expected_lang: str) -> None:
    result = blocks_from_text(SAMPLES_11[expected_lang], min_words=20)
    assert result["lang"] == expected_lang


@pytest.mark.parametrize("expected_lang", sorted(SAMPLES_11))
def test_extract_article_detects_all_11_languages_on_tagless_html(expected_lang: str) -> None:
    html = _wrap_html(SAMPLES_11[expected_lang])
    result = extract_article(html, min_words=20)
    assert result["lang"] == expected_lang


def test_extract_article_uses_secondary_html_metadata_when_html_lang_absent() -> None:
    # og:locale with underscore normalized to BCP-47 hyphen
    og_html = _wrap_html(
        SAMPLES_11["es"],
        head_extra='<meta property="og:locale" content="es_MX">',
    )
    assert extract_article(og_html, min_words=20)["lang"] == "es-MX"

    # meta http-equiv="content-language"
    equiv_html = _wrap_html(
        SAMPLES_11["fr"],
        head_extra='<meta http-equiv="Content-Language" content="fr-CA, en">',
    )
    assert extract_article(equiv_html, min_words=20)["lang"] == "fr-CA"

    # JSON-LD inLanguage (string)
    jsonld_html = _wrap_html(
        SAMPLES_11["de"],
        head_extra=(
            '<script type="application/ld+json">'
            '{"@context":"https://schema.org","@type":"Article","inLanguage":"de-AT"}'
            "</script>"
        ),
    )
    assert extract_article(jsonld_html, min_words=20)["lang"] == "de-AT"

    # JSON-LD inLanguage (Language object)
    jsonld_obj_html = _wrap_html(
        SAMPLES_11["pt"],
        head_extra=(
            '<script type="application/ld+json">'
            '{"@context":"https://schema.org","@type":"NewsArticle",'
            '"inLanguage":{"@type":"Language","alternateName":"pt-BR"}}'
            "</script>"
        ),
    )
    assert extract_article(jsonld_obj_html, min_words=20)["lang"] == "pt-BR"

    # JSON-LD inLanguage (list) and placeholder <html lang="und"> skipped
    jsonld_list_html = _wrap_html(
        SAMPLES_11["it"],
        html_attrs=' lang="und"',
        head_extra=(
            '<script type="application/ld+json">{bad json</script>'
            '<script type="application/ld+json">'
            '{"@context":"https://schema.org","@type":"Article","inLanguage":["it-IT","en"]}'
            "</script>"
        ),
    )
    assert extract_article(jsonld_list_html, min_words=20)["lang"] == "it-IT"


def test_extract_article_preserves_valid_regional_html_lang_when_body_agrees() -> None:
    html = _wrap_html(SAMPLES_11["es"], html_attrs=' lang="es-MX"')
    result = extract_article(html, min_words=20)
    assert result["lang"] == "es-MX"


@pytest.mark.parametrize("actual_lang", ["es", "fr", "de", "it", "pt", "ru", "ar", "ja", "ko", "zh"])
def test_extract_article_overrides_contradictory_html_lang_en(actual_lang: str) -> None:
    html = _wrap_html(SAMPLES_11[actual_lang], html_attrs=' lang="en"')
    result = extract_article(html, min_words=20)
    assert result["lang"] == actual_lang


def test_extract_article_overrides_contradictory_zh_tag_on_japanese_kana_body() -> None:
    html = _wrap_html(SAMPLES_11["ja"], html_attrs=' lang="zh-CN"')
    result = extract_article(html, min_words=20)
    assert result["lang"] == "ja"


@pytest.mark.parametrize(
    "snippet",
    [
        "",
        "   \n\t  ",
        "12345 67890 !!! ???",
        "Hello world",
        "Bonjour",
        "東京",
        "こんにちは",
        "مرحبا",
        "Привет",
        # Unsupported Latin-script languages
        (
            "Het lezen van langere verhalen elke ochtend is een betrouwbare manier om "
            "nieuwe woorden te leren zonder moe te worden. Wanneer lezers bekende woorden "
            "in een nieuwe context zien, groeit hun taalgevoel vanzelf."
        ),  # Dutch
        (
            "Czytanie dłuższych opowiadań każdego ranka jest jednym z najlepszych sposobów "
            "na rozwijanie słownictwa bez zmęczenia. Gdy czytelnicy spotykają znane słowa "
            "w nowym kontekście, ich pamięć łączy znaczenie z gramatyką."
        ),  # Polish
        (
            "Her sabah uzun hikayeler okumak yorulmadan kelime dağarcığını geliştirmenin "
            "en güvenilir yollarından biridir. Okuyucular yeni bağlamlarda tanıdık "
            "kelimelerle karşılaştığında anlamı doğal biçimde kavrarlar."
        ),  # Turkish
        # Unsupported non-Latin scripts / variants
        (
            "Η ανάγνωση μεγαλύτερων ιστοριών κάθε πρωί είναι ένας από τους πιο αξιόπιστους "
            "τρόπους για να χτίσετε λεξιλόγιο χωρίς να κουράζεστε."
        ),  # Greek
        (
            "Читання довших оповідань щоранку є одним із найнадійніших способів розширити "
            "словниковий запас без втоми та покращити розуміння тексту."
        ),  # Ukrainian
        (
            "خواندن داستان‌های بلند هر صبح یکی از بهترین راه‌ها برای گسترش واژگان بدون "
            "احساس خستگی است و باعث می‌شود ذهن معنای کلمات را بهتر به خاطر بسپارد."
        ),  # Persian
        (
            "การอ่านเรื่องราวยาวๆ ทุกเช้าเป็นหนึ่งในวิธีที่น่าเชื่อถือที่สุดในการเพิ่มคลังคำศัพท์ "
            "โดยไม่รู้สึกเหนื่อยล้าและช่วยให้เข้าใจบริบทได้ดีขึ้น"
        ),  # Thai
    ],
)
def test_short_ambiguous_or_unsupported_languages_return_none(snippet: str) -> None:
    assert detect_language(snippet) is None


def test_detection_latency_is_under_5ms_per_article() -> None:
    # Build ~3,500-character realistic articles for each language and verify fast detection.
    long_articles = {lang: (text + "\n\n") * 10 for lang, text in SAMPLES_11.items()}
    # Warm up regex / bytecode caches once
    for text in long_articles.values():
        detect_language_detail(text)

    # Under parallel pytest-xdist workers or coverage instrumentation, wall-clock
    # latency reflects CPU contention and bytecode tracing overhead; use best-of-5
    # sampling and a load-aware budget while keeping the strict 5ms check standalone.
    under_load = bool(
        os.environ.get("PYTEST_XDIST_WORKER")
        or os.environ.get("COV_CORE_SOURCE")
        or sys.gettrace() is not None
    )
    budget_ms = 15.0 if under_load else 5.0

    for lang, text in long_articles.items():
        best_ms = float("inf")
        result = None
        for _ in range(5):
            t0 = time.perf_counter()
            result = detect_language_detail(text)
            best_ms = min(best_ms, (time.perf_counter() - t0) * 1000.0)
        assert result is not None and result.lang == lang
        assert best_ms < budget_ms, f"{lang} detection took {best_ms:.2f}ms (>= {budget_ms:.1f}ms)"


def test_primary_lang_subtag_helper() -> None:
    assert primary_lang_subtag("es-MX") == "es"
    assert primary_lang_subtag("pt_BR") == "pt"
    assert primary_lang_subtag("zh-Hant-TW") == "zh"
    assert primary_lang_subtag("fr-CA, en;q=0.8") == "fr"
    assert primary_lang_subtag(None) == ""
    assert primary_lang_subtag("") == ""


def test_inspect_import_source_returns_detected_lang_for_pasted_text_and_tagless_html(
    tmp_path: Path,
) -> None:
    library = Library(tmp_path / "corpus", tmp_path / "library")
    pair = get_pair("en-es")

    pasted_payload = inspect_import_source(
        TextSource(text=(SAMPLES_11["es"] + "\n\n") * 2, title_hint="Lectura"),
        library=library,
        pair=pair,
        proxy="",
        source_urls=(),
    )
    assert pasted_payload["ok"] is True
    assert pasted_payload["lang"] == "es"
    for key in ("title", "byline", "lang", "canonical_url", "source_url", "words", "paragraphs", "headings", "excerpt", "plain_text", "warnings", "dropped_citations", "duplicate"):
        assert key in pasted_payload

    fr_distinct = "\n\n".join(
        f"Chapitre {i}. {p}" for i in range(1, 3) for p in SAMPLES_11["fr"].split("\n\n")
    )
    fr_html_payload = inspect_import_source(
        HtmlSource(html=_wrap_html(fr_distinct), source_url="https://example.fr/story"),
        library=library,
        pair=pair,
        proxy="",
        source_urls=("https://example.fr/story",),
    )
    assert fr_html_payload["ok"] is True
    assert fr_html_payload["lang"] == "fr"

    ja_distinct = "\n\n".join(
        f"第{i}段落：{p}" for i in range(1, 5) for p in SAMPLES_11["ja"].split("\n\n")
    )
    ja_html_payload = inspect_import_source(
        HtmlSource(html=_wrap_html(ja_distinct), source_url="https://example.jp/story"),
        library=library,
        pair=get_pair("ja-en"),
        proxy="",
        source_urls=("https://example.jp/story",),
    )
    assert ja_html_payload["ok"] is True
    assert ja_html_payload["lang"] == "ja"


@pytest.mark.parametrize("apostrophe", ["\u2019", "\u2018", "\u02bc"])
@pytest.mark.parametrize(
    ("expected_lang", "ascii_sample"),
    [
        (
            "fr",
            (
                "L'auteur s'interroge d'abord sur l'histoire d'un ami qu'il n'oublie jamais. "
                "C'est l'heure d'observer l'horizon jusqu'au bout d'une longue route."
            ),
        ),
        (
            "fr",
            (
                "C'est vrai qu'il n'est pas facile d'expliquer l'importance d'un tel projet "
                "lorsqu'on cherche l'harmonie dans l'esprit d'une nouvelle approche."
            ),
        ),
        (
            "it",
            (
                "L'autore osserva all'inizio dell'anno l'importanza dell'arte nell'acqua "
                "chiara, mentre un'idea semplice nasce sull'orlo dell'orizzonte."
            ),
        ),
        (
            "en",
            (
                "It's clear that learners who don't rush through chapters can't miss how "
                "we're building stronger reading habits when they're curious about every story."
            ),
        ),
    ],
)
def test_typographic_apostrophes_match_ascii_detection(
    expected_lang: str,
    ascii_sample: str,
    apostrophe: str,
) -> None:
    ascii_result = detect_language_detail(ascii_sample)
    assert ascii_result is not None
    assert ascii_result.lang == expected_lang

    typographic_sample = ascii_sample.replace("'", apostrophe)
    typographic_result = detect_language_detail(typographic_sample)
    assert typographic_result == ascii_result


def test_outer_typographic_single_quotes_do_not_distort_detection() -> None:
    plain_fr = (
        "Lire de longs récits chaque matin est l'une des méthodes les plus efficaces pour "
        "enrichir son vocabulaire avec curiosité et constance."
    )
    quoted_fr = (
        "Lire de longs \u2018récits\u2019 chaque matin est l\u2019une des méthodes les plus "
        "\u2018efficaces\u2019 pour enrichir son \u2018vocabulaire\u2019 avec \u2018curiosité\u2019 et constance."
    )
    plain_result = detect_language_detail(plain_fr)
    quoted_result = detect_language_detail(quoted_fr)
    assert plain_result is not None
    assert plain_result.lang == "fr"
    assert quoted_result == plain_result

