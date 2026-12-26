"""The desktop window: the same engine and the same pages, with no browser around them.

Two decisions shape this package.

**The engine runs in the same process.** The web version is a FastAPI app on a
port; the desktop version is that same app on a loopback desktop port,
started on a thread, with the window pointed at it. Nothing is reimplemented and
nothing is a second copy: a change to the reader is a change to both.

**The window is a normal Windows window.** No frameless chrome, no custom window
buttons, no fake title bar: the title bar is the operating system's, close means
close, and the icon is the app's. A `pywebview` window also gives us persistent
storage (``private_mode=False``), which is what keeps the reader's theme, text size
and place in an article across launches -- the same state the browser kept.

The splash is the only UI this package owns. It exists because the engine takes a
moment to start, and because a windowed build has nowhere else to say why it did
not: the failure state names the reason and the log file, and offers to try again.
"""

from __future__ import annotations

import json
import logging
import sys
import tempfile
import threading
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from diglota_win.engine import PREFERRED_DESKTOP_PORTS, Engine, _pick_desktop_port
from diglota_win.state import DEFAULT_SIZE, PALETTES, DesktopState, _destroy
from diglota_win.win32 import (
    _RECT,
    APP_NAME,
    MUTEX_NAME,
    _centered,
    _dpi_scale,
    _fit_to_screen,
    _focus_existing,
    _message_box,
    _place,
    _single_instance,
    _window_process_name,
    _work_area,
)

if TYPE_CHECKING:
    from app.config import Settings

SPLASH_SIZE = (720, 520)

log = logging.getLogger("diglot.desktop")
_ACTIVE_LOG_PATH: Path | None = None


def _workspace_root() -> Path:
    """The folder that holds ``data/`` and ``corpus/`` -- the same rule config.py
    applies, repeated here because logging must work before the engine is imported."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]


WORKSPACE = _workspace_root()


def _ensure_core_path() -> Path:
    """Ensure ``packages/core`` is importable in non-frozen checkouts."""
    core = _workspace_root() / "packages" / "core"
    if not getattr(sys, "frozen", False) and str(core) not in sys.path:
        sys.path.insert(0, str(core))
    return core


try:
    import webview
except ImportError:  # pragma: no cover - the packaged build always has it
    webview = None


# -- the bridge the splash calls ------------------------------------------ #

class Bridge:
    """``window.pywebview.api`` -- used only by the splash, never by the app.

    The state is stored under a private name on purpose. pywebview exposes a
    ``js_api`` object by recursively walking every *public* attribute, so a plain
    ``self.state`` here would hand it the window, the state would hand it the .NET
    window, and the walk would recurse through the accessibility tree until Python's
    stack ran out -- which also stalled the ``loaded`` event this shell waits for.
    """

    def __init__(self, state: DesktopState) -> None:
        self._state = state

    def quit(self) -> bool:
        self._state.request_quit()
        return True

    def retry(self) -> bool:
        if self._state.engine:
            self._state.engine.stop()
        threading.Thread(target=_boot, args=(self._state,), name="diglota-retry",
                         daemon=True).start()
        return True


# -- startup -------------------------------------------------------------- #

def _boot(state: DesktopState) -> None:
    log.info("boot thread entered; waiting for the splash to load")
    window = state.window
    try:
        if not state.splash_loaded.wait(10):
            log.warning("splash never reported loaded; starting the engine anyway")

        _ensure_core_path()
        from app.api import create_app, set_shutdown_hook

        asgi_app = create_app()
        set_shutdown_hook(asgi_app, state.request_quit)
        engine = Engine(state.settings, asgi_app=asgi_app)
        state.engine = engine
        log.info("starting the engine")
        ok = engine.start()
        if not ok:
            log.error("engine did not start: %s", engine.error)
            _js(window, "window.diglota && window.diglota.fail({}, {})".format(
                json.dumps(engine.error or "No reason was reported."),
                json.dumps(str(state.log_path))))
            return
    except Exception as exc:
        log.exception("desktop boot failed")
        _js(window, "window.diglota && window.diglota.fail({}, {})".format(
            json.dumps(f"{type(exc).__name__}: {exc}"),
            json.dumps(str(state.log_path))))
        return

    log.info("engine listening on %s", engine.url)
    _js(window, "window.diglota && window.diglota.ready()")
    # One beat, long enough to see the gloss arrive and short enough not to wait
    # for it: the splash is a hand-over, not a title screen.
    time.sleep(0.36)

    if window is None:
        log.warning("window is not available; skipping hand-over to the app")
        return

    state.navigated = True
    try:
        width, height = _fit_to_screen(*state.size)
        window.resize(width, height)
        # The splash was centred at its own size; growing it in place would push
        # the right and bottom edges off-screen. Put it back on the work area --
        # at the saved position if that is still reachable, otherwise centred.
        position = (_place(*state.position, width, height) if state.position
                    else _centered(width, height))
        log.info("window %sx%s at %s (work area %s)", width, height, position, _work_area())
        if position:
            window.move(*position)
        window.load_url(engine.url)
    except Exception:
        log.warning("could not hand over to the app", exc_info=True)


def _js(window: Any, code: str) -> None:
    if window is None:
        return
    try:
        window.evaluate_js(code)
    except Exception:
        log.debug("evaluate_js failed: %s", code, exc_info=True)


def _remember_theme(window: Any, state: DesktopState) -> None:
    """Read the theme the reader actually chose, a moment after the reader loads,
    so the next launch's splash does not flash paper at someone reading at night."""
    def work() -> None:
        time.sleep(1.2)
        try:
            theme = window.evaluate_js("document.documentElement.dataset.theme || ''")
        except Exception:
            return
        if theme in PALETTES:
            state.theme = theme
    threading.Thread(target=work, name="diglota-theme", daemon=True).start()


# -- logging and the last word on failure --------------------------------- #

def _setup_logging(settings: Settings) -> Path:
    global _ACTIVE_LOG_PATH
    _ensure_core_path()
    from app.logging_setup import configure_logging

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    path = settings.data_dir / "desktop.log"
    # Route desktop logs through a bounded RotatingFileHandler and redirect
    # missing stdout/stderr through logging rather than opening a second file
    # handle (which would prevent rollover on Windows).
    configure_logging(
        level=logging.INFO,
        log_file=path,
        console=False,
        redirect_stdio="missing",
    )
    _ACTIVE_LOG_PATH = path
    return path


def _splash_html(state: DesktopState) -> str:
    path = Path(__file__).resolve().parent / "splash.html"
    return path.read_text(encoding="utf-8").replace("__THEME__", state.theme)


def main() -> int:
    if webview is None:
        _message_box("The desktop app needs pywebview.\n\n"
                     "Run: pip install -r packages/win/requirements.txt")
        return 2
    if not _single_instance():
        return 0

    _ensure_core_path()
    from app.config import Settings, remove_server_info

    settings = Settings.load()
    log_path = _setup_logging(settings)
    log.info("desktop start: workspace=%s", WORKSPACE)

    state = DesktopState(settings=settings, log_path=log_path)
    state.load_ui()

    window = webview.create_window(
        APP_NAME,
        html=_splash_html(state),
        width=SPLASH_SIZE[0], height=SPLASH_SIZE[1],
        min_size=(560, 400),
        background_color=PALETTES[state.theme],
        js_api=Bridge(state),
    )
    state.window = window

    def on_loaded(*_args: object) -> None:
        if not state.navigated:
            state.splash_loaded.set()
        else:
            _remember_theme(window, state)

    def on_closing(*_args: object) -> None:
        state.capture_geometry()

    def on_closed(*_args: object) -> None:
        state.closed = True

    window.events.loaded += on_loaded
    window.events.closing += on_closing
    window.events.closed += on_closed

    try:
        webview.start(_boot, (state,), private_mode=False,
                      storage_path=str(settings.data_dir / "webview"))
    finally:
        if state.engine:
            state.engine.stop()
        remove_server_info(settings.server_file)
        state.save_ui()
        log.info("desktop stop")
    return 0


def _write_fallback_log(exc: BaseException) -> Path | None:
    """Write a crash record directly to disk when normal logging is not yet active."""
    candidates = [
        WORKSPACE / "data" / "desktop.log",
        Path(tempfile.gettempdir()) / "diglota-desktop.log",
    ]
    timestamp = datetime.now(UTC).isoformat(timespec="seconds")
    tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    entry = f"[{timestamp}] desktop app failed: {type(exc).__name__}: {exc}\n{tb}\n"
    for candidate in candidates:
        try:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            with open(candidate, "a", encoding="utf-8") as handle:
                handle.write(entry)
            return candidate
        except OSError:
            continue
    return None


def run() -> int:
    """Entry point that never dies silently: a windowed build has no console, so a
    startup failure writes the log and shows the one message it can."""
    global _ACTIVE_LOG_PATH
    _ACTIVE_LOG_PATH = None
    try:
        return main()
    except BaseException as exc:
        log.exception("desktop app failed")
        log_path = _ACTIVE_LOG_PATH
        if log_path is None:
            log_path = _write_fallback_log(exc)
        message = f"Diglota could not start.\n\n{type(exc).__name__}: {exc}"
        if log_path is not None:
            message += f"\n\nThe details are in:\n{log_path}"
        _message_box(message)
        return 1


__all__ = [
    "APP_NAME",
    "DEFAULT_SIZE",
    "MUTEX_NAME",
    "PALETTES",
    "PREFERRED_DESKTOP_PORTS",
    "SPLASH_SIZE",
    "WORKSPACE",
    "_RECT",
    "Bridge",
    "DesktopState",
    "Engine",
    "_boot",
    "_centered",
    "_destroy",
    "_dpi_scale",
    "_ensure_core_path",
    "_fit_to_screen",
    "_focus_existing",
    "_js",
    "_message_box",
    "_pick_desktop_port",
    "_place",
    "_remember_theme",
    "_setup_logging",
    "_single_instance",
    "_splash_html",
    "_window_process_name",
    "_work_area",
    "_workspace_root",
    "log",
    "main",
    "run",
    "webview",
]
