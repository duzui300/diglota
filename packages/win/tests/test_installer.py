"""Headless unit tests for packages/win/installer.py."""

from __future__ import annotations

import ast
import queue
import sys
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

WIN = Path(__file__).resolve().parents[1]
if str(WIN) not in sys.path:
    sys.path.insert(0, str(WIN))

import installer  # noqa: E402
import setup_common as common  # noqa: E402


def _make_payload(path: Path, extra: dict[str, str] | None = None) -> Path:
    files = {"Diglota.exe": "program", "corpus/sample.md": "sample"}
    files.update(extra or {})
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return path


def test_installer_uses_only_stdlib_and_local_setup_modules() -> None:
    path = WIN / "installer.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    allowed_local = {"setup_common", "setup_ui"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".", 1)[0])
    non_stdlib = imported - sys.stdlib_module_names - allowed_local
    assert non_stdlib == set()


def test_install_silently_happy_path_and_shortcut_warnings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = _make_payload(tmp_path / "payload.zip")
    target = tmp_path / "install"
    shortcuts: list[tuple[Path, Path]] = []
    registry_calls: list[tuple[Path, int]] = []

    def fake_create_shortcut(link: Path, exe: Path, **_kw: object) -> bool:
        shortcuts.append((link, exe))
        return True

    monkeypatch.setattr(common, "app_is_running", lambda: False)
    monkeypatch.setattr(common, "start_menu_shortcut", lambda: tmp_path / "start.lnk")
    monkeypatch.setattr(common, "desktop_shortcut", lambda: tmp_path / "desktop.lnk")
    monkeypatch.setattr(common, "create_shortcut", fake_create_shortcut)
    monkeypatch.setattr(
        common,
        "write_uninstall_entry",
        lambda d, size=0: registry_calls.append((d, size)),
    )

    assert installer.install_silently(target, payload, desktop=True) == 0
    captured = capsys.readouterr()
    assert f"Diglota {common.VERSION} installed to {target}" in captured.out
    assert captured.err == ""
    assert len(shortcuts) == 2
    assert len(registry_calls) == 1

    # Shortcut failures emit warnings on stderr while still succeeding
    monkeypatch.setattr(common, "create_shortcut", lambda _link, _exe, **_kw: False)
    assert installer.install_silently(target, payload, desktop=True) == 0
    captured2 = capsys.readouterr()
    assert "Start menu shortcut could not be created" in captured2.err
    assert "desktop shortcut could not be created" in captured2.err


def test_install_silently_logs_setup_error_and_unexpected_exception(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "install"
    target.mkdir()
    temp_dir = tmp_path / "tmp"
    temp_dir.mkdir()
    monkeypatch.setattr(common.tempfile, "gettempdir", lambda: str(temp_dir))

    # App running and fails to close -> SetupError
    monkeypatch.setattr(common, "app_is_running", lambda: True)
    monkeypatch.setattr(common, "close_running_app", lambda: False)
    assert installer.install_silently(target, tmp_path / "missing.zip", desktop=False) == 1
    captured = capsys.readouterr()
    assert "Diglota was not installed" in captured.err
    assert "Diglota is open" in captured.err
    log_file = target / common.SETUP_LOG_NAME
    assert log_file.is_file()
    assert "Diglota is open" in log_file.read_text(encoding="utf-8")

    # Unexpected RuntimeError is caught, logged with traceback, and returns 1
    payload = _make_payload(tmp_path / "payload.zip")
    monkeypatch.setattr(common, "app_is_running", lambda: False)
    monkeypatch.setattr(common, "create_shortcut", lambda *_a, **_kw: True)

    def boom_registry(*_a: object, **_kw: object) -> None:
        raise RuntimeError("registry denied")

    monkeypatch.setattr(common, "write_uninstall_entry", boom_registry)
    assert installer.install_silently(target, payload, desktop=False) == 1
    captured2 = capsys.readouterr()
    assert "RuntimeError: registry denied" in captured2.err
    log_text = log_file.read_text(encoding="utf-8")
    assert "RuntimeError: registry denied" in log_text
    assert "Traceback (most recent call last):" in log_text


class _StubInstallerApp(installer.InstallerApp):
    """Subclass avoiding tk.Tk initialization for headless unit testing."""

    def __init__(self, target: Path, payload: Path, desktop: bool = True) -> None:
        self.target = target
        self.payload = payload
        self.want_desktop_shortcut = desktop
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.busy = False
        self.exit_code = 0
        self.report = None
        self.shortcut_ok = True
        self.shown_done = False
        self.shown_errors: list[str] = []
        self.after_calls: list[tuple[int, object]] = []
        self.destroyed = False
        self.detail_text = ""
        self.bar_fraction = 0.0
        self.count_text = ""

        self.kit = cast(
            Any,
            SimpleNamespace(
                px=lambda v: int(v),
                font=lambda fam, sz, wt="normal": (fam, -sz, wt),
                measure=lambda text, _font: len(text) * 8,
            ),
        )
        self.root = cast(
            Any,
            SimpleNamespace(
                after=lambda ms, fn: self.after_calls.append((ms, fn)),
                destroy=self._mark_destroyed,
            ),
        )
        self.detail = cast(Any, SimpleNamespace(configure=self._set_detail))
        self.bar = cast(Any, SimpleNamespace(set=self._set_bar))
        self.count = cast(Any, SimpleNamespace(configure=self._set_count))

    def _mark_destroyed(self) -> None:
        self.destroyed = True

    def _set_detail(self, **kw: Any) -> None:
        self.detail_text = str(kw.get("text", ""))

    def _set_bar(self, fraction: float) -> None:
        self.bar_fraction = fraction

    def _set_count(self, **kw: Any) -> None:
        self.count_text = str(kw.get("text", ""))

    def show_done(self) -> None:
        self.shown_done = True

    def show_error(self, message: str) -> None:
        self.busy = False
        self.shown_errors.append(message)


def test_installer_app_work_and_event_handling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = _make_payload(tmp_path / "payload.zip")
    target = tmp_path / "install"
    app = _StubInstallerApp(target, payload, desktop=True)

    monkeypatch.setattr(common, "app_is_running", lambda: True)
    monkeypatch.setattr(common, "close_running_app", lambda: True)
    monkeypatch.setattr(common, "create_shortcut", lambda *_a, **_kw: True)
    monkeypatch.setattr(common, "write_uninstall_entry", lambda *_a, **_kw: None)

    app.busy = True
    app._work()
    app._poll()

    assert app.shown_done is True
    assert app.busy is False
    assert app.exit_code == 0
    assert app.report is not None and app.report.path == target

    # SetupError in _work logs and emits error event
    app2 = _StubInstallerApp(target, tmp_path / "missing.zip", desktop=False)
    monkeypatch.setattr(common, "app_is_running", lambda: True)
    monkeypatch.setattr(common, "close_running_app", lambda: False)
    app2.busy = True
    app2._work()
    app2._poll()
    assert app2.exit_code == 1
    assert app2.shown_errors and "Diglota is still open" in app2.shown_errors[0]
    assert (target / common.SETUP_LOG_NAME).is_file()

    # Unexpected RuntimeError in _work logs traceback and emits error event
    app3 = _StubInstallerApp(target, payload, desktop=False)
    monkeypatch.setattr(common, "app_is_running", lambda: False)
    monkeypatch.setattr(
        common,
        "install_from_payload",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("unexpected crash")),
    )
    app3.busy = True
    app3._work()
    app3._poll()
    assert app3.exit_code == 1
    assert app3.shown_errors and "RuntimeError: unexpected crash" in app3.shown_errors[0]
    assert "RuntimeError: unexpected crash" in (target / common.SETUP_LOG_NAME).read_text(encoding="utf-8")


def test_installer_app_helpers_and_open_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "install"
    target.mkdir()
    app = _StubInstallerApp(target, tmp_path / "payload.zip")

    assert "first time you open it" in app._note_text()
    (target / common.APP_EXE).write_text("exe", encoding="utf-8")
    assert "earlier copy is here" in app._note_text()
    (target / "data").mkdir()
    assert "library is already here" in app._note_text()

    app._set_desktop_shortcut(False)
    assert app.want_desktop_shortcut is False
    assert isinstance(app._short_path(120), str)

    # _close is ignored while busy, destroys when idle
    app.busy = True
    app._close()
    assert app.destroyed is False
    app.busy = False
    app._close()
    assert app.destroyed is True

    # _open success schedules destroy; OSError shows error
    launched: list[Any] = []
    monkeypatch.setattr(installer.subprocess, "Popen", lambda cmd, cwd=None: launched.append((cmd, cwd)))
    app._open()
    assert len(launched) == 1
    assert app.after_calls

    def fail_popen(*_a: object, **_kw: object) -> None:
        raise OSError("cannot launch")

    monkeypatch.setattr(installer.subprocess, "Popen", fail_popen)
    app._open()
    assert app.shown_errors and "Could not start Diglota" in app.shown_errors[-1]


def test_installer_main_cli_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[Path, Path, bool]] = []

    def fake_install_silently(target: Path, payload: Path, desktop: bool) -> int:
        calls.append((target, payload, desktop))
        return 0

    monkeypatch.setattr(common, "attach_console", lambda: None)
    monkeypatch.setattr(installer, "install_silently", fake_install_silently)

    custom_dir = tmp_path / "dest"
    custom_payload = tmp_path / "p.zip"
    rc = installer.main([
        "--silent",
        "--dir", str(custom_dir),
        "--no-desktop-shortcut",
        "--payload", str(custom_payload),
    ])
    assert rc == 0
    assert calls == [(custom_dir, custom_payload, False)]

    # Defaults use default_install_dir() and bundled_payload()
    calls.clear()
    monkeypatch.setattr(common, "default_install_dir", lambda: tmp_path / "default_dir")
    monkeypatch.setattr(common, "bundled_payload", lambda: tmp_path / "default_payload.zip")
    assert installer.main(["--silent"]) == 0
    assert calls == [(tmp_path / "default_dir", tmp_path / "default_payload.zip", True)]
