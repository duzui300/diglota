"""FastAPI application compatibility facade."""

from __future__ import annotations

from collections.abc import Callable

from .api import create_app, lifespan
from .api import set_shutdown_hook as _set_app_shutdown_hook
from .api.deps import (
    register_fallback_app_provider,
    register_fallback_shutdown_provider,
)
from .api.deps import require_tutor as _require_tutor
from .api.routes.exercises import explain, explain_stream, translate, translate_stream
from .api.routes.imports import (
    import_extract,
    import_inspect,
    import_options,
    import_preview,
    import_url,
    switch_import_pair,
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
    test_settings,
)
from .api.routes.transfer import (
    _free_slug,
    _origin,
    export_passage,
    import_share,
    inspect_share,
)
from .api.routes.tts import (
    tts_cache_clear,
    tts_speak,
    tts_test,
    tts_voices,
    tts_voices_probe,
)
from .api.routes.vocabulary import (
    article_glossary,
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
    update_word,
    vocabulary_index,
    words,
)
from .api.schemas import (
    ClozeBody,
    ExplainBody,
    ExtractFileBody,
    ImportBody,
    ImportPairBody,
    InspectBody,
    LookupWordBody,
    PreviewBody,
    ProgressBody,
    ReviewBody,
    SaveWordBody,
    SettingsBody,
    SettingsPatch,
    ShareBody,
    TestSettingsBody,
    TranslateBody,
    TTSSpeakBody,
    TTSTestBody,
    UndoReviewBody,
    UpdateWordBody,
)
from .api.schemas.tts import TTSVoicesProbeBody
from .runtime import (
    DECK_PAGE_LIMIT,
    FAILURE_TTL,
    App,
    _job_title,
    _paste_title,
    _WeaveCache,
)

app = create_app()


def ctx() -> App:
    bound: App = app.state.app
    return bound


_shutdown: Callable[[], None] | None = None


def set_shutdown_hook(hook: Callable[[], None] | None) -> None:
    global _shutdown
    _shutdown = hook
    _set_app_shutdown_hook(app, hook)


register_fallback_app_provider(lambda: ctx())
register_fallback_shutdown_provider(lambda: _shutdown)


__all__ = [
    "DECK_PAGE_LIMIT",
    "FAILURE_TTL",
    "App",
    "ClozeBody",
    "ExplainBody",
    "ExtractFileBody",
    "ImportBody",
    "ImportPairBody",
    "InspectBody",
    "LookupWordBody",
    "PreviewBody",
    "ProgressBody",
    "ReviewBody",
    "SaveWordBody",
    "SettingsBody",
    "SettingsPatch",
    "ShareBody",
    "TTSSpeakBody",
    "TTSTestBody",
    "TTSVoicesProbeBody",
    "TestSettingsBody",
    "TranslateBody",
    "UndoReviewBody",
    "UpdateWordBody",
    "_WeaveCache",
    "_free_slug",
    "_job_title",
    "_origin",
    "_paste_title",
    "_require_tutor",
    "_shutdown",
    "app",
    "article",
    "article_glossary",
    "create_app",
    "ctx",
    "delete_article",
    "delete_word",
    "explain",
    "explain_stream",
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
    "switch_import_pair",
    "test_settings",
    "translate",
    "translate_stream",
    "tts_cache_clear",
    "tts_speak",
    "tts_test",
    "tts_voices",
    "tts_voices_probe",
    "undo_review",
    "update_word",
    "vocabulary_index",
    "words",
]
