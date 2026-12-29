"""Pydantic schemas for vocabulary deck, lookups, glossary, and SRS review routes."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ... import srs
from .common import FrequentLookupItem, OkResponse

__all__ = [
    "ArticleGlossaryResponse",
    "ClozeBody",
    "ContextRunItem",
    "DeckWordItem",
    "GlossaryEntryItem",
    "GlossaryResponse",
    "LookupWordBody",
    "LookupsResponse",
    "OkResponse",
    "ReviewBody",
    "ReviewCardItem",
    "ReviewClozeResponse",
    "ReviewQueueResponse",
    "ReviewResultResponse",
    "SaveWordBody",
    "SaveWordResponse",
    "SavedWordItem",
    "UndoReviewBody",
    "UndoReviewResponse",
    "UpdateWordBody",
    "UpdateWordResponse",
    "VocabularyIndexItem",
    "VocabularyIndexResponse",
    "WordLookupResponse",
    "WordsListResponse",
]


class LookupWordBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    term: str = Field(min_length=1, max_length=200)
    sentence: str = Field(default="", max_length=4000)
    slug: str | None = Field(default=None, max_length=200)
    pair: str | None = Field(default=None, max_length=64)
    deep: bool = False
    fresh: bool = False

    @field_validator("term")
    @classmethod
    def _validate_term_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("term must not be blank")
        return value


class ContextRunItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["base", "target"]
    text: str = Field(min_length=1, max_length=2000)


class UpdateWordBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gloss: str | None = Field(default=None, max_length=1000)
    pos: str | None = Field(default=None, max_length=100)
    context: str | None = Field(default=None, max_length=4000)
    note: str | None = Field(default=None, max_length=2000)
    reading: str | None = Field(default=None, max_length=300)
    hanja: str | None = Field(default=None, max_length=200)
    ipa: str | None = Field(default=None, max_length=200)
    pronunciation_note: str | None = Field(default=None, max_length=1000)


class SaveWordBody(UpdateWordBody):
    model_config = ConfigDict(extra="forbid")

    term: str = Field(min_length=1, max_length=200)
    lemma: str | None = Field(default=None, max_length=200)
    article_slug: str | None = Field(default=None, max_length=200)
    context_runs: list[ContextRunItem] | None = Field(default=None, max_length=200)

    @field_validator("term")
    @classmethod
    def _validate_term_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("term must not be blank")
        return value


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rating: str | int
    elapsed_ms: int = Field(default=0, ge=0, le=3_600_000)

    @field_validator("rating")
    @classmethod
    def _validate_rating(cls, value: str | int) -> str:
        code = srs.normalize_rating(value)
        return srs.RATING_NAMES[code]


class UndoReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_id: int = Field(ge=1)


class ClozeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    word: str = Field(min_length=1, max_length=200)
    sentence: str = Field(min_length=1, max_length=4000)

    @field_validator("word", "sentence")
    @classmethod
    def _validate_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class _WordAnnotations(BaseModel):
    gloss: str | None = None
    pos: str | None = None
    note: str | None = None
    reading: str | None = None
    hanja: str | None = None
    ipa: str | None = None
    pronunciation_note: str | None = None


class WordLookupResponse(_WordAnnotations):
    term: str
    lemma: str | None = None
    display: str | None = None
    sense: str | None = None
    note_from: str | None = None
    example: str | None = None
    example_en: str | None = None
    related: list[str] | None = None
    article: str | None = None
    article_title: str | None = None
    source: str | None = None
    instant: bool | None = None
    model: bool | None = None
    model_name: str | None = None
    cached: bool | None = None
    error: str | None = None
    detail: str | None = None
    retryable: bool | None = None
    looked_up_before: int = 0


class GlossaryEntryItem(BaseModel):
    term: str
    gloss: str | None = None
    source: str | None = None
    article: str | None = None
    article_title: str | None = None
    lemma: str | None = None
    pos: str | None = None
    reading: str | None = None
    hanja: str | None = None
    ipa: str | None = None
    pronunciation_note: str | None = None


class GlossaryResponse(BaseModel):
    entries: dict[str, list[GlossaryEntryItem]]
    count: int
    lexicon_count: int | None = None


class ArticleGlossaryResponse(BaseModel):
    slug: str
    entries: dict[str, list[GlossaryEntryItem]]
    base_entries: dict[str, list[GlossaryEntryItem]] = Field(default_factory=dict)
    count: int
    ipa: dict[str, str] = Field(default_factory=dict)


class LookupsResponse(BaseModel):
    words: list[FrequentLookupItem]


class SavedWordItem(_WordAnnotations):
    id: int
    lemma: str
    term: str
    article_slug: str | None = None
    context: str | None = None
    context_runs: list[ContextRunItem] | None = None
    created_at: str | None = None
    language_pair: str | None = None


class SaveWordResponse(BaseModel):
    word: SavedWordItem
    total: int


class DeckWordItem(SavedWordItem):
    stability: float | None = None
    difficulty: float | None = None
    state: str | None = None
    interval_days: float | None = None
    reps: int | None = None
    lapses: int | None = None
    last_review: str | None = None
    due_at: str | None = None
    retrievability: float | None = None
    stage: str | None = None
    leech: bool | None = None
    article_title: str | None = None
    preview: dict[str, str] | None = None


class WordsListResponse(BaseModel):
    words: list[DeckWordItem]
    total: int
    limit: int
    offset: int
    matched: int
    stages: dict[str, int]


class UpdateWordResponse(BaseModel):
    word: DeckWordItem


class VocabularyIndexItem(BaseModel):
    term: str
    gloss: str


class VocabularyIndexResponse(BaseModel):
    by_article: dict[str, list[VocabularyIndexItem]]


class ReviewCardItem(_WordAnnotations):
    card_id: int
    due_at: str | None = None
    stability: float
    difficulty: float
    state: str
    interval_days: float
    reps: int
    lapses: int
    last_review: str | None = None
    word_id: int
    term: str
    lemma: str
    context: str | None = None
    context_runs: list[ContextRunItem] | None = None
    article_slug: str | None = None
    language_pair: str | None = None
    retrievability: float
    stage: str
    leech: bool
    preview: dict[str, str] | None = None


class ReviewQueueResponse(BaseModel):
    cards: list[ReviewCardItem]
    due: int
    new_ready: int
    total_words: int


class UndoReviewResponse(BaseModel):
    ok: bool
    card: ReviewCardItem
    due: int


class ReviewClozeResponse(BaseModel):
    sentence: str | None = None
    surface: str | None = None
    cached: bool


class ReviewResultResponse(BaseModel):
    review_id: int
    card_id: int
    due_at: str
    last_review: str
    interval_days: float
    stability: float
    difficulty: float
    state: str
    reps: int
    lapses: int
    retrievability: float
    leech: bool
    stage: str
    preview: dict[str, str]
