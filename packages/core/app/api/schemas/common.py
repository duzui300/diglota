"""Shared Pydantic response schemas referenced across multiple API domains."""

from __future__ import annotations

from typing import Any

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
    lang: str | None = None
    role: str | None = None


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
    abbreviations: list[str] = Field(default_factory=list)
    derived_suffixes: list[str] = Field(default_factory=list)
    stem_rules: dict[str, Any] = Field(default_factory=dict)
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
