"""FastAPI application compatibility facade."""

from __future__ import annotations

from typing import Callable

from .api import create_app, lifespan
from .api.deps import require_tutor as _require_tutor
from .api.routes.exercises import explain, translate
from .api.routes.imports import (
    _free_slug,
    _origin,
    export_passage,
    import_extract,
    import_inspect,
    import_options,
    import_preview,
    import_share,
    import_url,
    inspect_share,
)
from .api.routes.jobs import (
    job_cancel,
    job_clear,
    job_dismiss,
    job_status,
    jobs,
    jobs_stream,
)
from .api.routes.library import (
    article,
    delete_article,
    library,
    save_progress,
    stats,
)
from .api.routes.system import (
    get_settings,
    language_pairs,
    quit_app,
    reset_progress,
    save_settings,
    status,
)
from .api.routes.vocabulary import (
    delete_word,
    export_csv,
    glossary,
    lookup,
    lookups,
    review_cloze,
    review_queue,
    save_word,
    submit_review,
    undo_review,
    vocabulary_index,
    words,
)
from .api.schemas import (
    ClozeBody,
    ExplainBody,
    ExtractFileBody,
    ImportBody,
    InspectBody,
    LookupWordBody,
    PreviewBody,
    ProgressBody,
    ReviewBody,
    SaveWordBody,
    SettingsBody,
    ShareBody,
    TestSettingsBody,
    TranslateBody,
    UndoReviewBody,
)
from .runtime import (
    DECK_PAGE_LIMIT,
    FAILURE_TTL,
    App,
    _WeaveCache,
    _job_title,
    _paste_title,
)

app = create_app()


def ctx() -> App:
    return app.state.app


_shutdown: Callable[[], None] | None = None


def set_shutdown_hook(hook: Callable[[], None] | None) -> None:
    global _shutdown
    _shutdown = hook


__all__ = [
    "App",
    "ClozeBody",
    "DECK_PAGE_LIMIT",
    "ExplainBody",
    "ExtractFileBody",
    "FAILURE_TTL",
    "ImportBody",
    "InspectBody",
    "LookupWordBody",
    "PreviewBody",
    "ProgressBody",
    "ReviewBody",
    "SaveWordBody",
    "SettingsBody",
    "ShareBody",
    "TestSettingsBody",
    "TranslateBody",
    "UndoReviewBody",
    "_WeaveCache",
    "_free_slug",
    "_job_title",
    "_origin",
    "_paste_title",
    "_require_tutor",
    "_shutdown",
    "app",
    "article",
    "create_app",
    "ctx",
    "delete_article",
    "delete_word",
    "explain",
    "export_csv",
    "export_passage",
    "get_settings",
    "glossary",
    "import_extract",
    "import_inspect",
    "import_options",
    "import_preview",
    "import_share",
    "import_url",
    "inspect_share",
    "job_cancel",
    "job_clear",
    "job_dismiss",
    "job_status",
    "jobs",
    "jobs_stream",
    "language_pairs",
    "library",
    "lifespan",
    "lookup",
    "lookups",
    "quit_app",
    "reset_progress",
    "review_cloze",
    "review_queue",
    "save_progress",
    "save_settings",
    "save_word",
    "set_shutdown_hook",
    "stats",
    "status",
    "submit_review",
    "translate",
    "undo_review",
    "vocabulary_index",
    "words",
]
