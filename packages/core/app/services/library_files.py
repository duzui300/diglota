"""Filesystem operations on the app-managed library directory."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from .. import ingest, transfer
from ..config import Settings
from ..diglot import Article, article_chunks, content_fingerprint
from ..languages import slugify_text
from ..library import Library
from ..store import Store

log = logging.getLogger("diglot")


class LibraryFileError(Exception):
    """Domain error raised when a library file operation is refused or not found."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass(frozen=True)
class DeleteArticleResult:
    """Outcome of deleting an imported lesson file from the library."""

    slug: str
    removed: Path
    articles: int
    words_kept: int


class LibraryFilesService:
    """Own library file deletion validation, slug allocation, and shared-passage writes."""

    def __init__(self, *, settings: Settings, library: Library, store: Store) -> None:
        self._settings = settings
        self._library = library
        self._store = store

    def delete_article_file(self, slug: str, *, active_pair_id: str) -> DeleteArticleResult:
        """Validate and delete an app-imported lesson file, then sync store and library."""
        entry = self._library.get(slug)
        if entry is None:
            raise LibraryFileError(404, f"no article {slug}")
        if not entry.imported:
            raise LibraryFileError(
                409,
                f"“{entry.article.title}” is one of your own files, in "
                f"{self._settings.corpus_dir}. The app reads that folder and does not "
                "delete from it. Remove the file there and it will disappear from the library.",
            )
        if entry.path is None:
            raise LibraryFileError(409, "this lesson has no file to delete")

        library_dir = self._settings.library_dir.resolve()
        path = entry.path.resolve()
        if not path.is_relative_to(library_dir):
            raise LibraryFileError(
                409,
                f"refusing to delete {path}, which is outside the app's library folder",
            )
        if self._library.passages_per_file().get(str(entry.path), 1) > 1:
            raise LibraryFileError(
                409,
                "this file holds more than one passage, so deleting it would take the others too",
            )

        art_pair_id = getattr(entry.article, "language_pair", active_pair_id)
        path.unlink(missing_ok=True)
        self._store.forget_article(slug, language_pair=art_pair_id)
        self._library.refresh()
        log.info("deleted lesson %s (%s)", slug, path)
        return DeleteArticleResult(
            slug=slug,
            removed=path,
            articles=len(self._library.all(pair_id=active_pair_id)),
            words_kept=self._store.word_count(language_pair=active_pair_id),
        )

    def allocate_slug(self, article: Article, *, requested: str | None = None) -> str:
        """Choose a collision-free slug in both the loaded library and library_dir."""
        base = (
            ingest.slugify(article.title, article.url or article.slug)
            if article.url
            else slugify_text(article.title, fallback="shared", max_length=48)
        )
        if requested:
            base = re.sub(r"[^a-z0-9-]+", "-", requested.lower()).strip("-") or base
        library_dir = self._settings.library_dir
        if self._library.get(base) is None and not (library_dir / f"{base}.md").exists():
            return base
        for suffix in range(2, 100):
            candidate = f"{base}-{suffix}"
            if self._library.get(candidate) is None and not (library_dir / f"{candidate}.md").exists():
                return candidate
        return f"{base}-{content_fingerprint(article)[:8]}"

    def write_shared_passage(
        self,
        text: str,
        article: Article,
        *,
        requested_slug: str | None = None,
    ) -> tuple[str, Path]:
        """Persist a verified shared passage into library_dir and register it in the library."""
        slug = self.allocate_slug(article, requested=requested_slug)
        path = transfer.write(text, library_dir=self._settings.library_dir, slug=slug)
        chunks = article_chunks(text)
        if len(chunks) == 1 and chunks[0][0] is None:
            article.slug = slug
            self._library.add_article(slug, article, imported=True, path=path)
        else:
            self._library.refresh()
            entry = self._library.get(slug)
            if entry is not None:
                entry.path = path
        return slug, path
