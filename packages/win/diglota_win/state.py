"""Desktop window state and UI JSON persistence."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.config import Settings
    from diglota_win.engine import Engine

DEFAULT_SIZE = (1280, 860)
PALETTES = {"paper": "#e9ece0", "sepia": "#e4d6bd", "night": "#151d17"}

log = logging.getLogger("diglot.desktop")


@dataclass
class DesktopState:
    settings: Settings
    log_path: Path
    engine: Engine | None = None
    window: Any | None = None
    theme: str = "paper"
    size: tuple[int, int] = DEFAULT_SIZE
    position: tuple[int, int] | None = None
    geometry: dict[str, int] | None = None
    navigated: bool = False
    splash_loaded: threading.Event = field(default_factory=threading.Event)
    closed: bool = False

    @property
    def ui_file(self) -> Path:
        return self.settings.data_dir / "ui.json"

    def load_ui(self) -> None:
        try:
            data = json.loads(self.ui_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        theme = data.get("theme")
        if theme in PALETTES:
            self.theme = theme
        saved = data.get("window")
        if isinstance(saved, dict):
            try:
                width, height = int(saved["width"]), int(saved["height"])
            except (KeyError, TypeError, ValueError):
                return
            # Fitted to the screen later, in _boot: before the GUI starts this
            # process is not yet DPI-aware, so "the screen" is not yet measured in
            # the units the window will use.
            if width >= 640 and height >= 480:
                self.size = (width, height)
            try:
                self.position = (int(saved["x"]), int(saved["y"]))
            except (KeyError, TypeError, ValueError):
                self.position = None

    def capture_geometry(self) -> None:
        """Read the window rectangle while it still exists.

        Called from the ``closing`` event, not after ``webview.start`` returns:
        by then the native window is gone and ``window.width`` raises, which is
        how the first version silently saved no geometry at all.
        """
        if self.window is None:
            return
        try:
            self.geometry = {
                "width": int(self.window.width), "height": int(self.window.height),
                "x": int(self.window.x), "y": int(self.window.y),
            }
        except Exception:
            log.debug("could not read window geometry", exc_info=True)

    def save_ui(self) -> None:
        data: dict[str, Any] = {"theme": self.theme}
        if self.geometry:
            data["window"] = self.geometry
        try:
            self.ui_file.parent.mkdir(parents=True, exist_ok=True)
            self.ui_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        except OSError:
            log.warning("could not save window state", exc_info=True)

    def request_quit(self) -> None:
        """What the in-app *Quit* button reaches, through the server's hook."""
        if self.engine:
            self.engine.stop()
        if self.window is not None:
            self.capture_geometry()   # destroy() may not raise `closing`
            # Let the HTTP response leave first: this is called from a request thread.
            threading.Timer(0.35, _destroy, args=(self.window,)).start()


def _destroy(window: Any) -> None:
    try:
        window.destroy()
    except Exception:
        pass
