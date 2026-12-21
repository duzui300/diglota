"""Application runtime container: models, library, glossary, and import job launcher."""

from __future__ import annotations

import logging
import re
import threading
import urllib.parse
from datetime import datetime, timezone
from typing import Any, Callable

from . import vocab
from .config import Settings
from .glossary import Glossary
from .ingest import HtmlSource, ImportSource, TextSource, UrlSource, import_article
from .jobs import Job, JobManager
from .languages import LanguagePair, get_pair_or_default
from .levels import clamp_ratio, resolve_level, resolve_weave
from .lexicon import LexiconManager
from .library import Library
from .llm import LLMClient, LLMError
from .store import Store
from .tutor import Tutor, cache_key

log = logging.getLogger("diglot")

FAILURE_TTL = 180
DECK_PAGE_LIMIT = 2000


def _job_title(url: str, title_hint: str | None) -> str:
    """A readable label for the Activity panel."""
    if title_hint:
        return title_hint
    try:
        parsed = urllib.parse.urlparse(url if "://" in url else "https://" + url)
    except ValueError:
        return url
    site = parsed.netloc.removeprefix("www.")
    slug = urllib.parse.unquote(parsed.path.rstrip("/").rsplit("/", 1)[-1])
    name = re.sub(r"[_\-]+", " ", slug).strip()
    return f"{name.title()}, {site}" if name else site or url


def _paste_title(text: str) -> str:
    """A label for a pasted import."""
    first = next((line.strip() for line in (text or "").splitlines() if line.strip()), "")
    first = re.sub(r"^#{1,6}\s*", "", first).strip()
    if len(first) > 56:
        first = first[:55].rstrip() + "…"
    return f"{first}, pasted text" if first else "Pasted text"


class _WeaveCache:
    """Adapts the store's cache to the two-method shape the weaver wants."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def get(self, key: str) -> Any | None:
        return self._store.cache_get(key)

    def put(self, key: str, value: Any) -> None:
        self._store.cache_put(key, value)


class App:
    """Everything the routes need, built once at startup with thread-safe reloads."""

    def __init__(self, settings: Settings, *, runtime_mode: str = "web") -> None:
        self.settings = settings
        self.runtime_mode: str = runtime_mode
        self.store = Store(settings.db_path)
        self.library = Library(
            settings.corpus_dir, settings.library_dir, pair_id=self.active_pair.id
        )
        self.jobs = JobManager(store=self.store)
        self.glossary = Glossary(pair=self.active_pair)
        self.lexicons = LexiconManager(settings.lexicons_dir, settings.user_lexicons_dir)
        self.weave_cache = _WeaveCache(self.store)

        self._model_lock = threading.RLock()
        self._glossary_lock = threading.Lock()
        self._deck_view_lock = threading.Lock()
        self._inflight_lock = threading.Lock()
        self._inflight_lookups: dict[str, tuple[threading.Event, list[dict[str, Any]]]] = {}

        self._glossary_revision = -1
        self._glossary_deck = -1
        self._glossary_pair = ""
        self._glossary_epoch = 0
        # Bounded per-pair cache: pair_id -> (deck_rev, known_terms, stage_map, next_due_at).
        self._deck_view_cache: dict[
            str, tuple[int, list[str], dict[str, Any], datetime | None]
        ] = {}

        self.llm: LLMClient | None = None
        self.tutor: Tutor | None = None
        self._lookup_llm: LLMClient | None = None
        self._lookup_tutor: Tutor | None = None
        self._lookup_override: bool = False
        self._weave_llm: LLMClient | None = None
        self._weave_tutor: Tutor | None = None
        self._weave_override: bool = False
        self._build_models()

    @property
    def active_pair(self) -> LanguagePair:
        return get_pair_or_default(self.settings.active_pair)

    @property
    def lookup_tutor(self) -> Tutor | None:
        """Tutor used for word gloss lookups (falls back to default tutor unless overridden)."""
        with self._model_lock:
            if self._lookup_override:
                return self._lookup_tutor
            return self.tutor

    @property
    def weave_tutor(self) -> Tutor | None:
        """Tutor used for weaving passages into diglot lessons (falls back to default unless overridden)."""
        with self._model_lock:
            if self._weave_override:
                return self._weave_tutor
            return self.tutor

    def _build_client_for(self, role: str) -> tuple[LLMClient | None, Tutor | None, bool]:
        endpoint = self.settings.resolve_llm(role)
        override = role != "default" and not endpoint.inherited
        if role != "default" and not override:
            return None, None, False
        if not endpoint.ready:
            return None, None, override
        try:
            client = LLMClient(
                endpoint.base_url, endpoint.api_key, endpoint.model,
                proxy=self.settings.proxy or None,
            )
            return client, Tutor(client, pair=self.active_pair), override
        except LLMError as exc:
            log.warning("LLM tier %s unavailable: %s", role, exc)
            return None, None, override

    def _build_models(self) -> None:
        """Build the AI tiers from the current settings (thread-safe)."""
        with self._model_lock:
            new_llm, new_tutor, _ = self._build_client_for("default")
            new_lookup_llm, new_lookup_tutor, new_lookup_override = self._build_client_for("lookup")
            new_weave_llm, new_weave_tutor, new_weave_override = self._build_client_for("weave")

            self.llm = new_llm
            self.tutor = new_tutor
            self._lookup_llm = new_lookup_llm
            self._lookup_tutor = new_lookup_tutor
            self._lookup_override = new_lookup_override
            self._weave_llm = new_weave_llm
            self._weave_tutor = new_weave_tutor
            self._weave_override = new_weave_override

    def invalidate_pair_caches(self) -> None:
        """Clear glossary and deck-view caches after switching the active language pair."""
        with self._glossary_lock:
            self._glossary_epoch += 1
            self._glossary_revision = -1
            self._glossary_deck = -1
            self._glossary_pair = ""
            self.glossary = Glossary(pair=self.active_pair)
        with self._deck_view_lock:
            self._deck_view_cache.clear()

    def reload_models(self) -> None:
        """Re-read the settings file, rebuild AI clients, and sync active-pair caches."""
        prev_pair = self.library.pair_id
        self.settings.apply_saved()
        new_pair = self.active_pair.id
        self.library.pair_id = new_pair
        if new_pair != prev_pair:
            self.invalidate_pair_caches()
        self._build_models()
        log.info(
            "models rebuilt (pair=%s): default %s, lookup %s, weave %s",
            new_pair,
            "ready" if self.tutor else "not configured",
            "ready" if self.lookup_tutor else "not configured",
            "ready" if self.weave_tutor else "not configured",
        )

    def ensure_glossary(self) -> Glossary:
        """Rebuild the local glossary if the pair, shelves, or deck have changed."""
        pair = self.active_pair
        pair_id = pair.id
        deck_rev = self.store.deck_revision(pair_id)
        lib_rev = self.library.revision
        with self._glossary_lock:
            if (
                pair_id == self._glossary_pair
                and lib_rev == self._glossary_revision
                and deck_rev == self._glossary_deck
            ):
                return self.glossary
            epoch = self._glossary_epoch

        # Snapshot library and deck revisions before reading articles and rows so
        # any concurrent mutation triggers a refresh on the next call.
        snapshot_lib_rev = self.library.revision
        snapshot_deck_rev = self.store.deck_revision(pair_id)
        articles = [entry.article for entry in self.library.all(pair_id=pair_id)]
        deck = self.store.list_words(limit=5000, include_preview=False, language_pair=pair_id)
        rebuilt = Glossary(pair=pair).build(articles, deck)

        with self._glossary_lock:
            if self.active_pair.id != pair_id or self._glossary_epoch != epoch:
                return self.glossary
            if self._glossary_pair == pair_id and (
                snapshot_lib_rev < self._glossary_revision
                or snapshot_deck_rev < self._glossary_deck
                or (
                    snapshot_lib_rev == self._glossary_revision
                    and snapshot_deck_rev == self._glossary_deck
                )
            ):
                return self.glossary
            self.glossary = rebuilt
            self._glossary_pair = pair_id
            self._glossary_revision = snapshot_lib_rev
            self._glossary_deck = snapshot_deck_rev
            log.info("glossary rebuilt (%s): %d entries", pair_id, len(self.glossary))
            return self.glossary

    def article_deck_view(
        self,
        pair_id: str,
        *,
        deck_rev: int | None = None,
        deck_provider: Callable[[], list[dict[str, Any]]] | None = None,
        now: datetime | None = None,
    ) -> tuple[list[str], dict[str, Any]]:
        """Return cached ``(known, known_stages)`` for ``pair_id`` keyed by deck revision."""
        ref_now = now or vocab._utcnow()
        rev = self.store.deck_revision(pair_id) if deck_rev is None else deck_rev
        with self._deck_view_lock:
            cached = self._deck_view_cache.get(pair_id)
            if (
                cached is not None
                and cached[0] == rev
                and (cached[3] is None or ref_now < cached[3])
            ):
                return cached[1], cached[2]

        deck = (
            deck_provider()
            if deck_provider is not None
            else self.store.list_words(
                limit=DECK_PAGE_LIMIT, include_preview=False, language_pair=pair_id
            )
        )
        known_set = {w.get("lemma") or "" for w in deck} | {w.get("term") or "" for w in deck}
        known = sorted(term for term in known_set if term)
        stage_map, next_due_at = vocab.known_stage_map_with_next_due(
            deck, pair=get_pair_or_default(pair_id), now=ref_now
        )

        with self._deck_view_lock:
            if self.store.deck_revision(pair_id) == rev:
                self._deck_view_cache[pair_id] = (rev, known, stage_map, next_due_at)
        return known, stage_map

    def _cached_lookup(self, key: str, *, allow_failed: bool = True) -> dict[str, Any] | None:
        hit = self.store.cache_get(key)
        if hit is None:
            return None
        if hit.get("failed"):
            if not allow_failed:
                return None
            return self.store.cache_get(key, max_age_seconds=FAILURE_TTL)
        return hit

    @staticmethod
    def _from_cache(term: str, hit: dict[str, Any]) -> dict[str, Any]:
        if hit.get("failed"):
            out: dict[str, Any] = {
                "term": term, "error": "the tutor could not be reached",
                "retryable": True, "instant": True, "model": False,
            }
            if hit.get("detail"):
                out["detail"] = hit["detail"]
            return out
        return {"term": term, **hit, "instant": True, "model": False}

    def _normalize_term(self, term: str, *, pair: LanguagePair | None = None) -> tuple[str, str]:
        cleaned = term.strip(" \t\r\n.,;:!?\"'“”‘’()[]¿¡—–-")
        lower = (cleaned or term.strip()).lower()
        folded = (pair or self.active_pair).target.fold(lower)
        return lower, folded

    def resolve_word(
        self, term: str, sentence: str, slug: str | None,
        *, deep: bool = False, fresh: bool = False,
    ) -> dict[str, Any]:
        """Answer a lookup, cheapest source first."""
        pair = self.active_pair
        if deep:
            return self._ask_tutor(
                term, sentence, slug,
                preserve_existing_cache=True,
            )

        lower, folded = self._normalize_term(term, pair=pair)
        allow_failed = not fresh

        for key in (
            cache_key("gloss", term.lower(), pair=pair),
            cache_key("gloss", lower, pair=pair),
            cache_key("gloss", "fold", folded, pair=pair) if folded else "",
            cache_key("gloss", "lemma", folded, pair=pair) if folded else "",
        ):
            if not key:
                continue
            hit = self._cached_lookup(key, allow_failed=allow_failed)
            if hit is not None:
                return self._from_cache(term, hit)

        glossary = self.ensure_glossary()
        entry = glossary.lookup(term, article=slug)
        if entry is not None:
            return {"term": term, **entry.to_dict(), "instant": True, "model": False}

        lex_entry = self.lexicons.lookup(term, pair=pair)
        if lex_entry is not None:
            return {"term": term, **lex_entry.to_dict(), "instant": True, "model": False}

        for candidate in Glossary.keys_for(term, pair=pair):
            if not candidate.startswith("s:"):
                continue
            stem_hit = self._cached_lookup(
                cache_key("gloss", "stem", candidate[2:], pair=pair),
                allow_failed=allow_failed,
            )
            if stem_hit is not None:
                answer = self._from_cache(term, stem_hit)
                answer["note_from"] = "a related form"
                return answer

        return self._ask_tutor(term, sentence, slug)

    def _ask_tutor(
        self, term: str, sentence: str, slug: str | None,
        *, preserve_existing_cache: bool = False,
    ) -> dict[str, Any]:
        tutor = self.lookup_tutor
        if tutor is None:
            return {
                "term": term, "gloss": None,
                "error": "not in the glossary, and the lookup model is not configured",
            }
        pair = getattr(tutor, "pair", None) or self.active_pair
        lower, folded = self._normalize_term(term, pair=pair)
        flight_key = f"{pair.id}:{folded or lower}:{1 if preserve_existing_cache else 0}"
        leader = False
        with self._inflight_lock:
            existing = self._inflight_lookups.get(flight_key)
            if existing is None:
                event = threading.Event()
                holder: list[dict[str, Any]] = []
                self._inflight_lookups[flight_key] = (event, holder)
                leader = True
            else:
                event, holder = existing

        if not leader:
            event.wait(timeout=65)
            if holder:
                return {"term": term, **{k: v for k, v in holder[0].items() if k != "term"}}

        try:
            result = self._run_tutor_lookup(
                tutor, term, lower, folded, sentence, slug,
                preserve_existing_cache=preserve_existing_cache,
            )
            if leader:
                holder.append(result)
            return result
        finally:
            if leader:
                with self._inflight_lock:
                    self._inflight_lookups.pop(flight_key, None)
                event.set()

    def _run_tutor_lookup(
        self, tutor: Tutor, term: str, lower: str, folded: str,
        sentence: str, slug: str | None,
        *, preserve_existing_cache: bool,
    ) -> dict[str, Any]:
        pair = getattr(tutor, "pair", None) or self.active_pair
        title = ""
        if slug:
            entry = self.library.get(slug)
            title = entry.article.title if entry else ""
        key = cache_key("gloss", term.lower(), pair=pair)
        try:
            data = tutor.gloss_word(word=term, sentence=sentence or term, article_title=title)
        except LLMError as exc:
            detail = str(exc)[:180]
            log.warning("gloss failed for %r: %s", term, detail)
            existing = self.store.cache_get(key) if preserve_existing_cache else None
            if not (existing and not existing.get("failed")):
                self.store.cache_put(key, {"gloss": None, "failed": True, "detail": detail})
            return {
                "term": term,
                "error": "the tutor could not be reached",
                "detail": detail,
                "retryable": True,
            }

        self.store.cache_put(key, data)
        if lower != term.lower():
            self.store.cache_put(cache_key("gloss", lower, pair=pair), data)
        if folded:
            self.store.cache_put(cache_key("gloss", "fold", folded, pair=pair), data)
        lemma = str(data.get("lemma") or "").strip()
        if lemma:
            lemma_folded = pair.target.fold(lemma.lower())
            if lemma_folded:
                self.store.cache_put(cache_key("gloss", "lemma", lemma_folded, pair=pair), data)
        for candidate in Glossary.keys_for(term, pair=pair):
            if candidate.startswith("s:"):
                self.store.cache_put(cache_key("gloss", "stem", candidate[2:], pair=pair), data)
        model_name = getattr(getattr(tutor, "client", None), "model", "")
        out = {"term": term, **data, "instant": False, "model": True}
        if model_name:
            out["model_name"] = model_name
        return out

    def cached(self, key: str, produce):
        """Return a cached AI result, or produce and cache it."""
        hit = self.store.cache_get(key)
        if hit is not None:
            return hit
        value = produce()
        if value is not None:
            self.store.cache_put(key, value)
        return value

    def already_taught(self, *, exclude: str | None = None, pair_id: str | None = None) -> dict[str, list[str]]:
        target_pair = pair_id or self.active_pair.id
        vocab_items: list[str] = []
        grammar_items: list[str] = []
        for entry in self.library.all(pair_id=target_pair):
            if exclude and entry.article.slug == exclude:
                continue
            vocab_items += [anchor.term for anchor in entry.article.vocab if anchor.term]
            grammar_items += [note.title for note in entry.article.grammar if note.title]
        saved = [
            row.get("term") or ""
            for row in self.store.list_words(
                limit=DECK_PAGE_LIMIT, include_preview=False, language_pair=target_pair
            )
        ]
        return {"taught": vocab_items + [term for term in saved if term], "explained": grammar_items}

    def deck_weave_signals(self, *, pair_id: str | None = None) -> tuple[list[str], list[str]]:
        """Extract mature and due/struggling lemmas from the learner's deck for deck-aware weaving."""
        target_pair = pair_id or self.active_pair.id
        rows = self.store.list_words(
            limit=DECK_PAGE_LIMIT, include_preview=False, language_pair=target_pair
        )
        now = datetime.now(timezone.utc)
        mature: list[str] = []
        mature_seen: set[str] = set()
        review_candidates: list[tuple[int, int, str]] = []

        for row in rows:
            lemma = str(row.get("lemma") or row.get("term") or "").strip()
            if not lemma:
                continue
            key = lemma.lower()
            stage_name = str(row.get("stage") or "")
            lapses = int(row.get("lapses") or 0)
            reps = int(row.get("reps") or 0)

            if stage_name == "mature":
                if key not in mature_seen and len(mature) < 30:
                    mature_seen.add(key)
                    mature.append(lemma)
                continue

            is_due = False
            due_at = row.get("due_at")
            if due_at and (reps > 0 or lapses > 0):
                try:
                    parsed = datetime.fromisoformat(str(due_at))
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=timezone.utc)
                    is_due = parsed <= now
                except ValueError:
                    is_due = False

            if is_due or stage_name == "learning" or lapses >= 2:
                priority = (2 if lapses >= 2 else 0) + (1 if is_due else 0)
                review_candidates.append((lapses, priority, lemma))

        review_candidates.sort(key=lambda item: (-item[0], -item[1], item[2].lower()))
        review: list[str] = []
        review_seen: set[str] = set(mature_seen)
        for _lapses, _prio, lemma in review_candidates:
            key = lemma.lower()
            if key in review_seen:
                continue
            review_seen.add(key)
            review.append(lemma)
            if len(review) >= 15:
                break
        return mature, review

    def start_import(
        self, url: str | None, title_hint: str | None,
        level: str | None = None, ratio: float | None = None,
        weave: str | None = None, text: str | None = None,
        source_url: str | None = None, html: str | None = None,
        source: ImportSource | None = None,
    ) -> Job:
        if self.weave_tutor is None:
            raise LLMError("the weave model is not configured")
        chosen = resolve_level(level)
        grain = resolve_weave(weave)
        amount = clamp_ratio(ratio, chosen)
        pair = self.active_pair
        target_name = pair.target.name

        def work(progress):
            tutor = self.weave_tutor
            if tutor is None:
                raise LLMError("the weave model is not configured")
            known = self.already_taught(pair_id=pair.id)
            mature_words, review_words = self.deck_weave_signals(pair_id=pair.id)
            result = import_article(
                url=url, settings=self.settings, tutor=tutor, title_hint=title_hint,
                progress=progress, level_code=chosen.code, ratio=amount,
                weave=grain, cache=self.weave_cache, text=text, html=html,
                source=source, source_url=source_url,
                already_taught=known["taught"], already_explained=known["explained"],
                mature_words=mature_words, review_words=review_words,
                pair=pair,
            )
            self.library.refresh()
            return result

        settings_note = f"{chosen.code}, {round(amount * 100)}% {target_name}"
        retry_params: dict[str, Any] | None = None
        if source is not None:
            hint = title_hint or source.title_hint
            if isinstance(source, TextSource):
                label = hint or _paste_title(source.text)
                if len(source.text) <= 50_000:
                    retry_params = {
                        "text": source.text,
                        "source_url": source.source_url,
                        "title_hint": hint,
                        "level": chosen.code,
                        "ratio": amount,
                        "weave": grain.code,
                    }
            elif isinstance(source, HtmlSource):
                label = hint or _job_title(source.source_url or "", None) or "Captured page"
                if source.source_url:
                    retry_params = {
                        "source_url": source.source_url,
                        "title_hint": hint,
                        "level": chosen.code,
                        "ratio": amount,
                        "weave": grain.code,
                    }
            else:
                label = hint or _job_title(source.url or "", None)
                if source.url:
                    retry_params = {
                        "url": source.url,
                        "title_hint": hint,
                        "level": chosen.code,
                        "ratio": amount,
                        "weave": grain.code,
                    }
        elif (html or "").strip():
            label = title_hint or _job_title(source_url or url or "", None) or "Captured page"
            if source_url or url:
                retry_params = {
                    "source_url": source_url or url,
                    "title_hint": title_hint,
                    "level": chosen.code,
                    "ratio": amount,
                    "weave": grain.code,
                }
        elif (text or "").strip():
            label = title_hint or _paste_title(text or "")
            if len(text or "") <= 50_000:
                retry_params = {
                    "text": text,
                    "source_url": source_url,
                    "title_hint": title_hint,
                    "level": chosen.code,
                    "ratio": amount,
                    "weave": grain.code,
                }
        else:
            label = title_hint or _job_title(url or "", None)
            if url:
                retry_params = {
                    "url": url,
                    "title_hint": title_hint,
                    "level": chosen.code,
                    "ratio": amount,
                    "weave": grain.code,
                }
        return self.jobs.submit(
            kind="import",
            title=f"{label}. {settings_note}",
            work=work,
            language_pair=pair.id,
            retry_params=retry_params,
        )
