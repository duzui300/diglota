"""Bounded LRU disk cache for synthesized TTS audio clips."""

from __future__ import annotations

import os
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path

from .presets import _FORMAT_MIME, _KNOWN_AUDIO_EXTS, _MIME_EXT, DEFAULT_CACHE_MAX_BYTES

_REPLACE_MAX_ATTEMPTS = 5
_REPLACE_BACKOFF_SECONDS = 0.01

_EvictionRecord = tuple[str | None, str, str, int, int]


def _replace_with_retry(src: Path, dst: Path) -> None:
    """Atomically replace ``dst`` with ``src``, retrying transient Windows PermissionError."""
    delay = _REPLACE_BACKOFF_SECONDS
    for attempt in range(_REPLACE_MAX_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt + 1 >= _REPLACE_MAX_ATTEMPTS:
                raise
            time.sleep(delay)
            delay *= 2.0


class TTSDiskCache:
    """Thread-safe bounded LRU disk cache with an in-memory OrderedDict index and lock-free I/O."""

    def __init__(self, cache_dir: Path, max_bytes: int = DEFAULT_CACHE_MAX_BYTES) -> None:
        self.cache_dir = Path(cache_dir)
        self.max_bytes = max(1024 * 64, int(max_bytes))
        self._lock = threading.Lock()
        self._initialized = False
        self._entries: OrderedDict[str, tuple[str, str, int]] = OrderedDict()
        self._entry_gen: dict[str, int] = {}
        self._total_bytes = 0
        self._generation = 0

    def _scan_dir_unlocked(self) -> list[tuple[float, str, str, str, int]]:
        if not self.cache_dir.is_dir():
            return []
        scanned: list[tuple[float, str, str, str, int]] = []
        try:
            items = list(self.cache_dir.iterdir())
        except OSError:
            return []
        for item in items:
            if not item.is_file() or item.name.startswith("."):
                continue
            ext = item.suffix.lstrip(".").lower()
            if ext not in _KNOWN_AUDIO_EXTS or not item.stem:
                continue
            try:
                st = item.stat()
            except OSError:
                continue
            scanned.append((st.st_mtime, item.stem, item.name, ext, st.st_size))
        scanned.sort(key=lambda row: row[0])
        return scanned

    def _merge_scanned_locked(
        self,
        scanned: list[tuple[float, str, str, str, int]],
        start_gen: int,
    ) -> None:
        merged: OrderedDict[str, tuple[str, str, int]] = OrderedDict()
        merged_gen: dict[str, int] = {}
        total = 0
        for _mtime, key, filename, ext, size in scanned:
            if key in self._entries:
                continue
            if key in merged:
                total -= merged[key][2]
            merged[key] = (filename, ext, size)
            merged_gen[key] = start_gen
            total += size
        for key, entry in self._entries.items():
            if key in merged:
                total -= merged[key][2]
                merged.pop(key, None)
            merged[key] = entry
            merged_gen[key] = self._entry_gen.get(key, start_gen)
            total += entry[2]
        self._entries = merged
        self._entry_gen = merged_gen
        self._total_bytes = total
        self._initialized = True

    def _ensure_initialized(self) -> None:
        with self._lock:
            if self._initialized:
                return
            start_gen = self._generation
        scanned = self._scan_dir_unlocked()
        with self._lock:
            if self._initialized or self._generation != start_gen:
                return
            self._merge_scanned_locked(scanned, start_gen)

    def _collect_evictions_locked(self, protected_key: str, gen: int) -> list[_EvictionRecord]:
        to_unlink: list[_EvictionRecord] = []
        while self._total_bytes > self.max_bytes and len(self._entries) > 1:
            evict_key = next(iter(self._entries))
            if evict_key == protected_key:
                break
            evict_filename, evict_ext, evict_size = self._entries.pop(evict_key)
            evict_gen = self._entry_gen.pop(evict_key, gen)
            self._total_bytes = max(0, self._total_bytes - evict_size)
            to_unlink.append((evict_key, evict_filename, evict_ext, evict_size, evict_gen))
        return to_unlink

    def _unlink_evicted(self, to_unlink: list[_EvictionRecord]) -> None:
        for unlink_key, evict_filename, evict_ext, evict_size, evict_gen in to_unlink:
            evict_path = self.cache_dir / evict_filename
            try:
                evict_path.unlink(missing_ok=True)
            except OSError:
                # On Windows a concurrent reader can hold an open handle; re-account if still on disk.
                if unlink_key is not None and evict_path.is_file():
                    with self._lock:
                        if self._generation == evict_gen and unlink_key not in self._entries:
                            self._entries[unlink_key] = (evict_filename, evict_ext, evict_size)
                            self._entries.move_to_end(unlink_key, last=False)
                            self._entry_gen[unlink_key] = evict_gen
                            self._total_bytes += evict_size

    def get(self, key: str) -> tuple[bytes, str] | None:
        self._ensure_initialized()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            filename, ext, _size = entry
            self._entries.move_to_end(key)
            path = self.cache_dir / filename

        try:
            data = path.read_bytes()
        except OSError:
            with self._lock:
                cur = self._entries.get(key)
                if cur is not None and cur[0] == filename:
                    self._entries.pop(key, None)
                    self._entry_gen.pop(key, None)
                    self._total_bytes = max(0, self._total_bytes - cur[2])
            return None

        try:
            now = time.time()
            os.utime(path, (now, now))
        except OSError:
            pass
        return data, _FORMAT_MIME.get(ext, "audio/mpeg")

    def put(self, key: str, audio: bytes, content_type: str = "audio/mpeg") -> Path:
        self._ensure_initialized()
        ext = _MIME_EXT.get((content_type or "").split(";", 1)[0].strip().lower(), "mp3")
        filename = f"{key}.{ext}"
        target = self.cache_dir / filename
        new_size = len(audio)

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_dir / f".{key}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            tmp.write_bytes(audio)
            _replace_with_retry(tmp, target)
        except BaseException:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise

        to_unlink: list[_EvictionRecord] = []
        with self._lock:
            gen = self._generation
            prev = self._entries.get(key)
            if prev is not None:
                prev_filename, prev_ext, prev_size = prev
                self._total_bytes = max(0, self._total_bytes - prev_size)
                if prev_filename != filename:
                    to_unlink.append((None, prev_filename, prev_ext, prev_size, gen))
            self._entries[key] = (filename, ext, new_size)
            self._entries.move_to_end(key)
            self._entry_gen[key] = gen
            self._total_bytes += new_size
            to_unlink.extend(self._collect_evictions_locked(key, gen))

        self._unlink_evicted(to_unlink)
        return target

    def stats(self) -> dict[str, int]:
        if not self.cache_dir.is_dir():
            with self._lock:
                self._entries.clear()
                self._entry_gen.clear()
                self._total_bytes = 0
                self._initialized = True
                return {"files": 0, "bytes": 0, "max_bytes": self.max_bytes}
        self._ensure_initialized()
        with self._lock:
            return {
                "files": len(self._entries),
                "bytes": self._total_bytes,
                "max_bytes": self.max_bytes,
            }

    def clear(self) -> dict[str, int]:
        if not self.cache_dir.is_dir():
            with self._lock:
                self._generation += 1
                self._entries.clear()
                self._entry_gen.clear()
                self._total_bytes = 0
                self._initialized = True
                return {"cleared_files": 0, "cleared_bytes": 0}
        self._ensure_initialized()
        with self._lock:
            clear_gen = self._generation
            self._generation += 1
            snapshot = list(self._entries.items())
            self._entries.clear()
            self._entry_gen.clear()
            self._total_bytes = 0
            self._initialized = True

        files = 0
        total = 0
        had_error = False
        for key, (filename, _ext, size) in snapshot:
            with self._lock:
                if key in self._entries and self._entry_gen.get(key, -1) > clear_gen:
                    continue
            path = self.cache_dir / filename
            try:
                path.unlink(missing_ok=True)
                files += 1
                total += size
            except OSError:
                had_error = True
                continue

        if had_error:
            with self._lock:
                self._initialized = False
        return {"cleared_files": files, "cleared_bytes": total}
