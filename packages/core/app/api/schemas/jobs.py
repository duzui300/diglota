"""Pydantic schemas for background job routes."""

from __future__ import annotations

from pydantic import BaseModel

from .common import OkResponse

__all__ = [
    "JobCancelResponse",
    "JobResponse",
    "JobResult",
    "JobResultAnchors",
    "JobResultRequested",
    "JobResultUsage",
    "JobRetryParams",
    "JobsListResponse",
    "OkResponse",
]


class JobRetryParams(BaseModel):
    url: str | None = None
    html: str | None = None
    text: str | None = None
    source_url: str | None = None
    title_hint: str | None = None
    byline_hint: str | None = None
    level: str | None = None
    ratio: float | None = None
    weave: str | None = None
    language_pair: str | None = None


class JobResultAnchors(BaseModel):
    vocab: int = 0
    grammar: int = 0


class JobResultRequested(BaseModel):
    level: str | None = None
    level_name: str | None = None
    target_ratio: float | None = None


class JobResultUsage(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    llm_calls: int = 0
    cache_hits: int = 0


class JobResult(BaseModel):
    ok: bool | None = None
    slug: str | None = None
    title: str | None = None
    author: str | None = None
    url: str | None = None
    path: str | None = None
    level: str | None = None
    weave: str | None = None
    weave_name: str | None = None
    language_pair: str | None = None
    focus: list[str] | None = None
    spanish_ratio: float | None = None
    target_ratio: float | None = None
    spread: float | None = None
    retained: float | None = None
    words: int | None = None
    paragraphs: int | None = None
    anchors: JobResultAnchors | None = None
    notes: list[str] | None = None
    headings: int | None = None
    requested: JobResultRequested | None = None
    level_estimated: bool | None = None
    reused: int | None = None
    usage: JobResultUsage | None = None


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
    retry_params: JobRetryParams | None = None
    language_pair: str | None = None
    request_id: str | None = None
    created_at: float
    finished_at: float | None = None
    elapsed: float
    result: JobResult | None = None


class JobsListResponse(BaseModel):
    jobs: list[JobResponse]
    active: int


class JobCancelResponse(BaseModel):
    cancelled: bool
