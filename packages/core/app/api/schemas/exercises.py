"""Pydantic schemas for tutor explanation and sentence translation routes."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ExplainBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=8000)
    sentence: str = Field(default="", max_length=4000)
    question: str | None = Field(default=None, max_length=1000)
    slug: str | None = Field(default=None, max_length=200)
    pair: str | None = Field(default=None, max_length=64)

    @field_validator("text")
    @classmethod
    def _validate_text_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must not be blank")
        return value


class TranslateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=8000)
    target: str | None = Field(default=None, max_length=64)
    slug: str | None = Field(default=None, max_length=200)
    pair: str | None = Field(default=None, max_length=64)

    @field_validator("text")
    @classmethod
    def _validate_text_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must not be blank")
        return value


class ExplainResponse(BaseModel):
    explanation: str


class TranslateResponse(BaseModel):
    translation: str
