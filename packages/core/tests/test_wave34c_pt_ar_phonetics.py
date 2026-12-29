"""Regression tests for Wave 34C: IPA nasal normalization, Portuguese & Arabic phonetics."""

from __future__ import annotations

import unicodedata

import pytest

from app.languages import (
    arabic_transliterate,
    deterministic_ipa,
    normalize_ipa,
    portuguese_to_ipa,
)

# --------------------------------------------------------------------------- #
# 1. Unicode IPA nasal vowel normalization in normalize_ipa()
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("/bõ/", "/bo\u0303/"),
        ("[bẽ]", "/be\u0303/"),
        ("ĩfoɾmaˈsɐ̃w", "/i\u0303foɾmaˈsɐ\u0303w/"),
        ("/ũ/", "/u\u0303/"),
        ("/mã/", "/ma\u0303/"),
        ("/koɾaˈsõjs/", "/koɾaˈso\u0303js/"),
    ],
)
def test_normalize_ipa_decomposes_precomposed_nasal_vowels(raw: str, expected: str) -> None:
    result = normalize_ipa(raw)
    assert result == expected
    assert result is not None
    # Idempotent and strictly decomposed (no precomposed nasal codepoints remain)
    assert normalize_ipa(result) == result
    for precomposed in ("ã", "ẽ", "ĩ", "õ", "ũ"):
        assert precomposed not in result


@pytest.mark.parametrize(
    "invalid",
    [
        "/Ã/",
        "/Õ/",
        "ah-BLAR",
        "/ka-sa/",
        "Pronounced bohm",
        "123",
        "/café/",
        "/niño/",
        "none",
        "stress on first syllable",
    ],
)
def test_normalize_ipa_still_rejects_respellings_and_invalid_chars(invalid: str) -> None:
    assert normalize_ipa(invalid) is None


# --------------------------------------------------------------------------- #
# 2. Portuguese nasal vowels (zero silent None drops)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("bom", "/ˈbo\u0303/"),
        ("bem", "/ˈbe\u0303/"),
        ("com", "/ko\u0303/"),
        ("um", "/u\u0303/"),
        ("em", "/e\u0303/"),
        ("sem", "/se\u0303/"),
        ("tempo", "/ˈte\u0303po/"),
        ("gente", "/ˈʒe\u0303te/"),
        ("informação", "/i\u0303foɾmaˈsɐ\u0303w/"),
        ("corações", "/koɾaˈso\u0303js/"),
        ("mundo", "/ˈmu\u0303do/"),
        ("nunca", "/ˈnu\u0303ka/"),
        ("sempre", "/ˈse\u0303pɾe/"),
        ("onde", "/ˈo\u0303de/"),
        ("homem", "/ˈome\u0303/"),
        ("também", "/tɐ\u0303ˈbe\u0303/"),
        ("ninguém", "/ni\u0303ˈɡe\u0303/"),
        ("alguém", "/alˈɡe\u0303/"),
        ("príncipe", "/ˈpɾi\u0303sipe/"),
        ("sim", "/ˈsi\u0303/"),
        ("fim", "/ˈfi\u0303/"),
        ("som", "/ˈso\u0303/"),
        ("pão", "/ˈpɐ\u0303w/"),
        ("mãe", "/ˈmɐ\u0303j/"),
        ("não", "/ˈnɐ\u0303w/"),
    ],
)
def test_portuguese_nasal_words_never_drop_and_use_decomposed_tildes(word: str, expected: str) -> None:
    ipa = portuguese_to_ipa(word)
    assert ipa == expected
    assert deterministic_ipa(word, "pt") == expected
    assert normalize_ipa(ipa) == ipa
    for precomposed in ("ã", "ẽ", "ĩ", "õ", "ũ"):
        assert precomposed not in ipa


# --------------------------------------------------------------------------- #
# 3. Portuguese diphthong grouping vs hiatus
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        ("noite", "/ˈnojte/"),
        ("queijo", "/ˈkejʒo/"),
        ("coisa", "/ˈkojza/"),
        ("muito", "/ˈmujto/"),
        ("leite", "/ˈlejte/"),
        ("peixe", "/ˈpejʃe/"),
        ("caixa", "/ˈkajʃa/"),
        ("pouco", "/ˈpowko/"),
        ("outro", "/ˈowtɾo/"),
        ("cuidado", "/kujˈdado/"),
        ("depois", "/deˈpojs/"),
        ("mais", "/ˈmajs/"),
        ("meu", "/ˈmew/"),
        ("pai", "/ˈpaj/"),
        ("céu", "/ˈsɛw/"),
        ("saudade", "/sawˈdade/"),
        # True hiatus cases remain split across syllables
        ("país", "/paˈis/"),
        ("saúde", "/saˈude/"),
        ("dia", "/ˈdia/"),
        ("rua", "/ˈʁua/"),
        ("rio", "/ˈʁio/"),
        ("ainda", "/aˈi\u0303da/"),
    ],
)
def test_portuguese_diphthongs_and_hiatus(word: str, expected: str) -> None:
    ipa = portuguese_to_ipa(word)
    assert ipa == expected
    assert normalize_ipa(ipa) == ipa


# --------------------------------------------------------------------------- #
# 4. Portuguese contextual and exception rules for 'x'
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        # /ks/ exceptions and word-final x
        ("táxi", "/ˈtaksi/"),
        ("fixo", "/ˈfikso/"),
        ("complexo", "/ko\u0303ˈplekso/"),
        ("conexão", "/konekˈsɐ\u0303w/"),
        ("tórax", "/ˈtɔɾaks/"),
        # /z/ in word-initial ex-/êx- before vowel
        ("exame", "/eˈzame/"),
        ("exercício", "/ezeɾˈsisio/"),
        ("exemplo", "/eˈze\u0303plo/"),
        ("existir", "/ezisˈtiʁ/"),
        ("êxito", "/ˈezito/"),
        # /s/ exceptions, coda x before consonant, and xc before front vowel
        ("próximo", "/ˈpɾɔsimo/"),
        ("máximo", "/ˈmasimo/"),
        ("trouxe", "/ˈtɾowse/"),
        ("auxílio", "/awˈsilio/"),
        ("texto", "/ˈtesto/"),
        ("sexta", "/ˈsesta/"),
        ("explicar", "/espliˈkaʁ/"),
        ("exceção", "/eseˈsɐ\u0303w/"),
        # /ʃ/ default (initial, after diphthong, intervocalic)
        ("caixa", "/ˈkajʃa/"),
        ("peixe", "/ˈpejʃe/"),
        ("baixo", "/ˈbajʃo/"),
        ("xadrez", "/ʃaˈdɾes/"),
        ("taxa", "/ˈtaʃa/"),
    ],
)
def test_portuguese_x_rules(word: str, expected: str) -> None:
    ipa = portuguese_to_ipa(word)
    assert ipa == expected
    assert normalize_ipa(ipa) == ipa


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        # Pre-consonantal gu preserves syllabic /u/ and nasalization /ũ/
        ("algumas", "/alˈɡumas/"),
        ("alguns", "/alˈɡu\u0303s/"),
        ("algum", "/alˈɡu\u0303/"),
        ("argumento", "/aɾɡuˈme\u0303to/"),
        ("legume", "/leˈɡume/"),
        ("pergunta", "/peɾˈɡu\u0303ta/"),
        ("perguntar", "/peɾɡu\u0303ˈtaʁ/"),
        ("segunda-feira", "/seˈɡu\u0303da ˈfejɾa/"),
        ("segundo", "/seˈɡu\u0303do/"),
        ("segurança", "/seɡuˈɾɐ\u0303sa/"),
        ("segurar", "/seɡuˈɾaʁ/"),
        ("seguro", "/seˈɡuɾo/"),
        # Word-final q fallback maps to /k/
        ("iraq", "/iˈɾak/"),
        # Pre-vocalic gu/qu controls preserve /ɡw/, /kw/, /ɡ/, /k/
        ("água", "/ˈaɡwa/"),
        ("quatro", "/ˈkwatɾo/"),
        ("guerra", "/ˈɡeʁa/"),
        ("quente", "/ˈke\u0303te/"),
        ("ambíguo", "/ɐ\u0303ˈbiɡwo/"),
    ],
)
def test_portuguese_gu_qu_glide_guard(word: str, expected: str) -> None:
    ipa = portuguese_to_ipa(word)
    assert ipa == expected
    assert deterministic_ipa(word, "pt") == expected
    assert normalize_ipa(ipa) == ipa


# --------------------------------------------------------------------------- #
# 5. Arabic NFC/NFD parity, shadda gemination, sun letters, tanwin, hamza, ة
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    ("word", "expected"),
    [
        # Shadda gemination (internal & sun letters)
        ("مُعَلِّمٌ", "muʿallimun"),
        ("السَّلَامُ", "as-salāmu"),
        ("مُحَمَّدٌ", "muḥammadun"),
        ("الشَّمْسُ", "ash-shamsu"),
        ("النَّاسُ", "an-nāsu"),
        ("الطَّالِبُ", "aṭ-ṭālibu"),
        ("جِدًّا", "jiddan"),
        # Carrier alif suppression after fathatan
        ("مَرْحَبًا", "marḥaban"),
        ("مَرْحَباً", "marḥaban"),
        ("شُكْرًا", "shukran"),
        # Ta marbuta with vocalized case endings and pausal form
        ("مَدِينَةٌ", "madīnatun"),
        ("لُغَةٌ", "lughatun"),
        ("المَدِينَةُ", "al-madīnatu"),
        ("مَدِينَة", "madīnah"),
        # Hamza below alif (إ) with kasra (no ʾii- doubling)
        ("إِسْلَامٌ", "ʾislāmun"),
        ("إِذَا", "ʾidhā"),
        ("إِلَى", "ʾilā"),
        # Moon letters with definite article ال and long vowels
        ("الْكِتَابُ", "al-kitābu"),
        ("القَمَرُ", "al-qamaru"),
        ("مَكْتُوبٌ", "maktūbun"),
        ("عَلَى", "ʿalā"),
        ("قُوَّةٌ", "quwwatun"),
        ("عَرَبِيٌّ", "ʿarabiyyun"),
    ],
)
def test_arabic_transliterate_nfc_nfd_and_phonology(word: str, expected: str) -> None:
    nfc = unicodedata.normalize("NFC", word)
    nfd = unicodedata.normalize("NFD", word)
    assert arabic_transliterate(nfc) == expected
    assert arabic_transliterate(nfd) == expected


def test_arabic_transliterate_mark_order_invariance() -> None:
    # Shadda before vowel vs vowel before shadda must produce identical output
    shadda_first = "مُعَل\u0651\u0650مٌ"
    vowel_first = "مُعَل\u0650\u0651مٌ"
    assert arabic_transliterate(shadda_first) == "muʿallimun"
    assert arabic_transliterate(vowel_first) == "muʿallimun"

    # Fathatan before shadda vs shadda before fathatan
    fathatan_first = "جِد\u064b\u0651ا"
    shadda_before_fathatan = "جِد\u0651\u064bا"
    assert arabic_transliterate(fathatan_first) == "jiddan"
    assert arabic_transliterate(shadda_before_fathatan) == "jiddan"


def test_arabic_transliterate_no_corrupted_patterns() -> None:
    for word in ("مَرْحَبًا", "شُكْرًا", "جِدًّا"):
        res = arabic_transliterate(word)
        assert res is not None and not res.endswith("anā")
    for word in ("مَدِينَةٌ", "لُغَةٌ"):
        res = arabic_transliterate(word)
        assert res is not None and "aaun" not in res
    for word in ("إِسْلَامٌ", "إِذَا"):
        res = arabic_transliterate(word)
        assert res is not None and not res.startswith("ʾii")
