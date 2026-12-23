"""Operational persistence: AI cache and background jobs."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from ..languages import DEFAULT_PAIR_ID
from .db import Database, now_iso, parse_iso


class OpsRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def cache_get(self, key: str, *, max_age_seconds: int | None = None) -> Any | None:
        row = self._db.conn.execute(
            "SELECT value, created_at FROM cache WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            return None
        if max_age_seconds is not None:
            stored = parse_iso(row["created_at"])
            if stored is not None:
                age = (datetime.now(UTC) - stored).total_seconds()
                if age > max_age_seconds:
                    return None
        return json.loads(row["value"])

    def cache_put(self, key: str, value: Any) -> None:
        with self._db.write() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO cache (key, value, created_at) VALUES (?, ?, ?)",
                (key, json.dumps(value, ensure_ascii=False), now_iso()),
            )

    def cache_put_many(self, items: Sequence[tuple[str, Any]]) -> None:
        if not items:
            return
        stamp = now_iso()
        rows = [(key, json.dumps(value, ensure_ascii=False), stamp) for key, value in items]
        with self._db.write() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO cache (key, value, created_at) VALUES (?, ?, ?)",
                rows,
            )

    def cache_forget(self, key: str) -> None:
        with self._db.write() as conn:
            conn.execute("DELETE FROM cache WHERE key = ?", (key,))

    def save_job(self, job: dict[str, Any]) -> None:
        meta_fields: dict[str, Any] = {}
        for key in ("error_code", "status_code", "retryable", "suggest_extension", "retry_params", "request_id"):
            val = job.get(key)
            if val is not None and val is not False:
                meta_fields[key] = val
        payload = {
            **job,
            "language_pair": job.get("language_pair") or DEFAULT_PAIR_ID,
            "result": json.dumps(job.get("result"), ensure_ascii=False)
            if job.get("result") is not None else None,
            "meta": json.dumps(meta_fields, ensure_ascii=False) if meta_fields else None,
        }
        with self._db.write() as conn:
            conn.execute(
                """INSERT INTO jobs (id, kind, title, status, step, done, total, detail,
                                     error, result, created_at, finished_at, language_pair, meta)
                   VALUES (:id, :kind, :title, :status, :step, :done, :total, :detail,
                           :error, :result, :created_at, :finished_at, :language_pair, :meta)
                   ON CONFLICT(id) DO UPDATE SET
                       status = excluded.status, step = excluded.step,
                       done = excluded.done, total = excluded.total,
                       detail = excluded.detail, error = excluded.error,
                       result = excluded.result, finished_at = excluded.finished_at,
                       meta = excluded.meta""",
                payload,
            )

    def list_jobs(self, limit: int = 30, *, language_pair: str | None = None) -> list[dict[str, Any]]:
        if language_pair:
            rows = self._db.conn.execute(
                "SELECT * FROM jobs WHERE language_pair = ? ORDER BY created_at DESC LIMIT ?",
                (language_pair, limit),
            ).fetchall()
        else:
            rows = self._db.conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        out: list[dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            if data.get("result"):
                try:
                    data["result"] = json.loads(data["result"])
                except json.JSONDecodeError:
                    data["result"] = None
            raw_meta = data.pop("meta", None)
            if raw_meta:
                try:
                    parsed_meta = json.loads(raw_meta)
                    if isinstance(parsed_meta, dict):
                        for key in ("error_code", "status_code", "retryable", "suggest_extension", "retry_params", "request_id"):
                            if key in parsed_meta:
                                data[key] = parsed_meta[key]
                except json.JSONDecodeError:
                    pass
            out.append(data)
        return out

    def delete_job(self, job_id: str) -> None:
        with self._db.write() as conn:
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    def clear_finished_jobs(self) -> int:
        with self._db.write() as conn:
            cursor = conn.execute("DELETE FROM jobs WHERE status != 'running' AND status != 'queued'")
            return cursor.rowcount
