"""Pydantic schemas for tutor explanation and sentence translation routes."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ExplainBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    sentence: str = Field(default="", max_length=4000)
    question: str | None = Field(default=None, max_length=1000)
    slug: str | None = Field(default=None, max_length=200)
    pair: str | None = Field(default=None, max_length=64)


class TranslateBody(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    target: str | None = Field(default=None, max_length=64)
    slug: str | None = Field(default=None, max_length=200)
    pair: str | None = Field(default=None, max_length=64)


class ExplainResponse(BaseModel):
    explanation: str


class TranslateResponse(BaseModel):
    translation: str
