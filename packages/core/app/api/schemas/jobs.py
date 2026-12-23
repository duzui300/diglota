"""Pydantic schemas for background job routes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from .common import OkResponse

__all__ = [
    "JobCancelResponse",
    "JobResponse",
    "JobsListResponse",
    "OkResponse",
]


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
