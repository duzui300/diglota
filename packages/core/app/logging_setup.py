"""Shared logging configuration, rotation, request-ID correlation, and stdio redirection.

Pure-Python logging bootstrap used by both the web runner (``packages/web/run.py``)
and the Windows desktop shell (``packages/win/diglota_win/shell.py``), as well as
the FastAPI request-ID middleware and SSE streams.
"""

from __future__ import annotations

import contextvars
import logging
import logging.handlers
import sys
import threading
import traceback
import uuid
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any, Literal, TextIO

DEFAULT_FORMAT = "%(asctime)s %(levelname)-7s [%(request_id)s] %(name)s: %(message)s"
DEFAULT_MAX_BYTES = 5 * 1024 * 1024  # 5 MiB per file
DEFAULT_BACKUP_COUNT = 3  # up to ~20 MiB total

REQUEST_ID_VAR: contextvars.ContextVar[str] = contextvars.ContextVar(
    "diglot_request_id", default="-"
)

_MANAGED_ATTR = "_diglot_managed"
_MIN_SECRET_LEN = 4
_SECRET_LOCK = threading.RLock()
_SECRET_PROVIDER: Callable[[], Iterable[str]] | None = None
_CACHED_SECRETS: tuple[str, ...] = ()


def _normalize_secrets(values: Iterable[str] | None) -> tuple[str, ...]:
    if values is None:
        return ()
    cleaned = [v for v in values if isinstance(v, str) and len(v) >= _MIN_SECRET_LEN]
    return tuple(sorted(dict.fromkeys(cleaned), key=len, reverse=True))


def register_secret_provider(provider: Callable[[], Iterable[str]] | None) -> None:
    """Register a callable returning secret strings to mask in all log output."""
    global _SECRET_PROVIDER, _CACHED_SECRETS
    with _SECRET_LOCK:
        _SECRET_PROVIDER = provider
        if provider is None:
            _CACHED_SECRETS = ()
            return
    refresh_redaction_secrets()


def refresh_redaction_secrets() -> tuple[str, ...]:
    """Refresh the cached secret set from the currently registered secret provider."""
    global _CACHED_SECRETS
    with _SECRET_LOCK:
        provider = _SECRET_PROVIDER
    if provider is None:
        with _SECRET_LOCK:
            _CACHED_SECRETS = ()
        return ()
    try:
        secrets = _normalize_secrets(provider())
    except Exception:
        return get_redaction_secrets()
    with _SECRET_LOCK:
        _CACHED_SECRETS = secrets
    return secrets


def get_redaction_secrets() -> tuple[str, ...]:
    """Return the active cached secrets (longest-first) used for log redaction."""
    with _SECRET_LOCK:
        return _CACHED_SECRETS


def _apply_redaction(text: str, secrets: tuple[str, ...]) -> str:
    if not text or not secrets:
        return text
    for secret in secrets:
        if secret in text:
            text = text.replace(secret, "***")
    return text


def redact_log_text(text: str, secrets: Iterable[str] | None = None) -> str:
    """Mask all active (or supplied) secret strings in ``text`` with ``***``."""
    active = _normalize_secrets(secrets) if secrets is not None else get_redaction_secrets()
    return _apply_redaction(text, active)


def get_request_id() -> str:
    """Return the active request ID for the current execution context, or ``'-'``."""
    return REQUEST_ID_VAR.get() or "-"


def set_request_id(request_id: str) -> contextvars.Token[str]:
    """Bind ``request_id`` to the current execution context."""
    return REQUEST_ID_VAR.set(request_id or "-")


def reset_request_id(token: contextvars.Token[str]) -> None:
    """Restore the previous request ID context using ``token``."""
    REQUEST_ID_VAR.reset(token)


def generate_request_id() -> str:
    """Generate a compact, URL-safe per-request correlation ID."""
    return uuid.uuid4().hex[:12]


def _parse_level(level: int | str) -> int:
    if isinstance(level, int):
        return level
    name = str(level).strip().upper()
    resolved = logging.getLevelName(name)
    if isinstance(resolved, int):
        return resolved
    return logging.INFO


class RequestIdFilter(logging.Filter):
    """Inject the active ``REQUEST_ID_VAR`` value onto every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True


class SecretRedactionFilter(logging.Filter):
    """Scrub configured secrets from log messages, tracebacks, and stack info without mutating exceptions."""

    def __init__(self, secret_provider: Callable[[], Iterable[str]] | None = None) -> None:
        super().__init__()
        self._secret_provider = secret_provider

    def _active_secrets(self) -> tuple[str, ...]:
        if self._secret_provider is not None:
            return _normalize_secrets(self._secret_provider())
        return get_redaction_secrets()

    def filter(self, record: logging.LogRecord) -> bool:
        secrets = self._active_secrets()
        if not secrets:
            return True
        try:
            message = record.getMessage()
        except Exception:
            message = str(record.msg)
        scrubbed_message = _apply_redaction(message, secrets)
        if scrubbed_message != message:
            record.msg = scrubbed_message
            record.args = None
        if record.exc_text:
            record.exc_text = _apply_redaction(record.exc_text, secrets)
        elif isinstance(record.exc_info, tuple) and len(record.exc_info) == 3 and record.exc_info[0] is not None:
            formatted_exc = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
            scrubbed_exc = _apply_redaction(formatted_exc, secrets)
            if scrubbed_exc != formatted_exc:
                record.exc_text = scrubbed_exc
        if record.stack_info:
            scrubbed_stack = _apply_redaction(str(record.stack_info), secrets)
            if scrubbed_stack != record.stack_info:
                record.stack_info = scrubbed_stack
        return True


class DiglotFormatter(logging.Formatter):
    """Uniform timestamped formatter that guarantees ``request_id`` is present."""

    def __init__(
        self,
        fmt: str = DEFAULT_FORMAT,
        datefmt: str | None = None,
        style: Literal["%", "{", "$"] = "%",
        validate: bool = True,
        *,
        use_colors: bool | None = None,
    ) -> None:
        del use_colors  # accepted for uvicorn log_config compatibility
        super().__init__(fmt=fmt, datefmt=datefmt, style=style, validate=validate)

    def format(self, record: logging.LogRecord) -> str:
        if not hasattr(record, "request_id"):
            record.request_id = get_request_id()
        return redact_log_text(super().format(record))


class StreamToLogger:
    """File-like stream wrapper that forwards writes to a Python logger.

    Used in windowless modes (``pythonw.exe`` / packaged desktop builds) and
    ``--log`` mode so ``print()`` and uncaught tracebacks flow through the
    configured ``RotatingFileHandler`` without opening a second unrotated file
    handle (which would also block rollover on Windows).
    """

    encoding = "utf-8"
    errors = "replace"
    closed = False

    def __init__(self, logger: logging.Logger, level: int = logging.INFO) -> None:
        self._logger = logger
        self._level = level
        self._buffer = ""
        self._lock = threading.Lock()
        self._local = threading.local()

    def writable(self) -> bool:
        return True

    def readable(self) -> bool:
        return False

    def seekable(self) -> bool:
        return False

    def isatty(self) -> bool:
        return False

    def write(self, text: str) -> int:
        if not text:
            return 0
        if getattr(self._local, "writing", False):
            return len(text)
        lines: list[str] = []
        with self._lock:
            self._buffer += text
            while "\n" in self._buffer:
                line, self._buffer = self._buffer.split("\n", 1)
                lines.append(line.rstrip("\r"))
        self._emit_lines(lines)
        return len(text)

    def flush(self) -> None:
        if getattr(self._local, "writing", False):
            return
        pending = ""
        with self._lock:
            if self._buffer:
                pending = self._buffer.rstrip("\r\n")
                self._buffer = ""
        if pending:
            self._emit_lines([pending])

    def _emit_lines(self, lines: list[str]) -> None:
        if not lines:
            return
        self._local.writing = True
        try:
            for line in lines:
                if line:
                    self._logger.log(self._level, "%s", redact_log_text(line))
        finally:
            self._local.writing = False


def close_managed_handlers() -> None:
    """Detach and close all handlers previously installed by ``configure_logging``."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _MANAGED_ATTR, False):
            root.removeHandler(handler)
            try:
                handler.flush()
            except Exception:
                pass
            try:
                handler.close()
            except Exception:
                pass


def configure_logging(
    *,
    level: int | str = logging.INFO,
    log_file: str | Path | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    backup_count: int = DEFAULT_BACKUP_COUNT,
    console: bool = True,
    stream: TextIO | None = None,
    redirect_stdio: Literal["none", "missing", "always"] = "none",
) -> list[logging.Handler]:
    """Configure the ``diglot`` logger hierarchy with formatting, rotation, and request IDs.

    External handlers already attached to the root logger (such as pytest's
    ``caplog`` handler) are preserved, while previously managed handlers are
    cleanly closed and replaced.
    """
    numeric_level = _parse_level(level)
    close_managed_handlers()

    # Capture the real console stream BEFORE any sys.stdout / sys.stderr redirection
    # so the console StreamHandler never loops back into StreamToLogger.
    console_stream = stream if stream is not None else sys.stderr
    if isinstance(console_stream, StreamToLogger):
        console_stream = sys.__stderr__

    formatter = DiglotFormatter(DEFAULT_FORMAT)
    req_filter = RequestIdFilter()
    redact_filter = SecretRedactionFilter()
    attached: list[logging.Handler] = []

    if console and console_stream is not None:
        console_handler = logging.StreamHandler(console_stream)
        console_handler.setLevel(numeric_level)
        console_handler.setFormatter(formatter)
        console_handler.addFilter(req_filter)
        console_handler.addFilter(redact_filter)
        setattr(console_handler, _MANAGED_ATTR, True)
        attached.append(console_handler)

    if log_file is not None and str(log_file).strip():
        path = Path(log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            path,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        file_handler.setLevel(numeric_level)
        file_handler.setFormatter(formatter)
        file_handler.addFilter(req_filter)
        file_handler.addFilter(redact_filter)
        setattr(file_handler, _MANAGED_ATTR, True)
        attached.append(file_handler)

    root = logging.getLogger()
    root.setLevel(numeric_level)
    for handler in attached:
        root.addHandler(handler)

    diglot_logger = logging.getLogger("diglot")
    diglot_logger.setLevel(numeric_level)
    diglot_logger.propagate = True

    if redirect_stdio == "always":
        sys.stdout = StreamToLogger(logging.getLogger("diglot.stdout"), logging.INFO)
        sys.stderr = StreamToLogger(logging.getLogger("diglot.stderr"), logging.WARNING)
    elif redirect_stdio == "missing":
        if sys.stdout is None:
            sys.stdout = StreamToLogger(logging.getLogger("diglot.stdout"), logging.INFO)
        if sys.stderr is None:
            sys.stderr = StreamToLogger(logging.getLogger("diglot.stderr"), logging.WARNING)

    return attached


def build_uvicorn_log_config(
    *,
    level: int | str = logging.INFO,
    log_file: str | Path | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
    backup_count: int = DEFAULT_BACKUP_COUNT,
    console: bool = True,
    stdio_redirected: bool = False,
) -> dict[str, Any]:
    """Build a ``logging.config.dictConfig`` dictionary for Uvicorn.

    Passing this to ``uvicorn.Config(..., log_config=...)`` preserves uniform
    ``diglot`` formatting, request-ID injection, and ``RotatingFileHandler``
    rotation both in normal runs and across ``--reload`` worker restarts.
    """
    level_name = logging.getLevelName(_parse_level(level))
    if not isinstance(level_name, str):
        level_name = "INFO"

    handlers: dict[str, dict[str, Any]] = {}
    active_handlers: list[str] = []

    if console and (not stdio_redirected or sys.__stderr__ is not None):
        handlers["console"] = {
            "class": "logging.StreamHandler",
            "level": level_name,
            "formatter": "default",
            "filters": ["request_id", "redact_secrets"],
            "stream": "ext://sys.__stderr__" if stdio_redirected else "ext://sys.stderr",
        }
        active_handlers.append("console")

    if log_file is not None and str(log_file).strip():
        path = Path(log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        handlers["file"] = {
            "class": "logging.handlers.RotatingFileHandler",
            "level": level_name,
            "formatter": "default",
            "filters": ["request_id", "redact_secrets"],
            "filename": str(path),
            "maxBytes": max_bytes,
            "backupCount": backup_count,
            "encoding": "utf-8",
        }
        active_handlers.append("file")

    return {
        "version": 1,
        "disable_existing_loggers": False,
        "filters": {
            "request_id": {"()": "app.logging_setup.RequestIdFilter"},
            "redact_secrets": {"()": "app.logging_setup.SecretRedactionFilter"},
        },
        "formatters": {
            "default": {"()": "app.logging_setup.DiglotFormatter", "fmt": DEFAULT_FORMAT},
            "access": {"()": "app.logging_setup.DiglotFormatter", "fmt": DEFAULT_FORMAT},
        },
        "handlers": handlers,
        "root": {"level": level_name, "handlers": list(active_handlers)},
        "loggers": {
            "diglot": {"level": level_name, "propagate": True},
            "uvicorn": {"level": level_name, "handlers": [], "propagate": True},
            "uvicorn.error": {"level": level_name, "handlers": [], "propagate": True},
            "uvicorn.access": {"level": level_name, "handlers": [], "propagate": True},
        },
    }
