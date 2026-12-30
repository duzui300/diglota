"""Data models, error types, usage tracking, and shared text helpers for ingestion."""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from ..diglot import parse_spans
from ..errors import OperationCancelled
from ..fetch import FetchError, count_source_units
from ..languages import LanguagePair, join_sentences
from ..llm import LLMClient, LLMResult

log = logging.getLogger("diglot.ingest")

# Words per weaving call. Local models stay compact at 420 words; cloud
# endpoints pack 520 words per call (fits cleanly inside 8k output caps while
# reducing round-trips and keeping good discourse continuity).
CHUNK_WORDS = 420
CLOUD_CHUNK_WORDS = 520

# The amount of Spanish when nobody has asked for anything in particular --
# the middle of the corpus's own range, and the "Balanced" preset. The learner
# picks the real number; see app/levels.py.
TARGET_RATIO = 0.38

PARAGRAPH_MARK = "@@@"
_INLINE_GLOSS_RE = re.compile(r"\(\*[^*]+?\*\)")

# How unevenly the target language may be spread before a chunk is rewoven.
SPREAD_LIMIT = 0.62
SENTENCE_SPREAD_LIMIT = 0.86
MIN_PARAGRAPH_WORDS = 30

# How much shorter than its source a woven passage may be before it is treated
# as having lost content.
MIN_LENGTH_RATIO = 0.72


@runtime_checkable
class WeaveClientContext(Protocol):
    """Structural boundary for any LLM-backed weaving context (e.g. WeaveContext or Tutor)."""

    @property
    def client(self) -> Any: ...

    @property
    def pair(self) -> LanguagePair | None: ...


@dataclass(frozen=True)
class WeaveContext:
    """Narrow LLM client and language pair context for article ingestion."""

    client: Any
    pair: LanguagePair | None = None


def resolve_weave_context(
    context: WeaveClientContext | LLMClient,
    *,
    pair: LanguagePair | None = None,
) -> WeaveContext:
    """Normalize a WeaveContext, Tutor-like object, or bare LLMClient into a WeaveContext."""
    if isinstance(context, WeaveContext):
        return WeaveContext(client=context.client, pair=pair or context.pair)
    if hasattr(context, "client"):
        return WeaveContext(client=context.client, pair=pair or getattr(context, "pair", None))
    return WeaveContext(client=context, pair=pair)


def _client_model(tutor: Any) -> str:
    client = getattr(tutor, "client", tutor)
    return str(getattr(client, "model", "") or "").strip()


def _sample_text(text: str, max_chars: int) -> str:
    """Sample beginning, middle, and end of long text instead of truncating to the opening."""
    if len(text) <= max_chars:
        return text
    head = int(max_chars * 0.5)
    mid = int(max_chars * 0.25)
    tail = max_chars - head - mid
    mid_start = max(head, (len(text) - mid) // 2)
    return (
        text[:head].rstrip()
        + "\n\n[...]\n\n"
        + text[mid_start : mid_start + mid].strip()
        + "\n\n[...]\n\n"
        + text[-tail:].lstrip()
    )


def _focus_target(item: dict[str, Any]) -> str:
    return str(item.get("target") or item.get("es") or "").strip()


def _focus_gloss(item: dict[str, Any]) -> str:
    return str(item.get("gloss") or item.get("en") or "").strip()


def _count_units(text: str, pair: LanguagePair | None = None) -> int:
    """Pair-aware unit counter that works for both spaced and unspaced scripts."""
    source = text or ""
    if not source.strip():
        return 0
    if pair is None:
        return count_source_units(source, None)
    if pair.base.word_spaced and pair.target.word_spaced:
        return len(source.split())
    if {pair.base.script, pair.target.script} == {"cjk", "kana"}:
        total = 0
        for line in source.splitlines():
            if not line.strip():
                continue
            for span in parse_spans(line, pair=pair):
                profile = pair.target if span.lang == pair.target.code else pair.base
                total += profile.count_units(span.text)
        return total
    if pair.base.script != pair.target.script:
        return pair.base.count_units(source) + pair.target.count_units(source)
    return pair.base.count_units(source)


def _join_sentences(sentences: Sequence[str], *, pair: LanguagePair | None = None) -> str:
    word_spaced = False if (pair is not None and not pair.base.word_spaced) else None
    return join_sentences(sentences, word_spaced=word_spaced)


def _prioritize_taught(items: Sequence[str], text: str, *, limit: int = 50) -> tuple[list[str], int]:
    """Deduplicate already-taught items, ranking ones overlapping the text first."""
    unique = list(dict.fromkeys(item.strip() for item in items if item and item.strip()))
    if len(unique) <= limit:
        return unique, 0
    lowered = text.lower()
    in_text: list[str] = []
    other: list[str] = []
    for item in unique:
        tokens = [w for w in re.findall(r"[\w]+", item.lower()) if len(w) >= 2]
        if tokens and any(tok in lowered for tok in tokens):
            in_text.append(item)
        else:
            other.append(item)
    chosen = (in_text + other)[:limit]
    return chosen, max(0, len(unique) - len(chosen))


def _clean_deck_words(words: Sequence[str] | None, *, limit: int) -> list[str]:
    if not words:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for word in words:
        cleaned = str(word or "").strip()
        key = cleaned.lower()
        if not cleaned or key in seen:
            continue
        seen.add(key)
        out.append(cleaned)
        if len(out) >= limit:
            break
    return out


class _UsageCounter:
    """Thread-safe accumulator for LLM token usage and cache hits across an import."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.reasoning_tokens = 0
        self.cached_tokens = 0
        self.llm_calls = 0
        self.cache_hits = 0

    def add(self, result: Any) -> None:
        if not isinstance(result, LLMResult):
            return
        with self._lock:
            self.prompt_tokens += int(result.prompt_tokens or 0)
            self.completion_tokens += int(result.completion_tokens or 0)
            self.reasoning_tokens += int(result.reasoning_tokens or 0)
            self.cached_tokens += int(result.cached_tokens or 0)
            self.llm_calls += 1

    def add_cache_hit(self) -> None:
        with self._lock:
            self.cache_hits += 1

    def to_dict(self) -> dict[str, int]:
        with self._lock:
            return {
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "reasoning_tokens": self.reasoning_tokens,
                "cached_tokens": self.cached_tokens,
                "total_tokens": self.prompt_tokens + self.completion_tokens,
                "llm_calls": self.llm_calls,
                "cache_hits": self.cache_hits,
            }


class ImportError_(RuntimeError):
    """The article could not be fetched, woven, or validated."""

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        retryable: bool = False,
        suggest_extension: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code
        self.retryable = bool(retryable)
        self.suggest_extension = bool(suggest_extension)

    @classmethod
    def from_fetch_error(cls, exc: FetchError) -> ImportError_:
        return cls(
            str(exc),
            code=getattr(exc, "code", None),
            status_code=getattr(exc, "status_code", None),
            retryable=bool(getattr(exc, "retryable", False)),
            suggest_extension=bool(getattr(exc, "suggest_extension", False)),
        )


ArticleImportError = ImportError_


@dataclass(frozen=True)
class UrlSource:
    kind: Literal["url"] = "url"
    url: str = ""
    title_hint: str | None = None


@dataclass(frozen=True)
class HtmlSource:
    kind: Literal["html"] = "html"
    html: str = ""
    source_url: str = ""
    title_hint: str | None = None


@dataclass(frozen=True)
class TextSource:
    kind: Literal["text"] = "text"
    text: str = ""
    source_url: str | None = None
    title_hint: str | None = None
    byline_hint: str | None = None


ImportSource = UrlSource | HtmlSource | TextSource


class _AbortWeave(OperationCancelled):
    """Internal signal to stop sibling worker threads after cancellation or failure."""


class _AbortableProgress:
    """Progress wrapper that checks both the job cancel signal and a shared abort event."""

    def __init__(self, inner: Any, abort_event: threading.Event) -> None:
        self._inner = inner
        self._abort_event = abort_event

    def step(self, name: str, **kwargs: Any) -> None:
        if self._abort_event.is_set():
            raise _AbortWeave("aborted")
        self._inner.step(name, **kwargs)

    def check(self) -> None:
        if self._abort_event.is_set():
            raise _AbortWeave("aborted")
        self._inner.check()


class _SilentProgress:
    """Stand-in for the job context when import runs outside the job system."""

    def step(self, name: str, **_: Any) -> None:
        pass

    def check(self) -> None:
        pass


def _parse_paragraph_counts(raw: Any) -> list[tuple[int, int]] | None:
    if not isinstance(raw, list):
        return None
    parsed: list[tuple[int, int]] = []
    for item in raw:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            return None
        if isinstance(item[0], bool) or isinstance(item[1], bool):
            return None
        try:
            target_n, total_n = int(item[0]), int(item[1])
        except (TypeError, ValueError):
            return None
        if target_n < 0 or total_n < 0 or target_n > total_n:
            return None
        parsed.append((target_n, total_n))
    return parsed


@dataclass
class WovenChunk:
    paragraphs: list[str]
    attempts: int = 0
    ratio: float = 0.0
    spread: float = 0.0
    notes: list[str] = field(default_factory=list)
    paragraph_counts: list[tuple[int, int]] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "paragraphs": self.paragraphs,
            "attempts": self.attempts,
            "ratio": self.ratio,
            "spread": self.spread,
            "notes": self.notes,
            "reused": False,
        }
        if self.paragraph_counts is not None:
            payload["paragraph_counts"] = [list(pair) for pair in self.paragraph_counts]
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WovenChunk:
        return cls(
            paragraphs=list(data.get("paragraphs") or []),
            attempts=int(data.get("attempts") or 0),
            ratio=float(data.get("ratio") or 0.0),
            spread=float(data.get("spread") or 0.0),
            notes=["reused a passage woven earlier", *list(data.get("notes") or [])],
            paragraph_counts=_parse_paragraph_counts(data.get("paragraph_counts")),
        )
