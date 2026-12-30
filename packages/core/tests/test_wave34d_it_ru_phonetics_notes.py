"""Wave 34D regression tests for Italian/Russian IPA, ru_data, noters, and Tutor wiring."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.languages import (
    EN_DE_PAIR,
    EN_ES_PAIR,
    EN_FR_PAIR,
    EN_JA_PAIR,
    EN_ZH_PAIR,
    deterministic_ipa,
    deterministic_pronunciation_note,
    german_to_ipa,
    get_pair,
    italian_to_ipa,
    normalize_ipa,
    russian_to_ipa,
)
from app.languages.phonetics import (
    _PRONUNCIATION_NOTERS,
    arabic_pronunciation_note,
    italian_pronunciation_note,
    portuguese_pronunciation_note,
    ru_data,
    russian_pronunciation_note,
)
from app.tutor import Tutor

# --------------------------------------------------------------------------- #
# 1. Italian IPA: geminate affricates, rising diphthongs, elided proclitics
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        # Geminate affricates (no bogus /k/ or /ɡ/ stop before /tʃ/ or /dʒ/)
        ("faccia", "/ˈfattʃa/"),
        ("oggi", "/ˈoddʒi/"),
        ("viaggio", "/ˈvjaddʒo/"),
        ("legge", "/ˈleddʒe/"),
        ("succede", "/sutˈtʃede/"),
        ("accento", "/atˈtʃento/"),
        ("accesso", "/atˈtʃesːo/"),
        ("oggetto", "/odˈdʒetːo/"),
        ("braccio", "/ˈbrattʃo/"),
        ("spiaggia", "/ˈspjaddʒa/"),
        ("pioggia", "/ˈpjoddʒa/"),
        ("caccia", "/ˈkattʃa/"),
        ("doccia", "/ˈdottʃa/"),
        ("messaggio", "/meˈsːaddʒo/"),
        ("coraggio", "/koˈraddʒo/"),
        # Rising diphthongs (unstressed i/u before another vowel -> /j/ and /w/)
        ("grazie", "/ˈɡratsje/"),
        ("vecchio", "/ˈvekːjo/"),
        ("occhio", "/ˈokːjo/"),
        ("buono", "/ˈbwono/"),
        ("cuore", "/ˈkwore/"),
        ("uomo", "/ˈwomo/"),
        ("uovo", "/ˈwovo/"),
        ("fuoco", "/ˈfwoko/"),
        ("fuori", "/ˈfwori/"),
        ("nuovo", "/ˈnwovo/"),
        ("scuola", "/ˈskwola/"),
        ("piano", "/ˈpjano/"),
        ("piede", "/ˈpjede/"),
        ("niente", "/ˈnjente/"),
        ("chiesa", "/ˈkjeza/"),
        ("chiave", "/ˈkjave/"),
        ("bianco", "/ˈbjanko/"),
        ("fiore", "/ˈfjore/"),
        ("fiume", "/ˈfjume/"),
        ("più", "/ˈpju/"),
        ("italiano", "/itaˈljano/"),
        ("silenzioso", "/silenˈtsjozo/"),
        ("storia", "/ˈstorja/"),
        # Apostrophe-elided articles and prepositions attached as unstressed proclitics
        ("l'acqua", "/ˈlakːwa/"),
        ("d'accordo", "/daˈkːordo/"),
        ("un'altra", "/uˈnaltra/"),
        ("l'amico", "/laˈmiko/"),
        ("l'uomo", "/ˈlwomo/"),
        ("c'è", "/ˈtʃɛ/"),
        ("dell'acqua", "/deˈlːakːwa/"),
        # Preserved hiatus and existing baseline Italian words
        ("mio", "/ˈmio/"),
        ("due", "/ˈdue/"),
        ("via", "/ˈvia/"),
        ("casa", "/ˈkaza/"),
        ("figlio", "/ˈfiʎo/"),
        ("gnocchi", "/ˈɲokːi/"),
        ("scena", "/ˈʃena/"),
        ("ciao", "/ˈtʃao/"),
        ("città", "/tʃiˈtːa/"),
        ("perché", "/perˈke/"),
    ],
)
def test_italian_to_ipa_benchmark_and_fixes(word: str, expected: str) -> None:
    ipa = italian_to_ipa(word)
    assert ipa == expected, f"italian_to_ipa({word!r}) -> {ipa!r}, expected {expected!r}"
    assert normalize_ipa(ipa) == ipa
    assert deterministic_ipa(word, "it") == ipa


def test_italian_geminate_affricates_never_emit_velar_stops() -> None:
    for word in ("faccia", "oggi", "viaggio", "legge", "succede", "accento", "oggetto", "spiaggia"):
        ipa = italian_to_ipa(word)
        assert ipa is not None
        assert "ktʃ" not in ipa
        assert "ɡdʒ" not in ipa


def test_italian_elided_proclitics_are_single_phonological_tokens() -> None:
    for word in ("l'acqua", "d'accordo", "un'altra", "l'amico", "l'uomo", "c'è"):
        ipa = italian_to_ipa(word)
        assert ipa is not None
        assert " " not in ipa
        assert ipa.count("ˈ") == 1


# --------------------------------------------------------------------------- #
# 2. Russian stress lexicon (ru_data.py) and Russian IPA (ru.py)
# --------------------------------------------------------------------------- #


def test_ru_data_stress_table_is_compact_and_populated() -> None:
    phonetics_dir = Path(__file__).resolve().parents[1] / "app" / "languages" / "phonetics"
    ru_size = (phonetics_dir / "ru_data.py").stat().st_size
    en_size = (phonetics_dir / "en_data.py").stat().st_size
    assert ru_size < en_size, f"ru_data.py ({ru_size}B) should be smaller than en_data.py ({en_size}B)"

    table = ru_data.load_ru_stress_table()
    assert len(table) >= 1000
    assert table["привет"] == 1
    assert table["хорошо"] == 2
    assert table["молоко"] == 2
    assert table["вода"] == 1
    assert table["спасибо"] == 1
    assert table["работа"] == 1
    assert table["дорога"] == 1
    assert table["город"] == 0


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        # Stress-driven unstressed vowel reduction (о, а, е, я, и)
        ("привет", "/prʲɪˈvʲet/"),
        ("хорошо", "/xərɐˈʂo/"),
        ("молоко", "/məɫɐˈko/"),
        ("вода", "/vɐˈda/"),
        ("спасибо", "/spɐˈsʲibə/"),
        ("работа", "/rɐˈbotə/"),
        ("дорога", "/dɐˈroɡə/"),
        ("город", "/ˈɡorət/"),
        ("дерево", "/ˈdʲerʲɪvə/"),
        ("комната", "/ˈkomnətə/"),
        ("человек", "/tɕɪɫɐˈvʲek/"),
        ("говорить", "/ɡəvɐˈrʲitʲ/"),
        ("понимать", "/pənʲɪˈmatʲ/"),
        ("смотреть", "/smɐtˈrʲetʲ/"),
        ("москва", "/mɐsˈkva/"),
        ("россия", "/rɐsˈsʲijə/"),
        ("улица", "/ˈulʲɪtsə/"),
        ("машина", "/mɐˈʂɨnə/"),
        ("собака", "/sɐˈbakə/"),
        ("молодой", "/məɫɐˈdoj/"),
        ("красивый", "/krɐˈsʲivɨj/"),
        ("язык", "/jɪˈzɨk/"),
        # Regressive obstruent voicing/devoicing assimilation across clusters
        ("вход", "/ˈfxot/"),
        ("подъезд", "/pɐdˈjest/"),
        ("лодка", "/ˈɫotkə/"),
        ("сделать", "/ˈzdʲeɫətʲ/"),
        ("вокзал", "/vɐɡˈzaɫ/"),
        ("всегда", "/fsʲɪɡˈda/"),
        ("вчера", "/ftɕɪˈra/"),
        ("завтра", "/ˈzaftrə/"),
        ("автобус", "/ɐfˈtobus/"),
        ("сказка", "/ˈskaskə/"),
        # Russian v-asymmetry: v does NOT voice preceding voiceless obstruents
        ("свет", "/ˈsvʲet/"),
        # High-frequency irregular overrides & genitive -ого/-его & reflexive -тся
        ("что", "/ˈʂto/"),
        ("его", "/jɪˈvo/"),
        ("сегодня", "/sʲɪˈvodnʲə/"),
        ("ничего", "/nʲɪtɕɪˈvo/"),
        ("конечно", "/kɐˈnʲeʂnə/"),
        ("здравствуйте", "/ˈzdrastvujtʲɪ/"),
        ("пожалуйста", "/pɐˈʐaɫəstə/"),
        ("солнце", "/ˈsontsə/"),
        ("сердце", "/ˈsʲertsə/"),
        ("нового", "/ˈnovəvə/"),
        ("большого", "/bɐlʲˈʂovə/"),
        ("нравится", "/ˈnravʲɪtsə/"),
        # Baseline single-syllable and ё-stressed words
        ("год", "/ˈɡot/"),
        ("ёж", "/ˈjoʂ/"),
        ("щи", "/ˈɕːi/"),
        ("мир", "/ˈmʲir/"),
    ],
)
def test_russian_to_ipa_benchmark_and_fixes(word: str, expected: str) -> None:
    ipa = russian_to_ipa(word)
    assert ipa == expected, f"russian_to_ipa({word!r}) -> {ipa!r}, expected {expected!r}"
    assert normalize_ipa(ipa) == ipa
    assert deterministic_ipa(word, "ru") == ipa


# --------------------------------------------------------------------------- #
# 3. Pronunciation noters across all 8 target languages (<= 12 words)
# --------------------------------------------------------------------------- #


def test_all_eight_pronunciation_noters_registered_and_concise() -> None:
    assert {"en", "es", "de", "fr", "it", "pt", "ru", "ar"} <= set(_PRONUNCIATION_NOTERS.keys())

    samples: dict[str, tuple[str, ...]] = {
        "en": ("doubt", "thought", "water"),
        "es": ("hablar", "niño", "perro"),
        "de": ("Buch", "Straße", "verstehen"),
        "fr": ("bonjour", "oiseau", "longtemps"),
        "it": ("faccia", "oggi", "grazie", "l'acqua", "figlio", "gnocchi", "scena", "città", "perché", "casa"),
        "pt": ("coração", "filho", "manhã", "carro", "chave", "caixa", "gente", "homem", "café", "casa"),
        "ru": ("привет", "хорошо", "молоко", "что", "его", "сегодня", "подъезд", "щи", "ёж", "год", "мир"),
        "ar": ("مرحبا", "الشمس", "القمر", "مَرْحَباً", "شُكْراً", "المدرسة", "عربي", "حبيبي", "قلب", "كتاب"),
    }
    for lang, words in samples.items():
        for word in words:
            note = deterministic_pronunciation_note(word, lang)
            assert note is not None, f"Expected non-empty note for ({word!r}, {lang!r})"
            assert 1 <= len(note.split()) <= 12, f"Note exceeds 12 words for ({word!r}, {lang!r}): {note!r}"
        assert deterministic_pronunciation_note("", lang) is None
        assert deterministic_pronunciation_note("   ", lang) is None
        assert deterministic_pronunciation_note("12345", lang) is None

    assert italian_pronunciation_note("日本語") is None
    assert portuguese_pronunciation_note("привет") is None
    assert russian_pronunciation_note("hello") is None
    assert arabic_pronunciation_note("hello") is None


@pytest.mark.parametrize(
    ("word", "expected_sub", "forbidden_sub"),
    [
        ("cielo", "soft c (/tʃ/)", "sc before e/i"),
        ("città", "soft c (/tʃ/)", "sc before e/i"),
        ("luce", "soft c (/tʃ/)", "sc before e/i"),
        ("roccia", "double affricate held longer", "sc before e/i"),
        ("uccello", "soft c (/tʃ/)", "sc before e/i"),
        ("scacciare", "soft c (/tʃ/)", "sc before e/i"),
        ("scena", "sc before e/i pronounced /ʃ/", "soft c (/tʃ/)"),
        ("pesce", "sc before e/i pronounced /ʃ/", "soft c (/tʃ/)"),
    ],
)
def test_italian_pronunciation_note_guards_bare_sh_against_affricates(
    word: str, expected_sub: str, forbidden_sub: str
) -> None:
    note = italian_pronunciation_note(word)
    assert note is not None
    lower = note.lower()
    assert expected_sub in lower
    assert forbidden_sub not in lower


@pytest.mark.parametrize("word", ["машина", "станция", "животное", "цена"])
def test_russian_pronunciation_note_omits_yery_cue_without_letter_yery(word: str) -> None:
    ipa = russian_to_ipa(word)
    assert ipa is not None and "ɨ" in ipa
    note = russian_pronunciation_note(word)
    assert note is not None
    assert "ы pronounced back /ɨ/" not in note.lower()


@pytest.mark.parametrize("word", ["язык", "сыр", "рыба"])
def test_russian_pronunciation_note_keeps_yery_cue_for_letter_yery(word: str) -> None:
    note = russian_pronunciation_note(word)
    assert note is not None
    assert "ы pronounced back /ɨ/" in note.lower()


@pytest.mark.parametrize(
    ("word", "expected_ipa"),
    [
        ("доброе", "/ˈdobrəjɪ/"),
        ("тихая", "/ˈtʲixəjə/"),
        ("свободное", "/svɐˈbodnəjɪ/"),
        ("разные", "/ˈraznɨjɪ/"),
        ("районные", "/rɐˈjonnɨjɪ/"),
        ("поколения", "/pəkɐˈlʲenʲɪjə/"),
        ("иван", "/ɪˈvan/"),
        ("роман", "/rɐˈman/"),
        # Unseen regular two-syllable inflection resolved via stem fallback from красивый
        ("красивое", "/krɐˈsʲivəjɪ/"),
    ],
)
def test_russian_starter_lesson_stress_and_stem_fallback(word: str, expected_ipa: str) -> None:
    assert russian_to_ipa(word) == expected_ipa
    note = russian_pronunciation_note(word)
    assert note is not None
    assert 1 <= len(note.split()) <= 12
    assert not note.endswith((";", ",", "to", "or", "on"))


# --------------------------------------------------------------------------- #
# 4. Tutor.gloss_word deterministic IPA wiring for all registered languages
# --------------------------------------------------------------------------- #


class _FakeLLMClient:
    is_local = False

    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload

    def complete_json(self, prompt: str, *, system: str = "", **_kwargs: Any) -> tuple[dict[str, Any], None]:
        return dict(self.payload), None


@pytest.mark.parametrize(
    ("pair_id", "word", "expected_ipa"),
    [
        ("en-es", "habló", "/aˈblo/"),
        ("en-fr", "oiseau", "/wazo/"),
        ("en-de", "Buch", "/buːx/"),
        ("es-en", "water", "/ˈwɔtɚ/"),
        ("en-it", "faccia", "/ˈfattʃa/"),
        ("en-pt", "coração", "/koɾaˈsɐ̃w/"),
        ("en-ru", "привет", "/prʲɪˈvʲet/"),
    ],
)
def test_tutor_gloss_word_overrides_ipa_for_all_registered_languages(
    pair_id: str, word: str, expected_ipa: str
) -> None:
    pair = get_pair(pair_id)
    # Even if LLM emits an invalid respelling or wrong IPA, Tutor overrides with deterministic_ipa.
    client = _FakeLLMClient({"lemma": word, "display": word, "gloss": "test", "ipa": "BAD-RESPELLING"})
    res = Tutor(client, pair=pair).gloss_word(word=word, sentence=word, article_title="Test")  # type: ignore[arg-type]
    assert res["ipa"] == expected_ipa


def test_tutor_gloss_word_falls_back_to_normalized_ipa_for_unregistered_and_oov() -> None:
    # Unregistered language (Japanese): preserves normalized valid IPA, rejects respelling to "".
    ja_valid = Tutor(
        _FakeLLMClient({"lemma": "猫", "display": "猫", "gloss": "cat", "ipa": "[neko]"}),  # type: ignore[arg-type]
        pair=EN_JA_PAIR,
    ).gloss_word(word="猫", sentence="猫がいる。", article_title="")
    assert ja_valid["ipa"] == "/neko/"

    ja_bad = Tutor(
        _FakeLLMClient({"lemma": "猫", "display": "猫", "gloss": "cat", "ipa": "NEH-koh"}),  # type: ignore[arg-type]
        pair=EN_JA_PAIR,
    ).gloss_word(word="猫", sentence="猫がいる。", article_title="")
    assert ja_bad["ipa"] == ""

    # Unregistered language (Chinese): preserves normalized valid IPA.
    zh_valid = Tutor(
        _FakeLLMClient({"lemma": "猫", "display": "猫", "gloss": "cat", "ipa": "/mɑʊ/"}),  # type: ignore[arg-type]
        pair=EN_ZH_PAIR,
    ).gloss_word(word="猫", sentence="有一只猫。", article_title="")
    assert zh_valid["ipa"] == "/mɑʊ/"

    # Registered language (English) with OOV word where deterministic_ipa returns None: falls back to normalized_ipa.
    en_oov = Tutor(
        _FakeLLMClient({"lemma": "Xyzzyplugh", "display": "Xyzzyplugh", "gloss": "oov", "ipa": "[zɪzi]"}),  # type: ignore[arg-type]
        pair=get_pair("es-en"),
    ).gloss_word(word="Xyzzyplugh", sentence="Xyzzyplugh.", article_title="")
    assert en_oov["ipa"] == "/zɪzi/"

    # Sanity check unused imported pairs remain valid
    assert EN_ES_PAIR.target.code == "es"
    assert EN_FR_PAIR.target.code == "fr"
    assert EN_DE_PAIR.target.code == "de"


# --------------------------------------------------------------------------- #
# 5. Wave 48E: Italian sdrucciole stress/notes & German -ieren/medial schwa
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("word", "expected_ipa"),
    [
        # -ere infinitives (antepenultimate)
        ("essere", "/ˈesːere/"),
        ("vivere", "/ˈvivere/"),
        ("prendere", "/ˈprendere/"),
        ("scrivere", "/ˈskrivere/"),
        ("condividere", "/kondiˈvidere/"),
        # -ico/-ica/-ici/-iche (antepenultimate)
        ("musica", "/ˈmuzika/"),
        ("medico", "/ˈmediko/"),
        ("politica", "/poˈlitika/"),
        ("pubblico", "/ˈpubːliko/"),
        ("critici", "/ˈkrititʃi/"),
        ("pubbliche", "/ˈpubːlike/"),
        # -olo/-ola/-oli/-ole (antepenultimate)
        ("secolo", "/ˈsekolo/"),
        ("isola", "/ˈizola/"),
        ("piccolo", "/ˈpikːolo/"),
        ("nuvole", "/ˈnuvole/"),
        ("articoli", "/arˈtikoli/"),
        ("l'angolo", "/ˈlanɡolo/"),
        ("l'articolo", "/larˈtikolo/"),
        # -bile/-bili (antepenultimate)
        ("possibile", "/poˈsːibile/"),
        ("stabile", "/ˈstabile/"),
        ("visibile", "/viˈzibile/"),
        ("responsabili", "/responˈsabili/"),
        # 3rd-person plural verb endings -ano/-ono/-ino (antepenultimate)
        ("arrivano", "/aˈrːivano/"),
        ("vivono", "/ˈvivono/"),
        ("mantengono", "/manˈtenɡono/"),
        ("arrivino", "/aˈrːivino/"),
        ("possono", "/ˈposːono/"),
        # Guarded penultimate exceptions across all classes
        ("avere", "/aˈvere/"),
        ("sapere", "/saˈpere/"),
        ("potere", "/poˈtere/"),
        ("volere", "/voˈlere/"),
        ("dovere", "/doˈvere/"),
        ("vedere", "/veˈdere/"),
        ("mantenere", "/manteˈnere/"),
        ("quartiere", "/kwarˈtjere/"),
        ("amico", "/aˈmiko/"),
        ("antico", "/anˈtiko/"),
        ("l'antico", "/lanˈtiko/"),
        ("fatica", "/faˈtika/"),
        ("parola", "/paˈrola/"),
        ("scuola", "/ˈskwola/"),
        ("spagnolo", "/spaˈɲolo/"),
        ("italiano", "/itaˈljano/"),
        ("lontano", "/lonˈtano/"),
        ("bambino", "/bamˈbino/"),
        ("giardino", "/dʒarˈdino/"),
    ],
)
def test_italian_sdrucciole_stress_and_exception_guards(word: str, expected_ipa: str) -> None:
    ipa = italian_to_ipa(word)
    assert ipa == expected_ipa, f"italian_to_ipa({word!r}) -> {ipa!r}, expected {expected_ipa!r}"
    assert normalize_ipa(ipa) == ipa


@pytest.mark.parametrize(
    ("word", "expected_stress_cue"),
    [
        ("essere", "antepenultimate-syllable stress"),
        ("vivere", "antepenultimate-syllable stress"),
        ("musica", "antepenultimate-syllable stress"),
        ("secolo", "antepenultimate-syllable stress"),
        ("possibile", "antepenultimate-syllable stress"),
        ("arrivano", "antepenultimate-syllable stress"),
        ("l'angolo", "antepenultimate-syllable stress"),
        ("avere", "penultimate-syllable stress"),
        ("amico", "penultimate-syllable stress"),
        ("parola", "penultimate-syllable stress"),
        ("italiano", "penultimate-syllable stress"),
        ("città", "stress on accented syllable"),
        ("perché", "stress on accented syllable"),
    ],
)
def test_italian_stress_notes_reflect_ipa_primary_stress(word: str, expected_stress_cue: str) -> None:
    note = italian_pronunciation_note(word)
    assert note is not None
    assert 1 <= len(note.split()) <= 12
    assert expected_stress_cue in note.lower()
    if expected_stress_cue == "antepenultimate-syllable stress":
        assert "penultimate-syllable stress" not in note.lower().replace("antepenultimate-syllable stress", "")


@pytest.mark.parametrize(
    ("word", "expected_ipa"),
    [
        # Onset-aware -ieren inflections preserving voicing and open pretonic vowels
        ("studieren", "/ʃtuˈdiːʁən/"),
        ("studiere", "/ʃtuˈdiːʁə/"),
        ("studierst", "/ʃtuˈdiːɐst/"),
        ("studiert", "/ʃtuˈdiːɐt/"),
        ("studierte", "/ʃtuˈdiːɐtə/"),
        ("studierten", "/ʃtuˈdiːɐtən/"),
        ("kontrolliert", "/kɔntʁɔˈliːɐt/"),
        ("isoliert", "/izoˈliːɐt/"),
        ("Regierung", "/ʁeˈɡiːʁʊŋ/"),
        ("Konsolidierung", "/kɔnzoliˈdiːʁʊŋ/"),
        ("investieren", "/ɪnfɛsˈtiːʁən/"),
        ("debattieren", "/debaˈtiːʁən/"),
        ("spazieren", "/ʃpaˈtsiːʁən/"),
        ("dokumentieren", "/dokumɛnˈtiːʁən/"),
        ("organisieren", "/ɔɐɡaniˈziːʁən/"),
        ("reparieren", "/ʁepaˈʁiːʁən/"),
        ("funktionieren", "/fʊŋktsjoˈniːʁən/"),
        # Unstressed medial -en-, -er-, -el- schwa reduction in compounds and derivatives
        ("Wochenende", "/ˈvɔxənɛndə/"),
        ("Erinnerung", "/ɛɐˈɪnəʁʊŋ/"),
        ("Erwachsene", "/ɛɐˈvaksənə/"),
        ("Zielsprachenanteil", "/ˈtsiːlspʁaxənantaɪl/"),
        ("Schlussfolgerung", "/ˈʃlʊsfɔlɡəʁʊŋ/"),
        ("unterirdisch", "/ˈʊntəʁɪɐdɪʃ/"),
        ("mehrere", "/ˈmeːʁəʁə/"),
        ("mühelos", "/ˈmyːəlɔs/"),
        # Preserved stressed root /eː/ vowels (no over-reduction)
        ("leben", "/ˈleːbən/"),
        ("sehen", "/ˈzeːən/"),
        ("geben", "/ˈɡeːbən/"),
        ("Regen", "/ˈʁeːɡən/"),
        ("Meter", "/ˈmeːtɐ/"),
        ("betreten", "/bəˈtʁeːtən/"),
        ("bewegen", "/bəˈveːɡən/"),
    ],
)
def test_german_ieren_onset_and_medial_schwa_rules(word: str, expected_ipa: str) -> None:
    ipa = german_to_ipa(word)
    assert ipa == expected_ipa, f"german_to_ipa({word!r}) -> {ipa!r}, expected {expected_ipa!r}"
    assert normalize_ipa(ipa) == ipa
    assert ipa.count("ˈ") == 1

