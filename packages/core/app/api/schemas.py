"""Pydantic request and response schemas for all HTTP endpoints."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .. import srs

# ------------------------------------------------------------------ requests --


class ShareBody(BaseModel):
    text: str = Field(min_length=1, max_length=2_000_000)
    creator: str = Field(default="", max_length=200)
    slug: str | None = Field(default=None, max_length=120)


class ProgressBody(BaseModel):
    position: float | None = Field(default=None, ge=0.0, le=1.0)
    seconds: int = Field(default=0, ge=0, le=86_400)
    completed: bool = False


class LookupWordBody(BaseModel):
    term: str = Field(min_length=1, max_length=200)
    sentence: str = Field(default="", max_length=4000)
    slug: str | None = Field(default=None, max_length=200)
    pair: str | None = Field(default=None, max_length=64)
    deep: bool = False
    fresh: bool = False


class ContextRunItem(BaseModel):
    role: Literal["base", "target"]
    text: str = Field(min_length=1, max_length=2000)


class SaveWordBody(BaseModel):
    term: str = Field(min_length=1, max_length=200)
    gloss: str | None = Field(default=None, max_length=1000)
    lemma: str | None = Field(default=None, max_length=200)
    pos: str | None = Field(default=None, max_length=100)
    note: str | None = Field(default=None, max_length=2000)
    reading: str | None = Field(default=None, max_length=300)
    hanja: str | None = Field(default=None, max_length=200)
    ipa: str | None = Field(default=None, max_length=200)
    pronunciation_note: str | None = Field(default=None, max_length=1000)
    article_slug: str | None = Field(default=None, max_length=200)
    context: str | None = Field(default=None, max_length=4000)
    context_runs: list[ContextRunItem] | None = Field(default=None, max_length=200)

    @field_validator("term")
    @classmethod
    def _validate_term_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("term must not be blank")
        return value


class UpdateWordBody(BaseModel):
    gloss: str | None = Field(default=None, max_length=1000)
    pos: str | None = Field(default=None, max_length=100)
    context: str | None = Field(default=None, max_length=4000)
    note: str | None = Field(default=None, max_length=2000)
    reading: str | None = Field(default=None, max_length=300)
    hanja: str | None = Field(default=None, max_length=200)
    ipa: str | None = Field(default=None, max_length=200)
    pronunciation_note: str | None = Field(default=None, max_length=1000)


class ReviewBody(BaseModel):
    rating: str | int
    elapsed_ms: int = Field(default=0, ge=0, le=3_600_000)

    @field_validator("rating")
    @classmethod
    def _validate_rating(cls, value: str | int) -> str:
        code = srs.normalize_rating(value)
        return srs.RATING_NAMES[code]


class UndoReviewBody(BaseModel):
    review_id: int = Field(ge=1)


class ClozeBody(BaseModel):
    word: str = Field(min_length=1, max_length=200)
    sentence: str = Field(min_length=1, max_length=4000)

    @field_validator("word", "sentence")
    @classmethod
    def _validate_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class ImportBody(BaseModel):
    url: str | None = Field(default=None, max_length=2048)
    html: str | None = Field(default=None, max_length=4 * 1024 * 1024)
    text: str | None = Field(default=None, max_length=500_000)
    source_url: str | None = Field(default=None, max_length=2048)
    title_hint: str | None = Field(default=None, max_length=400)
    level: str | None = Field(default=None, max_length=32)
    ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    weave: str | None = Field(default=None, max_length=64)
    language_pair: str | None = Field(default=None, max_length=64)


class InspectBody(BaseModel):
    url: str | None = Field(default=None, max_length=2048)
    html: str | None = Field(default=None, max_length=4 * 1024 * 1024)
    text: str | None = Field(default=None, max_length=500_000)
    source_url: str | None = Field(default=None, max_length=2048)
    title_hint: str | None = Field(default=None, max_length=400)


class ExtractFileBody(BaseModel):
    filename: str = Field(min_length=1, max_length=512)
    content_base64: str = Field(min_length=1, max_length=30_000_000)

    @field_validator("filename", "content_base64")
    @classmethod
    def _validate_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class ExplainBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    sentence: str = Field(default="", max_length=4000)
    question: str | None = Field(default=None, max_length=1000)
    slug: str | None = Field(default=None, max_length=200)
    pair: str | None = Field(default=None, max_length=64)


class TranslateBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    target: str = Field(default="Spanish", max_length=64)
    slug: str | None = Field(default=None, max_length=200)
    pair: str | None = Field(default=None, max_length=64)


class SettingsBody(BaseModel):
    llm_base_url: str | None = Field(default=None, max_length=2048)
    llm_api_key: str | None = Field(default=None, max_length=512)
    llm_model: str | None = Field(default=None, max_length=200)
    lookup_llm_base_url: str | None = Field(default=None, max_length=2048)
    lookup_llm_api_key: str | None = Field(default=None, max_length=512)
    lookup_llm_model: str | None = Field(default=None, max_length=200)
    weave_llm_base_url: str | None = Field(default=None, max_length=2048)
    weave_llm_api_key: str | None = Field(default=None, max_length=512)
    weave_llm_model: str | None = Field(default=None, max_length=200)
    active_pair: str | None = Field(default=None, max_length=64)
    tts_provider: str | None = Field(default=None, max_length=64)
    tts_base_url: str | None = Field(default=None, max_length=2048)
    tts_api_key: str | None = Field(default=None, max_length=512)
    tts_model: str | None = Field(default=None, max_length=200)
    tts_voices: dict[str, dict[str, str]] | str | None = None


SettingsPatch = SettingsBody


class TTSSpeakBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    role: str = Field(default="target", pattern="^(target|base)$")
    voice: str | None = Field(default=None, max_length=160)
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    lang: str | None = Field(default=None, max_length=32)
    pair: str | None = Field(default=None, max_length=64)
    response_format: str = Field(default="mp3", max_length=16)


class TTSTestBody(BaseModel):
    provider: str | None = Field(default=None, max_length=64)
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: str | None = Field(default=None, max_length=512)
    model: str | None = Field(default=None, max_length=200)
    role: str = Field(default="target", pattern="^(target|base)$")
    voice: str | None = Field(default=None, max_length=160)
    lang: str | None = Field(default=None, max_length=32)
    text: str | None = Field(default=None, max_length=500)


class TestSettingsBody(BaseModel):
    role: str = Field(default="default", pattern="^(default|lookup|weave)$")
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: str | None = Field(default=None, max_length=512)
    model: str | None = Field(default=None, max_length=200)


class PreviewBody(BaseModel):
    level: str | None = Field(default=None, max_length=32)
    ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    weave: str | None = Field(default=None, max_length=64)
    subject: str | None = Field(default=None, max_length=200)


class ImportPairBody(BaseModel):
    active_pair: str = Field(min_length=3, max_length=32)


# ----------------------------------------------------------------- responses --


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


class QuitResponse(BaseModel):
    stopping: bool


class StatusLLMSubInfo(BaseModel):
    ready: bool
    model: str | None = None
    override: bool


class StatusLLMInfo(BaseModel):
    ready: bool
    model: str | None = None
    base_url: str | None = None
    from_: str | None = Field(default=None, alias="from")
    lookup: StatusLLMSubInfo
    weave: StatusLLMSubInfo

    model_config = ConfigDict(populate_by_name=True)


class StatusTTSInfo(BaseModel):
    provider: str
    ready: bool
    model: str | None = None
    base_url: str | None = None
    voices: dict[str, dict[str, str]] = Field(default_factory=dict)


class StatusResponse(BaseModel):
    env_file: str | None = None
    corpus_dir: str
    corpus_present: bool
    llm: StatusLLMInfo
    tts: StatusTTSInfo
    language_pair: str
    app: str
    version: str
    mode: str
    articles: int
    words: int
    due: int
    new_ready: int
    language: LanguagePairInfo
    active_pair: str
    languages: list[LanguagePairInfo]
    profiles: list[LanguageProfileInfo]


class LanguagesResponse(BaseModel):
    active: str
    pairs: list[LanguagePairInfo]
    profiles: list[LanguageProfileInfo]


class LLMRoleSettings(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    base_url: str
    model: str
    ready: bool
    local: bool
    key_set: bool
    key_hint: str
    from_: str | None = Field(default=None, alias="from")
    effective_base_url: str | None = None
    effective_model: str | None = None
    override: bool | None = None
    effective_key_set: bool | None = None


class TTSSettingsInfo(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    provider: str
    base_url: str
    model: str
    ready: bool
    local: bool
    key_set: bool
    key_hint: str
    voices: dict[str, dict[str, str]] = Field(default_factory=dict)
    from_: str | None = Field(default=None, alias="from")


class SettingsResponse(BaseModel):
    active_pair: str
    llm: LLMRoleSettings
    lookup_llm: LLMRoleSettings
    weave_llm: LLMRoleSettings
    tts: TTSSettingsInfo
    env_file: str | None = None
    settings_file: str


class SettingsTestResponse(BaseModel):
    ok: bool
    latency_ms: int
    model: str
    detail: str


class ResetClearedCounts(BaseModel):
    words: int
    articles: int
    reviews: int


class ResetKeptInfo(BaseModel):
    articles: int
    library: str


class ResetProgressResponse(BaseModel):
    cleared: ResetClearedCounts
    backup: str
    kept: ResetKeptInfo


class TTSVoiceItem(BaseModel):
    id: str
    name: str | None = None
    lang: str | None = None


class TTSPresetItem(BaseModel):
    id: str
    label: str
    base_url: str
    model: str
    local: bool
    default_voice: str = ""


class TTSCacheStats(BaseModel):
    files: int
    bytes: int
    max_bytes: int


class TTSVoicesResponse(BaseModel):
    provider: str
    ready: bool
    model: str
    voices: list[TTSVoiceItem]
    saved_voices: dict[str, dict[str, str]]
    presets: list[TTSPresetItem]
    cache: TTSCacheStats
    reachable: bool = True
    error: str | None = None
    fallback_used: bool = False
    latency_ms: int | None = None


class TTSCacheClearResponse(BaseModel):
    cleared_files: int
    cleared_bytes: int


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


class ArticleProgress(BaseModel):
    slug: str | None = None
    position: float = 0.0
    completed: bool | None = None
    completed_at: str | None = None
    last_opened_at: str | None = None
    seconds_spent: int = 0
    language_pair: str | None = None


class FocusPairItem(BaseModel):
    es: str | None = None
    en: str | None = None
    count: int = 1
    reading: str | None = None
    hanja: str | None = None


class SpanItem(BaseModel):
    lang: str
    text: str
    gloss: str | None = None
    bold: bool | None = None
    target: bool | None = None
    annotations: list[dict[str, Any]] | None = None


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


class FrequentLookupItem(BaseModel):
    term: str
    lemma: str
    gloss: str | None = None
    lookups: int | None = None
    count: int | None = None
    times: int | None = None
    article_slug: str | None = None
    context: str | None = None


class LibraryResponse(BaseModel):
    articles: list[LibraryArticleSummary]
    words: int
    due: int
    worth_saving: list[FrequentLookupItem]


class GrammarItem(BaseModel):
    title: str | None = None
    example: str | None = None
    explanation: str | None = None


class ArticleDetailResponse(LibraryArticleSummary):
    blocks: list[ArticleBlock]
    focus: list[FocusPairItem]
    known: list[str]
    known_stages: KnownStagesInfo
    next_lesson: NextLessonRef | None = None
    vocab: list[dict[str, Any]] = Field(default_factory=list)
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


class WordLookupResponse(BaseModel):
    term: str
    lemma: str | None = None
    display: str | None = None
    gloss: str | None = None
    pos: str | None = None
    sense: str | None = None
    note: str | None = None
    note_from: str | None = None
    reading: str | None = None
    hanja: str | None = None
    ipa: str | None = None
    pronunciation_note: str | None = None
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
    count: int


class LookupsResponse(BaseModel):
    words: list[FrequentLookupItem]


class SavedWordItem(BaseModel):
    id: int
    lemma: str
    term: str
    gloss: str | None = None
    pos: str | None = None
    note: str | None = None
    reading: str | None = None
    hanja: str | None = None
    ipa: str | None = None
    pronunciation_note: str | None = None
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


class ReviewCardItem(BaseModel):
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
    gloss: str | None = None
    pos: str | None = None
    note: str | None = None
    reading: str | None = None
    hanja: str | None = None
    ipa: str | None = None
    pronunciation_note: str | None = None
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


class ExplainResponse(BaseModel):
    explanation: str


class TranslateResponse(BaseModel):
    translation: str


class ImportJobResponse(BaseModel):
    job_id: str
    status: str
    queued: bool


class ImportInspectResponse(BaseModel):
    ok: bool
    title: str
    byline: str | None = None
    lang: str | None = None
    canonical_url: str | None = None
    source_url: str | None = None
    words: int
    paragraphs: int
    headings: int
    excerpt: str
    plain_text: str
    warnings: list[str]
    dropped_citations: int


class ExtractedChapter(BaseModel):
    index: int
    title: str
    words: int
    preview: str
    text: str


class ImportExtractResponse(BaseModel):
    title: str
    kind: str
    is_diglot: bool = False
    chapters: list[ExtractedChapter]


class LevelOption(BaseModel):
    code: str
    name: str
    grammar: str
    vocabulary: str
    gloss_rate: str
    suggested_ratio: float


class WeaveOption(BaseModel):
    code: str
    name: str
    summary: str | None = None
    blurb: str | None = None
    example: str | None = None


class AmountOption(BaseModel):
    label: str
    ratio: float
    note: str


class ImportOptionsResponse(BaseModel):
    levels: list[LevelOption]
    weaves: list[WeaveOption]
    amounts: list[AmountOption]
    min_ratio: float
    max_ratio: float
    default_level: str
    default_weave: str


class ImportPairResponse(BaseModel):
    ok: bool
    active_pair: str
    language: LanguagePairInfo


class ImportPreviewResponse(BaseModel):
    level: str
    ratio: float
    weave: str
    weave_name: str
    description: str


class TransferInspectResponse(BaseModel):
    ok: bool
    error: str | None = None
    share: dict[str, Any]
    intact: bool | None = None
    foreign_format: bool
    title: str
    author: str | None = None
    url: str | None = None
    preview: str | None = None
    level: str | None = None
    language_pair: str | None = None
    stats: ArticleStats
    suggested_filename: str
    teaches: list[FocusPairItem]
    anchor_count: int
    grammar_count: int
    duplicate: dict[str, Any] | None = None
    known: ArticleCoverage | None = None


class TransferImportResponse(BaseModel):
    slug: str
    title: str
    report: TransferInspectResponse


class JobResponse(BaseModel):
    id: str
    kind: str
    title: str
    status: str
    step: str
    done: int
    total: int
    detail: str
    fraction: float
    error: str | None = None
    error_code: str | None = None
    status_code: int | None = None
    retryable: bool = False
    suggest_extension: bool = False
    retry_params: dict[str, Any] | None = None
    language_pair: str | None = None
    request_id: str | None = None
    created_at: float
    finished_at: float | None = None
    elapsed: float
    result: dict[str, Any] | None = None


class JobsListResponse(BaseModel):
    jobs: list[JobResponse]
    active: int


class JobCancelResponse(BaseModel):
    cancelled: bool
