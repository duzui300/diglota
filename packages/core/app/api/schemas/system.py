"""Pydantic schemas for system, status, language-pair, settings, and reset routes."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from .common import LanguagePairInfo, LanguageProfileInfo

TTSVoicesMap = dict[str, dict[str, str]] | dict[str, dict[str, dict[str, str]]]


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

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
    tts_voices: TTSVoicesMap | str | None = None


SettingsPatch = SettingsBody


class TestSettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str = Field(default="default", pattern="^(default|lookup|weave)$")
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: str | None = Field(default=None, max_length=512)
    model: str | None = Field(default=None, max_length=200)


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
    voices: TTSVoicesMap = Field(default_factory=dict)


class LanguageProfileStub(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    name: str


class ReadingAidSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    kind: str
    default_mode: str
    applies_to: str
    modes: list[str]


class LanguageProfileSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    name: str
    native_name: str
    script: str
    direction: str
    word_spaced: bool
    min_word_length: int
    min_stem_length: int
    min_source_length: int
    tts_locales: list[str] = Field(default_factory=list)
    tts_rate: float
    reading_aids: list[ReadingAidSummary] = Field(default_factory=list)


class LanguagePairSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    aliases: list[str] = Field(default_factory=list)
    base_code: str
    target_code: str
    base: LanguageProfileStub
    target: LanguageProfileStub


class StarterPresetInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    level: str
    title: str
    summary: str
    text: str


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
    languages: list[LanguagePairSummary]
    profiles: list[LanguageProfileSummary]
    starter_pairs: list[str] = Field(default_factory=list)
    starter_presets: dict[str, list[StarterPresetInfo]] = Field(default_factory=dict)


class LanguagesResponse(BaseModel):
    active: str
    pairs: list[LanguagePairInfo]
    profiles: list[LanguageProfileInfo]
    starter_presets: dict[str, list[StarterPresetInfo]] = Field(default_factory=dict)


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
    voices: TTSVoicesMap = Field(default_factory=dict)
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
