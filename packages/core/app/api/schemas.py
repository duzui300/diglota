"""Pydantic request schemas for all HTTP endpoints."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from .. import srs


class ShareBody(BaseModel):
    text: str
    creator: str = ""
    slug: str | None = None


class ProgressBody(BaseModel):
    position: float | None = None
    seconds: int = 0
    completed: bool = False


class LookupWordBody(BaseModel):
    term: str
    sentence: str = ""
    slug: str | None = None
    deep: bool = False
    fresh: bool = False


class SaveWordBody(BaseModel):
    term: str
    gloss: str | None = None
    lemma: str | None = None
    pos: str | None = None
    note: str | None = None
    reading: str | None = None
    hanja: str | None = None
    ipa: str | None = None
    pronunciation_note: str | None = None
    article_slug: str | None = None
    context: str | None = None


class UpdateWordBody(BaseModel):
    gloss: str | None = None
    pos: str | None = None
    context: str | None = None
    note: str | None = None
    reading: str | None = None
    hanja: str | None = None
    ipa: str | None = None
    pronunciation_note: str | None = None


class ReviewBody(BaseModel):
    rating: str | int
    elapsed_ms: int = 0

    @field_validator("rating")
    @classmethod
    def _validate_rating(cls, value: str | int) -> str:
        code = srs.normalize_rating(value)
        return srs.RATING_NAMES[code]


class UndoReviewBody(BaseModel):
    review_id: int


class ClozeBody(BaseModel):
    word: str
    sentence: str


class ImportBody(BaseModel):
    url: str | None = None
    html: str | None = Field(default=None, max_length=4 * 1024 * 1024)
    text: str | None = Field(default=None, max_length=500_000)
    source_url: str | None = Field(default=None, max_length=2048)
    title_hint: str | None = Field(default=None, max_length=400)
    level: str | None = None
    ratio: float | None = None
    weave: str | None = None


class InspectBody(BaseModel):
    url: str | None = None
    html: str | None = Field(default=None, max_length=4 * 1024 * 1024)
    text: str | None = Field(default=None, max_length=500_000)
    source_url: str | None = Field(default=None, max_length=2048)
    title_hint: str | None = Field(default=None, max_length=400)


class ExtractFileBody(BaseModel):
    filename: str
    content_base64: str


class ExplainBody(BaseModel):
    text: str
    sentence: str = ""
    question: str | None = None


class TranslateBody(BaseModel):
    text: str
    target: str = "Spanish"


class SettingsBody(BaseModel):
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    lookup_llm_base_url: str | None = None
    lookup_llm_api_key: str | None = None
    lookup_llm_model: str | None = None
    weave_llm_base_url: str | None = None
    weave_llm_api_key: str | None = None
    weave_llm_model: str | None = None
    active_pair: str | None = None
    tts_provider: str | None = None
    tts_base_url: str | None = None
    tts_api_key: str | None = None
    tts_model: str | None = None
    tts_voices: dict[str, dict[str, str]] | str | None = None


SettingsPatch = SettingsBody


class TTSSpeakBody(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    role: str = Field(default="target", pattern="^(target|base)$")
    voice: str | None = Field(default=None, max_length=160)
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    lang: str | None = Field(default=None, max_length=32)
    response_format: str = Field(default="mp3", max_length=16)


class TTSTestBody(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None
    voice: str | None = None
    lang: str | None = None
    text: str | None = Field(default=None, max_length=500)


class TestSettingsBody(BaseModel):
    role: str = Field(default="default", pattern="^(default|lookup|weave)$")
    base_url: str | None = None
    api_key: str | None = None
    model: str | None = None


class PreviewBody(BaseModel):
    level: str | None = None
    ratio: float | None = None
    weave: str | None = None
    subject: str | None = None


class ImportPairBody(BaseModel):
    active_pair: str = Field(min_length=3, max_length=32)
