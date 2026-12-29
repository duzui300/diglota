"""Pydantic schemas for TTS proxy endpoints."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class TTSSpeakBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=4000)
    role: str = Field(default="target", pattern="^(target|base)$")
    voice: str | None = Field(default=None, max_length=160)
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    lang: str | None = Field(default=None, max_length=32)
    pair: str | None = Field(default=None, max_length=64)
    response_format: str = Field(default="mp3", max_length=16)


class TTSTestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str | None = Field(default=None, max_length=64)
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: str | None = Field(default=None, max_length=512)
    model: str | None = Field(default=None, max_length=200)
    role: str = Field(default="target", pattern="^(target|base)$")
    voice: str | None = Field(default=None, max_length=160)
    lang: str | None = Field(default=None, max_length=32)
    text: str | None = Field(default=None, max_length=500)


class TTSVoicesProbeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str | None = Field(default=None, max_length=64)
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: str | None = Field(default=None, max_length=512)
    refresh: bool = False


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
    saved_voices: dict[str, dict[str, str] | dict[str, dict[str, str]]]
    presets: list[TTSPresetItem]
    samples: dict[str, str] = Field(default_factory=dict)
    cache: TTSCacheStats
    reachable: bool = True
    error: str | None = None
    fallback_used: bool = False
    latency_ms: int | None = None


class TTSCacheClearResponse(BaseModel):
    cleared_files: int
    cleared_bytes: int
