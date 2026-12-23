"""SQLite connection management, BEGIN IMMEDIATE transactions, and maintenance."""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..languages import fold_text
from .migrations import migrate


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def days_ago(days: int) -> str:
    """The date ``days`` days back, as ``YYYY-MM-DD``."""
    return (datetime.now(UTC).date() - timedelta(days=max(days, 0))).isoformat()


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class Database:
    """Thread-local SQLite pool with explicit ``BEGIN IMMEDIATE`` write transactions.

    Tracking every opened connection lets :meth:`close` cleanly release WAL/SHM
    handles across all worker threads on shutdown (critical on Windows).
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._lock = threading.Lock()
        self._conns: list[tuple[sqlite3.Connection, threading.RLock]] = []
        self._generation = 0

        bootstrap = self._connect()
        try:
            migrate(bootstrap, self.path)
        finally:
            bootstrap.close()

    def _connect(self) -> sqlite3.Connection:
        # isolation_level=None enables explicit BEGIN IMMEDIATE transactions
        # in write(), eliminating WAL read-to-write lock upgrade deadlocks.
        # check_same_thread=False lets close() release every worker thread's
        # handle during shutdown while normal access stays thread-local.
        conn = sqlite3.connect(self.path, timeout=15, isolation_level=None, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.create_function(
            "diglot_fold",
            1,
            lambda value: fold_text(str(value)) if value is not None else "",
            deterministic=True,
        )
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        conn, _ = self._thread_conn()
        return conn

    def _thread_conn(self) -> tuple[sqlite3.Connection, threading.RLock]:
        gen = self._generation
        conn = getattr(self._local, "conn", None)
        conn_lock = getattr(self._local, "conn_lock", None)
        if conn is None or conn_lock is None or getattr(self._local, "gen", -1) != gen:
            conn = self._connect()
            conn_lock = threading.RLock()
            self._local.conn = conn
            self._local.conn_lock = conn_lock
            self._local.gen = gen
            self._local.tx_depth = 0
            with self._lock:
                self._conns.append((conn, conn_lock))
        return conn, conn_lock

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """An explicit ``BEGIN IMMEDIATE`` write transaction (nest-safe)."""
        conn, conn_lock = self._thread_conn()
        with conn_lock:
            depth = getattr(self._local, "tx_depth", 0)
            if depth == 0:
                conn.execute("BEGIN IMMEDIATE")
            self._local.tx_depth = depth + 1
            try:
                yield conn
            except BaseException:
                self._local.tx_depth = depth
                if depth == 0 and conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            else:
                self._local.tx_depth = depth
                if depth == 0 and conn.in_transaction:
                    conn.execute("COMMIT")

    def close(self) -> None:
        """Close every thread's SQLite connection safely after draining in-flight writes."""
        with self._lock:
            self._generation += 1
            conns = list(self._conns)
            self._conns.clear()
        for conn, conn_lock in conns:
            with conn_lock:
                try:
                    conn.execute("PRAGMA optimize")
                except Exception:
                    pass
                try:
                    conn.close()
                except Exception:
                    pass
        self._local.conn = None
        self._local.conn_lock = None
        self._local.gen = -1
        self._local.tx_depth = 0

    def reset(self, keep_words: bool = False) -> None:
        """Clear accumulated study history while keeping the corpus files intact."""
        tables = [
            "cards", "reviews", "events", "article_progress", "cache", "lookups", "lookup_stats", "jobs",
        ]
        if not keep_words:
            tables.append("words")
        with self.write() as conn:
            for table in tables:
                conn.execute(f"DELETE FROM {table}")

    def backup(self, folder: Path) -> Path:
        """Take a consistent online SQLite backup (WAL included)."""
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = folder / f"diglot-{stamp}.db"
        destination = sqlite3.connect(target)
        try:
            with destination:
                self.conn.backup(destination)
        finally:
            destination.close()
        return target

    def forget_article(self, slug: str, *, language_pair: str | None = None) -> None:
        """Drop per-article progress when a lesson is removed from the library."""
        with self.write() as conn:
            if language_pair:
                conn.execute(
                    "DELETE FROM article_progress WHERE language_pair = ? AND slug = ?",
                    (language_pair, slug),
                )
            else:
                conn.execute("DELETE FROM article_progress WHERE slug = ?", (slug,))
