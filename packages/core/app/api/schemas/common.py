"""Shared Pydantic response schemas referenced across multiple API domains."""

from __future__ import annotations

from pydantic import BaseModel, Field


class OkResponse(BaseModel):
    ok: bool = True


class ReadingAidInfo(BaseModel):
    id: str
    label: str
    kind: str
    default_mode: str
    applies_to: str
    modes: list[str]
    prompt_hint: str = ""
    prompt_rule: str | None = None
    strip_pattern: str | None = None
    card_field: str | None = None
    card_label: str | None = None
    card_placeholder: str | None = None
    card_lang: str | None = None
    hydrate_script_pattern: str | None = None
    split_trailing_okurigana: bool | None = None
    aid_script_pattern: str | None = None
    base_script_pattern: str | None = None
    lang: str | None = None
    role: str | None = None


class StemRulesInfo(BaseModel):
    normalize: str = "fold"
    token_pattern: str | None = None
    irregulars: dict[str, str] | None = None
    suffixes: list[str] = Field(default_factory=list)
    godan_i_row: str | None = None
    godan_a_row: str | None = None
    godan_i_suffixes: list[str] | None = None
    godan_a_suffixes: list[str] | None = None
    godan_a_required_suffixes: list[str] | None = None
    verb_endings: list[str] | None = None
    dictionary_ending: str | None = None
    compound_particles: list[str] | None = None
    contracted_endings: dict[str, str] | None = None
    pre_suffixes: list[str] | None = None
    pre_suffix_min_len: int | None = None
    single_char_suffixes: list[str] | None = None
    preserve_words: list[str] | None = None
    pre_replacements: list[tuple[str, str]] | None = None
    replacements: list[tuple[str, str]] | None = None
    post_suffix_replacements: list[tuple[str, str]] | None = None
    strip_proclitics: list[str] | None = None
    min_proclitic_stem: int | None = None
    bare_proclitics: list[str] | None = None
    min_bare_proclitic_stem: int | None = None
    strip_prefixes: list[str] | None = None
    min_prefix_stem: int | None = None
    prefix_preserve_words: list[str] | None = None
    strip_infixes: list[tuple[str, str]] | None = None
    min_infix_stem: int | None = None
    prefix_strip_suffixes: list[str] | None = None
    min_stem: int = 1
    min_word_len_for_suffix: int | None = None
    min_compound_particle_stem: int | None = None
    min_single_char_stem: int | None = None
    max_len: int = 0


class LanguageProfileInfo(BaseModel):
    code: str
    name: str
    native_name: str
    script: str
    direction: str
    word_spaced: bool
    cased: bool
    nouns_capitalized: bool
    proficiency_scale: str
    proficiency_levels: list[str]
    min_word_length: int
    min_stem_length: int
    min_source_length: int
    tts_locales: list[str]
    tts_rate: float
    reading_aids: list[ReadingAidInfo] = Field(default_factory=list)
    accent_chars: str
    sentence_end_pattern: str = r"[.!?…]+[\"”'’)\]]*"
    sentence_punct: str = ".!?…\"'“‘-–—("
    abbreviations: list[str] = Field(default_factory=list)
    derived_suffixes: list[str] = Field(default_factory=list)
    stem_rules: StemRulesInfo = Field(default_factory=StemRulesInfo)
    stopwords: list[str] = Field(default_factory=list)


class LanguageShelfInfo(BaseModel):
    id: str
    min: float
    max: float
    description: str = ""


class LanguagePairInfo(BaseModel):
    id: str
    label: str
    aliases: list[str] = Field(default_factory=list)
    base: LanguageProfileInfo
    target: LanguageProfileInfo
    reading_aids: list[ReadingAidInfo] = Field(default_factory=list)
    shelves: list[LanguageShelfInfo] = Field(default_factory=list)


class ArticleStats(BaseModel):
    words: int
    target_words: int
    base_words: int
    target_ratio: float
    language_pair: str | None = None
    base_lang: str | None = None
    target_lang: str | None = None
    paragraphs: int
    es_words: int | None = None
    en_words: int | None = None
    spanish_ratio: float | None = None


class CoverageTextInfo(BaseModel):
    token_ratio: float
    type_ratio: float
    tokens: int
    types: int
    known_types: int
    unknown: list[str]


class ArticleCoverage(BaseModel):
    total: int
    known: int
    ratio: float
    missing: list[str]
    text: CoverageTextInfo | None = None
    band: str | None = None
    advice: str | None = None


class FocusPairItem(BaseModel):
    es: str | None = None
    en: str | None = None
    count: int = 1
    reading: str | None = None
    hanja: str | None = None


class FrequentLookupItem(BaseModel):
    term: str
    lemma: str
    gloss: str | None = None
    lookups: int | None = None
    count: int | None = None
    times: int | None = None
    article_slug: str | None = None
    context: str | None = None
