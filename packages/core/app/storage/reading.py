"""Reading progress, lookups, activity series, and summary stats."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from ..languages import DEFAULT_PAIR_ID
from .db import Database, now_iso


class ReadingRepo:
    def __init__(self, db: Database) -> None:
        self._db = db

    def log_lookup(
        self, *, term: str, lemma: str | None = None, gloss: str | None = None,
        article_slug: str | None = None, context: str | None = None,
        language_pair: str = DEFAULT_PAIR_ID,
    ) -> None:
        with self._db.write() as conn:
            conn.execute(
                """INSERT INTO lookups (term, lemma, gloss, article_slug, context, at, language_pair)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (term.strip(), (lemma or term).strip().lower(), gloss, article_slug, context,
                 now_iso(), language_pair),
            )

    def frequent_lookups(
        self, *, minimum: int = 2, limit: int = 12,
        skip: frozenset[str] | set[str] = frozenset(),
        language_pair: str | None = DEFAULT_PAIR_ID,
    ) -> list[dict[str, Any]]:
        pair_clause = " AND l.language_pair = ?" if language_pair else ""
        params: list[Any] = []
        if language_pair:
            params.append(language_pair)
        params += [minimum, limit * 4 if skip else limit]
        rows = self._db.conn.execute(
            f"""SELECT l.lemma, COUNT(*) AS times,
                       MAX(l.term) AS term, MAX(l.gloss) AS gloss,
                       MAX(l.context) AS context, MAX(l.article_slug) AS article_slug
                  FROM lookups l
                  LEFT JOIN words w ON w.lemma = l.lemma AND w.language_pair = l.language_pair
                 WHERE w.id IS NULL{pair_clause}
                 GROUP BY l.lemma
                HAVING times >= ?
                 ORDER BY times DESC, term ASC
                 LIMIT ?""",
            params,
        ).fetchall()
        out = [dict(r) for r in rows]
        if skip:
            lowered = {word.lower() for word in skip}
            out = [row for row in out if row["lemma"] not in lowered]
        return out[:limit]

    def lookup_count(self, lemma: str, *, language_pair: str = DEFAULT_PAIR_ID) -> int:
        return int(
            self._db.conn.execute(
                "SELECT COUNT(*) FROM lookups WHERE language_pair = ? AND lemma = ?",
                (language_pair, lemma.strip().lower()),
            ).fetchone()[0]
        )

    def progress_for(self, slug: str, *, language_pair: str = DEFAULT_PAIR_ID) -> dict[str, Any]:
        row = self._db.conn.execute(
            "SELECT * FROM article_progress WHERE language_pair = ? AND slug = ?",
            (language_pair, slug),
        ).fetchone()
        return dict(row) if row else {
            "slug": slug, "position": 0.0, "completed_at": None,
            "last_opened_at": None, "seconds_spent": 0, "language_pair": language_pair,
        }

    def all_progress(self, *, language_pair: str | None = DEFAULT_PAIR_ID) -> dict[str, dict[str, Any]]:
        if language_pair:
            rows = self._db.conn.execute(
                "SELECT * FROM article_progress WHERE language_pair = ?", (language_pair,)
            )
        else:
            rows = self._db.conn.execute("SELECT * FROM article_progress")
        return {r["slug"]: dict(r) for r in rows}

    def save_progress(
        self, slug: str, *, position: float | None = None,
        seconds: int = 0, completed: bool = False,
        language_pair: str = DEFAULT_PAIR_ID,
    ) -> None:
        stamp = now_iso()
        secs = max(0, int(seconds))
        with self._db.write() as conn:
            current = conn.execute(
                "SELECT position FROM article_progress WHERE language_pair = ? AND slug = ?",
                (language_pair, slug),
            ).fetchone()
            cur_pos = float(current["position"]) if current else 0.0
            conn.execute(
                """INSERT INTO article_progress
                   (language_pair, slug, position, completed_at, last_opened_at, seconds_spent)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(language_pair, slug) DO UPDATE SET
                       position       = excluded.position,
                       completed_at   = COALESCE(excluded.completed_at, article_progress.completed_at),
                       last_opened_at = excluded.last_opened_at,
                       seconds_spent  = article_progress.seconds_spent + ?""",
                (
                    language_pair,
                    slug,
                    position if position is not None else cur_pos,
                    stamp if completed else None,
                    stamp,
                    secs,
                    secs,
                ),
            )

    def log_event(
        self, kind: str, *, slug: str | None = None, amount: float = 0.0,
        language_pair: str = DEFAULT_PAIR_ID,
    ) -> None:
        with self._db.write() as conn:
            conn.execute(
                "INSERT INTO events (at, kind, slug, amount, language_pair) VALUES (?, ?, ?, ?, ?)",
                (now_iso(), kind, slug, amount, language_pair),
            )

    def activity(self, days: int = 30, *, language_pair: str = DEFAULT_PAIR_ID) -> list[dict[str, Any]]:
        since = (datetime.now(timezone.utc) - timedelta(days=days - 1)).date()
        buckets: dict[str, dict[str, Any]] = {}
        for row in self._db.conn.execute(
            "SELECT at, kind, amount FROM events WHERE at >= ? AND language_pair = ?",
            (since.isoformat(), language_pair),
        ):
            day = row["at"][:10]
            bucket = buckets.setdefault(day, {"reads": 0, "reviews": 0, "words_read": 0.0, "events": 0})
            bucket["events"] += 1
            if row["kind"] == "review":
                bucket["reviews"] += 1
            elif row["kind"] == "read":
                bucket["reads"] += 1
                bucket["words_read"] += row["amount"]
        out: list[dict[str, Any]] = []
        for offset in range(days):
            day = (since + timedelta(days=offset)).isoformat()
            bucket = buckets.get(day, {"reads": 0, "reviews": 0, "words_read": 0.0, "events": 0})
            out.append({"day": day, **bucket})
        return out

    def streak(self, *, language_pair: str = DEFAULT_PAIR_ID) -> dict[str, int]:
        days = {
            row[0]
            for row in self._db.conn.execute(
                "SELECT DISTINCT substr(at, 1, 10) FROM events WHERE language_pair = ?",
                (language_pair,),
            )
        }
        if not days:
            return {"current": 0, "longest": 0}
        today = datetime.now(timezone.utc).date()
        start = today if today.isoformat() in days else today - timedelta(days=1)
        current = 0
        cursor = start
        while cursor.isoformat() in days:
            current += 1
            cursor -= timedelta(days=1)
        ordered = sorted(days)
        longest = run = 1
        for previous, day in zip(ordered, ordered[1:]):
            gap = (datetime.fromisoformat(day) - datetime.fromisoformat(previous)).days
            run = run + 1 if gap == 1 else 1
            longest = max(longest, run)
        return {"current": current, "longest": max(longest, 1)}

    def stats(
        self, *, word_count: int, due_count: int,
        language_pair: str = DEFAULT_PAIR_ID,
    ) -> dict[str, Any]:
        stage_rows = self._db.conn.execute(
            """SELECT CASE
                          WHEN c.interval_days >= 21 THEN 'mature'
                          WHEN c.reps >= 1 AND c.interval_days >= 1 THEN 'young'
                          WHEN c.reps >= 1 OR c.state IN ('learning', 'relearning') THEN 'learning'
                          ELSE 'new'
                      END AS stage, COUNT(*) AS n
                 FROM cards c
                 JOIN words w ON w.id = c.word_id
                WHERE w.language_pair = ?
                GROUP BY stage""",
            (language_pair,),
        ).fetchall()
        stages = {r["stage"]: r["n"] for r in stage_rows}
        today = datetime.now(timezone.utc).date()
        today_start = today.isoformat()
        tomorrow_start = (today + timedelta(days=1)).isoformat()
        reviews_today = self._db.conn.execute(
            """SELECT COUNT(*)
                 FROM reviews r
                 JOIN cards c ON c.id = r.card_id
                 JOIN words w ON w.id = c.word_id
                WHERE w.language_pair = ? AND r.reviewed_at >= ? AND r.reviewed_at < ?""",
            (language_pair, today_start, tomorrow_start),
        ).fetchone()[0]
        total_reviews = self._db.conn.execute(
            """SELECT COUNT(*)
                 FROM reviews r
                 JOIN cards c ON c.id = r.card_id
                 JOIN words w ON w.id = c.word_id
                WHERE w.language_pair = ?""",
            (language_pair,),
        ).fetchone()[0]
        completed = self._db.conn.execute(
            "SELECT COUNT(*) FROM article_progress WHERE language_pair = ? AND completed_at IS NOT NULL",
            (language_pair,),
        ).fetchone()[0]
        return {
            "words": word_count,
            "stages": {k: stages.get(k, 0) for k in ("new", "learning", "young", "mature")},
            "due": due_count,
            "reviews_today": reviews_today,
            "reviews_total": total_reviews,
            "articles_completed": completed,
            "streak": self.streak(language_pair=language_pair),
            "activity": self.activity(30, language_pair=language_pair),
        }
