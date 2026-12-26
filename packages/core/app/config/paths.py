"""Workspace/bundle root path resolution, ``.env`` loading, and corpus path helper."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any


def _workspace_root() -> Path:
    """Where the reader's own things live: ``data/``, ``corpus/``, ``.env``.

    Two layouts reach this file. In a checkout it is
    ``<root>/packages/core/app/config/paths.py``, so the root is four parents up.
    In a packaged desktop build the source sits inside the bundle but the reader's
    database must not: ``data/`` belongs next to the executable, where it is
    writable and visible, not inside PyInstaller's extraction directory. The
    frozen check is therefore about *writes*, not about resources -- those are
    found through :data:`BUNDLE_ROOT` instead.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[4]


PROJECT_ROOT = _workspace_root()

# Read-only resources that ship with the app -- the web UI. In a checkout that is
# the repository itself; frozen, PyInstaller has unpacked the same tree under
# ``sys._MEIPASS``. Keeping the two roots apart is what lets an installed copy keep
# its ``data/`` beside the .exe while still finding its own HTML.
BUNDLE_ROOT = Path(getattr(sys, "_MEIPASS", PROJECT_ROOT))
UI_DIR = BUNDLE_ROOT / "packages" / "ui" / "static"
STATIC_DIR = UI_DIR
LEXICONS_DIR = BUNDLE_ROOT / "lexicons"

# Where the diglot articles live. ``corpus/`` beside the project by default, so a
# fresh clone has somewhere obvious to put them, and ``DIGLOT_CORPUS`` moves it --
# the corpus is the reader's own shelf of hand-made lessons and is not shipped with
# the app. The app runs perfectly well with none: import a link and it writes a
# lesson of its own.
DEFAULT_CORPUS = PROJECT_ROOT / "corpus"
DEFAULT_DATA = PROJECT_ROOT / "data"


def _env_candidates() -> tuple[Path, ...]:
    paths: list[Path] = []
    explicit = os.environ.get("DIGLOT_ENV_FILE", "").strip()
    if explicit:
        paths.append(Path(explicit))
    paths.append(PROJECT_ROOT / ".env")
    return tuple(paths)


def load_env() -> Path | None:
    """Load the first ``.env`` that exists. Returns the path used, if any.

    ``override=False`` throughout: a variable already set in the real
    environment wins over the file, which is what you want when running tests
    or pointing the app at a different model for one session.
    """
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - dependency is in requirements
        return None
    for path in _env_candidates():
        if path.is_file():
            load_dotenv(path, override=False)
            return path
    load_dotenv(override=False)
    return None


def _config_package() -> Any:
    return sys.modules.get(__package__ or "")


def corpus_dir() -> Path:
    """The corpus this machine is configured with.

    For the test suite and the corpus tools, which run against whatever corpus the
    developer has rather than a path written into the code. The tests that need a
    real corpus skip when there is not one, so a fresh clone runs green.
    """
    pkg = _config_package()
    settings_cls: Any = getattr(pkg, "Settings", None) if pkg is not None else None
    if settings_cls is None:
        from .settings import Settings

        settings_cls = Settings
    return Path(settings_cls.load().corpus_dir)
