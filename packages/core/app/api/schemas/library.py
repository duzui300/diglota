"""Pydantic schemas for library, article reading, progress, and stats routes."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .common import (
    ArticleCoverage,
    ArticleStats,
    FocusPairItem,
    FrequentLookupItem,
    OkResponse,
)

__all__ = [
    "Activity30dDay",
    "ActivityDay",
    "ArticleBlock",
    "ArticleDetailResponse",
    "ArticleProgress",
    "DeleteArticleResponse",
    "GrammarItem",
    "KnownStagesInfo",
    "LibraryArticleSummary",
    "LibraryResponse",
    "NextLessonRef",
    "OkResponse",
    "ProgressBody",
    "SpanAnnotation",
    "SpanItem",
    "StatsArticleItem",
    "StatsResponse",
    "StreakInfo",
    "VocabAnchorItem",
]


class ProgressBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position: float | None = Field(default=None, ge=0.0, le=1.0)
    seconds: int = Field(default=0, ge=0, le=86_400)
    completed: bool = False


class ArticleProgress(BaseModel):
    slug: str | None = None
    position: float = 0.0
    completed: bool | None = None
    completed_at: str | None = None
    last_opened_at: str | None = None
    seconds_spent: int = 0
    language_pair: str | None = None


class SpanAnnotation(BaseModel):
    base: str
    aid: str
    start: int
    end: int


class SpanItem(BaseModel):
    lang: str
    text: str
    gloss: str | None = None
    bold: bool | None = None
    target: bool | None = None
    annotations: list[SpanAnnotation] | None = None
    tokens: list[tuple[int, int]] | None = None


class ArticleBlock(BaseModel):
    kind: str
    spans: list[SpanItem] = Field(default_factory=list)
    level: int | None = None


class KnownStagesInfo(BaseModel):
    lemmas: dict[str, str]
    stems: dict[str, str]
    due_lemmas: list[str]
    due_stems: list[str]


class NextLessonRef(BaseModel):
    slug: str
    title: str


class LibraryArticleSummary(BaseModel):
    model_config = ConfigDict(extra="ignore")

    slug: str
    title: str
    author: str | None = None
    url: str | None = None
    preview: str | None = None
    date: str | None = None
    day: int | None = None
    level: str | None = None
    weave: str | None = None
    register_: str | None = Field(default=None, alias="register")
    language_pair: str | None = None
    base_lang: str | None = None
    target_lang: str | None = None
    source: str | None = None
    shelf: str | None = None
    shelf_description: str | None = None
    imported: bool = False
    focus_count: int = 0
    stats: ArticleStats
    coverage: ArticleCoverage | None = None
    progress: ArticleProgress | None = None


class LibraryResponse(BaseModel):
    articles: list[LibraryArticleSummary]
    words: int
    due: int
    worth_saving: list[FrequentLookupItem]


class GrammarItem(BaseModel):
    title: str | None = None
    example: str | None = None
    explanation: str | None = None


class VocabAnchorItem(BaseModel):
    term: str
    gloss: str | None = None
    examples: list[str] = Field(default_factory=list)
    reading: str | None = None
    hanja: str | None = None


class ArticleDetailResponse(LibraryArticleSummary):
    blocks: list[ArticleBlock]
    focus: list[FocusPairItem]
    known: list[str]
    known_stages: KnownStagesInfo
    next_lesson: NextLessonRef | None = None
    vocab: list[VocabAnchorItem] = Field(default_factory=list)
    grammar: list[GrammarItem | str] = Field(default_factory=list)


class DeleteArticleResponse(BaseModel):
    slug: str
    removed: str
    articles: int
    words_kept: int


class StreakInfo(BaseModel):
    current: int
    longest: int


class ActivityDay(BaseModel):
    day: str
    reads: int
    reviews: int
    words_read: float = 0.0
    events: int = 0


class Activity30dDay(BaseModel):
    day: str
    reads: int
    reviews: int


class StatsArticleItem(BaseModel):
    slug: str
    title: str
    completed: bool
    scroll_pct: float
    target_words: int
    updated_at: str | None = None


class StatsResponse(BaseModel):
    words: int
    stages: dict[str, int]
    due: int
    reviews_today: int
    reviews_total: int
    articles_completed: int
    streak: StreakInfo
    activity: list[ActivityDay]
    articles_total: int
    articles_finished: int
    articles_started: int
    target_words_read: int
    words_saved: int
    due_today: int
    streak_days: int
    activity_30d: list[Activity30dDay]
    frequent_lookups: list[FrequentLookupItem]
    articles: list[StatsArticleItem]
