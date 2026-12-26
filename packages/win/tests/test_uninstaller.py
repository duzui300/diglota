"""Headless unit tests for packages/win/uninstaller.py."""

from __future__ import annotations

import ast
import queue
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

WIN = Path(__file__).resolve().parents[1]
if str(WIN) not in sys.path:
    sys.path.insert(0, str(WIN))

import setup_common as common  # noqa: E402
import uninstaller  # noqa: E402


def test_uninstaller_uses_only_stdlib_and_local_setup_modules() -> None:
    path = WIN / "uninstaller.py"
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


def test_guess_target_priority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Adjacent Diglota.exe wins
    exe_dir = tmp_path / "adjacent"
    exe_dir.mkdir()
    (exe_dir / common.APP_EXE).write_text("exe", encoding="utf-8")
    monkeypatch.setattr(sys, "executable", str(exe_dir / "Uninstall.exe"))
    assert uninstaller._guess_target() == exe_dir

    # 2. Registered install dir when no adjacent Diglota.exe
    other_dir = tmp_path / "empty_exe_dir"
    other_dir.mkdir()
    reg_dir = tmp_path / "registered"
    monkeypatch.setattr(sys, "executable", str(other_dir / "Uninstall.exe"))
    monkeypatch.setattr(common, "registered_install_dir", lambda: reg_dir)
    assert uninstaller._guess_target() == reg_dir

    # 3. Fallback to default_install_dir()
    fallback_dir = tmp_path / "fallback"
    monkeypatch.setattr(common, "registered_install_dir", lambda: None)
    monkeypatch.setattr(common, "default_install_dir", lambda: fallback_dir)
    assert uninstaller._guess_target() == fallback_dir


def test_temp_copy_and_is_temp_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Non-frozen returns None
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert uninstaller._temp_copy() is None

    # Frozen copies executable into temp dir
    src_exe = tmp_path / "Uninstall.exe"
    src_exe.write_bytes(b"binary")
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(src_exe))
    monkeypatch.setattr(uninstaller.tempfile, "gettempdir", lambda: str(temp_dir))

    copied = uninstaller._temp_copy()
    assert copied is not None and copied.is_file()
    assert copied.name.startswith("Diglota-Uninstall-")
    assert copied.read_bytes() == b"binary"

    assert uninstaller._is_temp_copy() is False
    monkeypatch.setattr(sys, "executable", str(copied))
    assert uninstaller._is_temp_copy() is True

    # Copy OSError returns None
    monkeypatch.setattr(
        uninstaller.shutil,
        "copy2",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("denied")),
    )
    assert uninstaller._temp_copy() is None


def test_relaunch_from_temp_success_and_oserror_logging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "install"
    target.mkdir()
    temp_exe = tmp_path / "Diglota-Uninstall-99.exe"
    temp_exe.write_bytes(b"exe")

    # Non-frozen -> None
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert uninstaller._relaunch_from_temp(target, silent=True, keep=True) is None

    # Frozen but _temp_copy fails -> None
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(target / "Uninstall.exe"))
    monkeypatch.setattr(uninstaller, "_temp_copy", lambda: None)
    assert uninstaller._relaunch_from_temp(target, silent=True, keep=True) is None

    # Silent relaunch relays stdout/stderr and returns child exit code
    monkeypatch.setattr(uninstaller, "_temp_copy", lambda: temp_exe)
    monkeypatch.setattr(
        uninstaller.subprocess,
        "run",
        lambda *_a, **_kw: SimpleNamespace(stdout="removed\n", stderr="warn\n", returncode=0),
    )
    assert uninstaller._relaunch_from_temp(target, silent=True, keep=True) == 0
    captured = capsys.readouterr()
    assert "removed" in captured.out
    assert "warn" in captured.err

    # Silent relaunch OSError logs to setup log, prints to stderr, returns 1
    def fail_run(*_a: object, **_kw: object) -> None:
        raise OSError("spawn failed")

    monkeypatch.setattr(uninstaller.subprocess, "run", fail_run)
    assert uninstaller._relaunch_from_temp(target, silent=True, keep=False) == 1
    captured2 = capsys.readouterr()
    assert "Diglota could not relaunch the uninstaller" in captured2.err
    assert "OSError: spawn failed" in captured2.err
    log_file = target / common.SETUP_LOG_NAME
    assert log_file.is_file()
    assert "OSError: spawn failed" in log_file.read_text(encoding="utf-8")

    # GUI relaunch success calls Popen and returns 0
    launched: list[list[str]] = []
    monkeypatch.setattr(uninstaller.subprocess, "Popen", lambda cmd, **_kw: launched.append(cmd))
    assert uninstaller._relaunch_from_temp(target, silent=False, keep=True) == 0
    assert len(launched) == 1
    assert "--ui" in launched[0] and "--keep-library" in launched[0]

    # GUI relaunch OSError logs and prints to stderr and returns 1
    def fail_popen(*_a: object, **_kw: object) -> None:
        raise OSError("gui spawn failed")

    monkeypatch.setattr(uninstaller.subprocess, "Popen", fail_popen)
    assert uninstaller._relaunch_from_temp(target, silent=False, keep=False) == 1
    captured3 = capsys.readouterr()
    assert "OSError: gui spawn failed" in captured3.err
    assert "OSError: gui spawn failed" in log_file.read_text(encoding="utf-8")


def test_finish_installed_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "install"
    target.mkdir()
    installed = target / common.UNINSTALL_EXE
    installed.write_text("exe", encoding="utf-8")

    deleted: list[tuple[Path, int, bool]] = []
    monkeypatch.setattr(
        common,
        "delete_self_later",
        lambda path, delay_seconds=2, remove_parent_if_empty=False: deleted.append(
            (path, delay_seconds, remove_parent_if_empty)
        ),
    )

    # Not running from temp copy -> no-op
    monkeypatch.setattr(uninstaller, "_is_temp_copy", lambda: False)
    uninstaller._finish_installed_copy(target, keep=False)
    assert deleted == []

    # Running from temp copy -> schedules delayed delete
    monkeypatch.setattr(uninstaller, "_is_temp_copy", lambda: True)
    uninstaller._finish_installed_copy(target, keep=False)
    assert deleted == [(installed, 3, True)]


def test_remove_silently_success_and_error_logging(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "install"
    target.mkdir()
    (target / common.APP_EXE).write_text("exe", encoding="utf-8")
    (target / "data").mkdir()
    (target / "data" / "diglot.db").write_text("db", encoding="utf-8")
    temp_dir = tmp_path / "tmp"
    temp_dir.mkdir()
    monkeypatch.setattr(common.tempfile, "gettempdir", lambda: str(temp_dir))

    monkeypatch.setattr(common, "app_is_running", lambda: False)
    monkeypatch.setattr(common, "remove_shortcuts", lambda: None)
    monkeypatch.setattr(common, "remove_uninstall_entry", lambda: None)
    monkeypatch.setattr(uninstaller, "_finish_installed_copy", lambda _t, _k: None)

    assert uninstaller.remove_silently(target, keep=True) == 0
    captured = capsys.readouterr()
    assert "Your lessons and settings were kept." in captured.out
    assert (target / "data" / "diglot.db").is_file()

    # SetupError (target no longer has Diglota.exe) -> logged and returns 1
    assert uninstaller.remove_silently(target, keep=True) == 1
    captured2 = capsys.readouterr()
    assert "Diglota was not removed" in captured2.err
    assert "does not look like" in captured2.err
    log_file = target / common.SETUP_LOG_NAME
    assert log_file.is_file()
    assert "does not look like" in log_file.read_text(encoding="utf-8")

    # Unexpected RuntimeError -> caught, logged with traceback, returns 1
    monkeypatch.setattr(
        common,
        "remove_install",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("unexpected unlink error")),
    )
    assert uninstaller.remove_silently(target, keep=False) == 1
    captured3 = capsys.readouterr()
    assert "RuntimeError: unexpected unlink error" in captured3.err
    log_text = log_file.read_text(encoding="utf-8")
    assert "RuntimeError: unexpected unlink error" in log_text
    assert "Traceback (most recent call last):" in log_text


class _StubUninstallerApp(uninstaller.UninstallerApp):
    """Subclass avoiding tk.Tk initialization for headless unit testing."""

    def __init__(self, target: Path, delete_library: bool = False) -> None:
        self.target = target
        self.delete_library = delete_library
        self.kept = not delete_library
        self.events = queue.Queue()
        self.busy = False
        self.after_calls: list[tuple[int, object]] = []
        self.destroyed = False
        self.detail_text = ""
        self.warning_text = ""
        self.warning_fg = ""
        self.done_calls: list[tuple[bool, bool]] = []
        self.error_calls: list[str] = []

        self.kit = cast(Any, SimpleNamespace(colors={"ink2": "#4b5148"}))
        self.root = cast(
            Any,
            SimpleNamespace(
                after=lambda ms, fn: self.after_calls.append((ms, fn)),
                destroy=self._mark_destroyed,
            ),
        )
        self.detail = cast(Any, SimpleNamespace(configure=self._set_detail))
        self.warning = cast(Any, SimpleNamespace(configure=self._set_warning))

    def _mark_destroyed(self) -> None:
        self.destroyed = True

    def _set_detail(self, **kw: Any) -> None:
        self.detail_text = str(kw.get("text", ""))

    def _set_warning(self, **kw: Any) -> None:
        self.warning_text = str(kw.get("text", ""))
        self.warning_fg = str(kw.get("fg", ""))

    def show_done(self, kept: bool, existed: bool) -> None:
        self.done_calls.append((kept, existed))

    def show_error(self, message: str) -> None:
        self.busy = False
        self.error_calls.append(message)


def test_uninstaller_app_work_poll_and_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "install"
    target.mkdir()
    (target / common.APP_EXE).write_text("exe", encoding="utf-8")
    app = _StubUninstallerApp(target, delete_library=False)

    assert "Nothing in that folder is touched." in app._warning_text()
    app._set_delete_library(True)
    assert "cannot be undone" in app.warning_text
    app._set_delete_library(False)
    assert "Nothing in that folder is touched." in app.warning_text

    monkeypatch.setattr(common, "app_is_running", lambda: True)
    monkeypatch.setattr(common, "close_running_app", lambda: True)
    monkeypatch.setattr(common, "remove_shortcuts", lambda: None)
    monkeypatch.setattr(common, "remove_uninstall_entry", lambda: None)
    monkeypatch.setattr(uninstaller, "_finish_installed_copy", lambda _t, _k: None)

    app.busy = True
    app._work()
    app._poll()
    assert app.busy is False
    assert app.done_calls == [(True, True)]

    # SetupError in _work logs and emits error
    target2 = tmp_path / "install2"
    target2.mkdir()
    app2 = _StubUninstallerApp(target2)
    monkeypatch.setattr(common, "app_is_running", lambda: True)
    monkeypatch.setattr(common, "close_running_app", lambda: False)
    app2.busy = True
    app2._work()
    app2._poll()
    assert app2.error_calls and "Diglota is still open" in app2.error_calls[0]
    assert (target2 / common.SETUP_LOG_NAME).is_file()

    # Unexpected RuntimeError in _work logs traceback
    app3 = _StubUninstallerApp(target2)
    monkeypatch.setattr(common, "app_is_running", lambda: False)
    monkeypatch.setattr(
        common,
        "remove_install",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom worker")),
    )
    app3.busy = True
    app3._work()
    app3._poll()
    assert app3.error_calls and "RuntimeError: boom worker" in app3.error_calls[0]

    # _close respects busy flag
    app3.busy = True
    app3._close()
    assert app3.destroyed is False
    app3.busy = False
    app3._close()
    assert app3.destroyed is True


def test_uninstaller_main_cli_parsing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(common, "attach_console", lambda: None)

    # Relaunch short-circuit returns relaunch exit code
    monkeypatch.setattr(uninstaller, "_relaunch_from_temp", lambda _t, _s, _k: 7)
    assert uninstaller.main(["--target", str(tmp_path), "--silent"]) == 7

    # Silent path calls remove_silently and delete_self_later when _is_temp_copy
    calls: list[tuple[Path, bool]] = []
    self_deletes: list[Path] = []

    def fake_remove_silently(target: Path, keep: bool) -> int:
        calls.append((target, keep))
        return 0

    monkeypatch.setattr(uninstaller, "_relaunch_from_temp", lambda _t, _s, _k: None)
    monkeypatch.setattr(uninstaller, "remove_silently", fake_remove_silently)
    monkeypatch.setattr(uninstaller, "_is_temp_copy", lambda: True)
    monkeypatch.setattr(common, "delete_self_later", lambda p, **_kw: self_deletes.append(p))

    rc = uninstaller.main(["--target", str(tmp_path), "--silent", "--delete-library"])
    assert rc == 0
    assert calls == [(tmp_path, False)]
    assert len(self_deletes) == 1

    # Default target uses _guess_target() and keep=True
    calls.clear()
    monkeypatch.setattr(uninstaller, "_guess_target", lambda: tmp_path / "guessed")
    monkeypatch.setattr(uninstaller, "_is_temp_copy", lambda: False)
    assert uninstaller.main(["--silent", "--keep-library"]) == 0
    assert calls == [(tmp_path / "guessed", True)]
