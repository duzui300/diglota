"""Pydantic schemas for import and lesson transfer/sharing routes."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .common import ArticleCoverage, ArticleStats, FocusPairItem, LanguagePairInfo


class ShareBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2_000_000)
    creator: str = Field(default="", max_length=200)
    slug: str | None = Field(default=None, max_length=120)


class ImportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str | None = Field(default=None, max_length=2048)
    html: str | None = Field(default=None, max_length=4 * 1024 * 1024)
    text: str | None = Field(default=None, max_length=500_000)
    source_url: str | None = Field(default=None, max_length=2048)
    title_hint: str | None = Field(default=None, max_length=400)
    byline_hint: str | None = Field(default=None, max_length=200)
    level: str | None = Field(default=None, max_length=32)
    ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    weave: str | None = Field(default=None, max_length=64)
    language_pair: str | None = Field(default=None, max_length=64)


class InspectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str | None = Field(default=None, max_length=2048)
    html: str | None = Field(default=None, max_length=4 * 1024 * 1024)
    text: str | None = Field(default=None, max_length=500_000)
    source_url: str | None = Field(default=None, max_length=2048)
    title_hint: str | None = Field(default=None, max_length=400)


class ExtractFileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=512)
    content_base64: str = Field(min_length=1, max_length=30_000_000)

    @field_validator("filename", "content_base64")
    @classmethod
    def _validate_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class PreviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: str | None = Field(default=None, max_length=32)
    ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    weave: str | None = Field(default=None, max_length=64)
    subject: str | None = Field(default=None, max_length=200)


class ImportPairBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    active_pair: str = Field(min_length=3, max_length=32)
    level: str | None = Field(default=None, max_length=32)
    ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    weave: str | None = Field(default=None, max_length=64)
    subject: str | None = Field(default=None, max_length=200)


class ImportJobResponse(BaseModel):
    job_id: str
    status: str
    queued: bool


class ImportDuplicateMatch(BaseModel):
    slug: str
    title: str
    match: str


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
    duplicate: ImportDuplicateMatch | None = None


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


class ImportPreviewResponse(BaseModel):
    level: str
    ratio: float
    weave: str
    weave_name: str
    description: str


class ImportPairResponse(BaseModel):
    ok: bool
    active_pair: str
    language: LanguagePairInfo
    weave_ready: bool
    options: ImportOptionsResponse
    preview: ImportPreviewResponse | None = None


class TransferShareInfo(BaseModel):
    format: str = ""
    creator: str = ""
    created: str = ""
    origin: str = ""
    digest: str = ""


class TransferInspectResponse(BaseModel):
    ok: bool
    error: str | None = None
    share: TransferShareInfo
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
    duplicate: ImportDuplicateMatch | None = None
    known: ArticleCoverage | None = None


class TransferImportResponse(BaseModel):
    slug: str
    title: str
    report: TransferInspectResponse
