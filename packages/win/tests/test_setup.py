"""What the installer promises, tested without showing a window.

The promises are the interesting part: a reinstall must not eat the reader's
library, a payload must not be able to write outside the folder it was given,
and uninstalling must default to keeping the lessons and progress.

All of this lives in ``setup_common``; the windows are only a way to reach it.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

import pytest

WIN = Path(__file__).resolve().parents[1]          # packages/win
sys.path.insert(0, str(WIN))

import setup_common as common  # noqa: E402


def make_payload(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return path


def app_payload(path: Path, extra: dict[str, str] | None = None) -> Path:
    files = {"Diglota.exe": "program", "corpus/sample.md": "sample lesson"}
    files.update(extra or {})
    return make_payload(path, files)


# -- installing ----------------------------------------------------------- #

def test_a_payload_lands_in_the_chosen_folder(tmp_path: Path) -> None:
    payload = app_payload(tmp_path / "payload.zip")
    target = tmp_path / "install"

    report = common.install_from_payload(payload, target)

    assert (target / "Diglota.exe").read_text() == "program"
    assert (target / "corpus" / "sample.md").read_text() == "sample lesson"
    assert report.files == 2
    assert report.existed is False


def test_progress_reaches_the_last_file(tmp_path: Path) -> None:
    payload = app_payload(tmp_path / "payload.zip")
    seen: list[tuple[int, int]] = []

    common.install_from_payload(payload, tmp_path / "install",
                                progress=lambda done, total, _name: seen.append((done, total)))

    assert seen[-1] == (2, 2)


def test_an_existing_program_is_replaced(tmp_path: Path) -> None:
    target = tmp_path / "install"
    target.mkdir()
    (target / "Diglota.exe").write_text("old")

    common.install_from_payload(app_payload(tmp_path / "payload.zip"), target)

    assert (target / "Diglota.exe").read_text() == "program"


def test_the_readers_lessons_are_not_overwritten(tmp_path: Path) -> None:
    target = tmp_path / "install"
    (target / "corpus").mkdir(parents=True)
    (target / "corpus" / "sample.md").write_text("my own annotations")
    payload = app_payload(tmp_path / "payload.zip",
                          {"corpus/added.md": "a new sample"})

    report = common.install_from_payload(payload, target)

    assert (target / "corpus" / "sample.md").read_text() == "my own annotations"
    assert (target / "corpus" / "added.md").read_text() == "a new sample"
    assert report.kept == 1


def test_data_is_never_written_even_if_the_payload_contains_it(tmp_path: Path) -> None:
    target = tmp_path / "install"
    (target / "data").mkdir(parents=True)
    (target / "data" / "diglot.db").write_text("their library")
    payload = app_payload(tmp_path / "payload.zip", {
        "data/diglot.db": "not theirs",
        "data/new.db": "invented",
    })

    common.install_from_payload(payload, target)

    assert (target / "data" / "diglot.db").read_text() == "their library"
    assert not (target / "data" / "new.db").exists()


def test_a_payload_cannot_write_outside_the_folder(tmp_path: Path) -> None:
    payload = make_payload(tmp_path / "payload.zip", {
        "Diglota.exe": "program",
        "../escaped.txt": "should never land here",
    })

    with pytest.raises(common.SetupError, match="unsafe path"):
        common.install_from_payload(payload, tmp_path / "install")

    assert not (tmp_path / "escaped.txt").exists()


def test_a_payload_cannot_use_a_drive_letter(tmp_path: Path) -> None:
    payload = make_payload(tmp_path / "payload.zip", {
        "Diglota.exe": "program",
        "C:/Windows/escaped.txt": "nope",
    })

    with pytest.raises(common.SetupError, match="unsafe path"):
        common.install_from_payload(payload, tmp_path / "install")


def test_a_damaged_payload_says_so(tmp_path: Path) -> None:
    payload = tmp_path / "payload.zip"
    payload.write_text("this is not a zip")

    with pytest.raises(common.SetupError, match="damaged"):
        common.install_from_payload(payload, tmp_path / "install")


def test_a_missing_payload_says_so(tmp_path: Path) -> None:
    with pytest.raises(common.SetupError, match="payload is missing"):
        common.install_from_payload(tmp_path / "nope.zip", tmp_path / "install")


def test_a_payload_without_the_exe_is_refused(tmp_path: Path) -> None:
    payload = make_payload(tmp_path / "payload.zip", {"corpus/x.md": "x"})

    with pytest.raises(common.SetupError, match=r"without Diglota\.exe"):
        common.install_from_payload(payload, tmp_path / "install")


def test_cancelling_stops_the_copy(tmp_path: Path) -> None:
    payload = app_payload(tmp_path / "payload.zip", {"corpus/b.md": "b"})

    with pytest.raises(common.SetupError, match="cancelled"):
        common.install_from_payload(payload, tmp_path / "install",
                                    should_stop=lambda: True)


# -- removing ------------------------------------------------------------- #

def install_with_library(tmp_path: Path) -> Path:
    target = tmp_path / "install"
    (target / "corpus").mkdir(parents=True)
    (target / "data").mkdir()
    (target / "data" / "diglot.db").write_text("lib")
    (target / "corpus" / "mine.md").write_text("lesson")
    (target / "Diglota.exe").write_text("program")
    (target / "Uninstall.exe").write_text("remover")
    (target / "README.md").write_text("readme")
    (target / "_internal").mkdir()
    (target / "_internal" / "python313.dll").write_text("dll")
    return target


def test_removing_keeps_the_library_by_default(tmp_path: Path) -> None:
    target = install_with_library(tmp_path)

    report = common.remove_install(target, keep_library=True)

    assert report.kept_library is True
    assert not (target / "Diglota.exe").exists()
    assert not (target / "_internal").exists()
    assert (target / "data" / "diglot.db").read_text() == "lib"
    assert (target / "corpus" / "mine.md").read_text() == "lesson"


def test_removing_everything_deletes_the_folder(tmp_path: Path) -> None:
    target = install_with_library(tmp_path)

    common.remove_install(target, keep_library=False)

    assert not target.exists()


def test_a_folder_that_is_not_an_install_is_left_alone(tmp_path: Path) -> None:
    target = tmp_path / "documents"
    target.mkdir()
    (target / "notes.txt").write_text("keep me")

    with pytest.raises(common.SetupError, match="does not look like"):
        common.remove_install(target, keep_library=True)

    assert (target / "notes.txt").exists()


def test_an_empty_shell_is_removed_afterward(tmp_path: Path) -> None:
    target = tmp_path / "install"
    target.mkdir()
    (target / "Diglota.exe").write_text("program")

    common.remove_install(target, keep_library=True)

    assert not target.exists()


# -- small pieces --------------------------------------------------------- #

def test_uninstall_entry_points_at_this_folder(tmp_path: Path) -> None:
    target = tmp_path / "Programs" / "Diglota"

    values = common.uninstall_values(target, size_bytes=5 * 1024 * 1024)

    assert values["DisplayName"] == "Diglota"
    assert values["DisplayVersion"] == common.VERSION
    assert values["InstallLocation"] == str(target)
    assert values["UninstallString"] == f'"{target / "Uninstall.exe"}"'
    assert values["QuietUninstallString"] == f'"{target / "Uninstall.exe"}" --silent'
    assert values["EstimatedSize"] == 5 * 1024


def test_size_is_written_in_units_people_read() -> None:
    assert common.format_size(999) == "999 B"
    assert common.format_size(1536) == "1.5 KB"
    assert common.format_size(5 * 1024 ** 2) == "5.0 MB"


def test_the_default_folder_is_the_folder_setup_runs_from(tmp_path: Path,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable",
                        str(tmp_path / f"Diglota-Setup-{common.VERSION}.exe"))
    assert common.default_install_dir() == tmp_path


def test_from_a_checkout_the_current_folder_stands_in(tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.chdir(tmp_path)
    assert common.default_install_dir() == tmp_path


def test_the_saved_theme_is_respected(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "ui.json").write_text('{"theme": "night"}')
    assert common.saved_theme(tmp_path) == "night"


def test_an_unknown_or_missing_theme_falls_back_to_paper(tmp_path: Path) -> None:
    assert common.saved_theme(tmp_path) == "paper"
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "ui.json").write_text('{"theme": "neon"}')
    assert common.saved_theme(tmp_path) == "paper"


def test_powershell_quoting_survives_an_apostrophe() -> None:
    assert common._powershell_quote("C:\\Reader's Copy") == "'C:\\Reader''s Copy'"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows shortcuts")
def test_a_shortcut_is_actually_created(tmp_path: Path) -> None:
    target = tmp_path / "Diglota.exe"
    target.write_text("program")
    link = tmp_path / "Diglota.lnk"

    assert common.create_shortcut(link, target) is True
    assert link.is_file()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows shell folders")
def test_the_shortcut_folders_exist() -> None:
    assert common.start_menu_dir().is_dir()
    assert common.desktop_dir().is_dir()
    assert common._find_window("A window that cannot exist 4C1F00B2") is None


def test_a_window_only_counts_as_the_reader_when_diglota_owns_it() -> None:
    assert common._is_app_executable(r"C:\Apps\Diglota\Diglota.exe")
    assert common._is_app_executable(r"C:\Apps\Diglota\DIGLOTA.EXE")
    assert common._is_app_executable("C:/Apps/Diglota/Diglota.exe")
    assert common._is_app_executable("/opt/Diglota/diglota.exe")
    assert common._is_app_executable("Diglota.exe")
    assert common._is_app_executable("diglota.exe")
    assert not common._is_app_executable(r"C:\Apps\Diglota\\")
    assert not common._is_app_executable(r"C:\Windows\explorer.exe")
    assert not common._is_app_executable(
        r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    assert not common._is_app_executable("")


def test_the_payload_in_a_checkout_is_found_where_the_build_leaves_it() -> None:
    path = common.bundled_payload()
    if getattr(sys, "_MEIPASS", None):
        assert path.name == "payload.zip"
    else:
        assert path == WIN / "build" / "payload.zip"


# -- additional cross-platform helpers and error branches ----------------- #

def test_say_writes_stdout_stderr_and_handles_missing_or_broken_stream(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    common.say("hello")
    common.say("problem", error=True)
    captured = capsys.readouterr()
    assert captured.out == "hello\n"
    assert captured.err == "problem\n"

    # Windowed exe with sys.stdout == None does not raise
    monkeypatch.setattr(sys, "stdout", None)
    common.say("silent")

    # Broken stream raising OSError or ValueError is swallowed
    class _BrokenStream:
        def write(self, _text: str) -> int:
            raise OSError("closed pipe")

    monkeypatch.setattr(sys, "stderr", _BrokenStream())
    common.say("still safe", error=True)


def test_bundled_payload_frozen_layouts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    # Neither file exists -> defaults to root payload.zip
    assert common.bundled_payload() == tmp_path / "payload.zip"

    # PyInstaller 6 _internal/payload.zip layout
    internal = tmp_path / "_internal" / "payload.zip"
    internal.parent.mkdir(parents=True)
    internal.write_bytes(b"zip")
    assert common.bundled_payload() == internal

    # Root payload.zip takes precedence when present
    root_payload = tmp_path / "payload.zip"
    root_payload.write_bytes(b"zip")
    assert common.bundled_payload() == root_payload


def test_format_size_gigabytes() -> None:
    assert common.format_size(2 * 1024 ** 3) == "2.0 GB"


def test_guid_parses_known_folder_uuids() -> None:
    guid = common._guid(common._FOLDERID_DESKTOP)
    assert guid.data1 == 0xB4BFCC3A
    assert guid.data2 == 0xDB2C
    assert guid.data3 == 0x424C
    assert bytes(guid.data4) == bytes.fromhex("b0297fe99a87c641")


def test_shortcut_directories_and_remove_shortcuts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Fallback paths when _known_folder returns None
    monkeypatch.setattr(common, "_known_folder", lambda _fid: None)
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert common.start_menu_dir() == (
        tmp_path / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    )
    assert common.start_menu_shortcut().name == f"{common.APP_NAME}.lnk"
    assert common.desktop_shortcut().name == f"{common.APP_NAME}.lnk"

    # When _known_folder resolves a directory, it is used directly
    known_dir = tmp_path / "Known"
    monkeypatch.setattr(common, "_known_folder", lambda _fid: known_dir)
    assert common.start_menu_dir() == known_dir
    assert common.desktop_dir() == known_dir

    # remove_shortcuts removes existing .lnk files, ignores missing files, and swallows OSError
    sm_link = tmp_path / "sm.lnk"
    dk_link = tmp_path / "dk.lnk"
    sm_link.write_text("shortcut", encoding="utf-8")
    monkeypatch.setattr(common, "start_menu_shortcut", lambda: sm_link)
    monkeypatch.setattr(common, "desktop_shortcut", lambda: dk_link)
    common.remove_shortcuts()
    assert not sm_link.exists()

    # Swallow OSError when unlink fails (e.g. shortcut path is a non-empty directory)
    bad_dir = tmp_path / "not_a_file"
    bad_dir.mkdir()
    (bad_dir / "child").write_text("x", encoding="utf-8")
    monkeypatch.setattr(common, "start_menu_shortcut", lambda: bad_dir)
    common.remove_shortcuts()
    assert bad_dir.exists()


def test_non_win32_guards_return_safe_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(common.sys, "platform", "linux")
    common.attach_console()
    assert common._known_folder(common._FOLDERID_DESKTOP) is None
    assert common.create_shortcut(tmp_path / "a.lnk", tmp_path / "Diglota.exe") is False
    common.write_uninstall_entry(tmp_path)
    assert common.registered_install_dir() is None
    common.remove_uninstall_entry()
    assert common._find_window("Diglota") is None
    assert common._find_app_window() is None
    assert common.app_is_running() is False
    assert common.close_running_app(timeout=0.1) is True
    common.delete_self_later(tmp_path / "Uninstall.exe")


def test_folder_size_and_member_target_empty_name(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "a.bin").write_bytes(b"12345")
    (tmp_path / "sub" / "b.bin").write_bytes(b"1234567890")
    assert common.folder_size(tmp_path) == 15
    assert common._member_target(tmp_path, "///") is None


def test_install_from_payload_skips_empty_member_and_wraps_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = app_payload(tmp_path / "payload.zip")

    # Simulate _member_target returning None for one archive entry
    real_member_target = common._member_target

    def skip_sample(root: Path, member: str) -> Path | None:
        if member == "corpus/sample.md":
            return None
        return real_member_target(root, member)

    monkeypatch.setattr(common, "_member_target", skip_sample)
    target = tmp_path / "install"
    report = common.install_from_payload(payload, target)
    assert report.files == 1
    assert not (target / "corpus" / "sample.md").exists()

    # OSError during installation is wrapped in SetupError
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("file", encoding="utf-8")
    with pytest.raises(common.SetupError, match="Could not write to"):
        common.install_from_payload(payload, blocker / "nested")


def test_force_remove_clears_readonly_and_swallows_retry_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "readonly.txt"
    target.write_text("x", encoding="utf-8")

    chmod_calls: list[tuple[str, int]] = []
    removed_paths: list[str] = []

    def fake_chmod(path: str, mode: int) -> None:
        chmod_calls.append((path, mode))

    monkeypatch.setattr(common.os, "chmod", fake_chmod)
    common._force_remove(lambda p: removed_paths.append(p), str(target), None)
    assert chmod_calls == [(str(target), 0o700)]
    assert removed_paths == [str(target)]

    # Retry OSError is swallowed
    def fail_remove(_path: str) -> None:
        raise OSError("still locked")

    common._force_remove(fail_remove, str(target), None)


def test_remove_install_handles_missing_dir_and_oserrors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Missing directory returns removed=0 without raising
    missing = tmp_path / "does_not_exist"
    report = common.remove_install(missing, keep_library=True)
    assert report == common.RemovalReport(path=missing, kept_library=True, removed=0)

    # OSError during entry unlink is swallowed
    target = tmp_path / "install"
    target.mkdir()
    exe = target / "Diglota.exe"
    readme = target / "README.md"
    exe.write_text("program", encoding="utf-8")
    readme.write_text("readme", encoding="utf-8")

    real_unlink = Path.unlink

    def flaky_unlink(self: Path, *args: object, **kwargs: object) -> None:
        if self.name == "README.md":
            raise OSError("locked")
        real_unlink(self)

    def fail_rmdir(self: Path) -> None:
        raise OSError("cannot rmdir")

    monkeypatch.setattr(Path, "unlink", flaky_unlink)
    monkeypatch.setattr(Path, "rmdir", fail_rmdir)

    res = common.remove_install(target, keep_library=True)
    assert res.kept_library is True
    assert res.removed == 1
    assert not exe.exists()
    assert readme.exists()

    # OSError during empty-dir rmdir is also swallowed
    empty_target = tmp_path / "install_empty"
    empty_target.mkdir()
    (empty_target / "Diglota.exe").write_text("program", encoding="utf-8")
    res2 = common.remove_install(empty_target, keep_library=True)
    assert res2.removed == 1
    assert empty_target.exists()


# -- PowerShell env passing & Unicode single-quote hardening -------------- #

def test_powershell_quoting_escapes_all_unicode_single_quote_delimiters() -> None:
    raw = "A'B\u2018C\u2019D\u201aE\u201bF"
    quoted = common._powershell_quote(raw)
    assert quoted == "'A''B\u2018\u2018C\u2019\u2019D\u201a\u201aE\u201b\u201bF'"


def test_create_shortcut_passes_paths_via_env_and_preserves_environ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess
    from types import SimpleNamespace

    monkeypatch.setattr(common.sys, "platform", "win32")
    monkeypatch.setenv("DIGLOTA_INHERITED_SENTINEL", "keep-me")

    tricky_dir = tmp_path / "Reader's \u2018Copy\u2019; $(calc)"
    tricky_dir.mkdir()
    target = tricky_dir / "Diglota.exe"
    target.write_text("exe", encoding="utf-8")
    link = tmp_path / "Links" / "Diglota\u201a\u201b.lnk"
    desc = "Reader's \u2019App"

    captured: dict[str, object] = {}

    def fake_run(cmd: list[str], **kwargs: object) -> SimpleNamespace:
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        link.write_bytes(b"lnk")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(common.subprocess, "run", fake_run)
    assert common.create_shortcut(link, target, description=desc) is True

    cmd = captured["cmd"]
    assert isinstance(cmd, list)
    script = cmd[-1]
    assert "$env:DIGLOTA_LINK" in script
    assert "$env:DIGLOTA_TARGET" in script
    assert "$env:DIGLOTA_WORKDIR" in script
    assert "$env:DIGLOTA_ICON" in script
    assert "$env:DIGLOTA_DESC" in script
    assert "calc" not in script
    assert "\u2018" not in script
    assert "\u2019" not in script

    kwargs = captured["kwargs"]
    assert isinstance(kwargs, dict)
    env = kwargs["env"]
    assert isinstance(env, dict)
    assert env["DIGLOTA_INHERITED_SENTINEL"] == "keep-me"
    assert env["DIGLOTA_LINK"] == str(link)
    assert env["DIGLOTA_TARGET"] == str(target)
    assert env["DIGLOTA_WORKDIR"] == str(target.parent)
    assert env["DIGLOTA_ICON"] == f"{target},0"
    assert env["DIGLOTA_DESC"] == desc

    # Rejects NUL bytes without invoking subprocess.run
    called = False

    def fail_run(*_args: object, **_kwargs: object) -> None:
        nonlocal called
        called = True

    monkeypatch.setattr(common.subprocess, "run", fail_run)
    assert common.create_shortcut(Path("bad\x00.lnk"), target) is False
    assert common.create_shortcut(link, target, description="bad\x00desc") is False
    assert called is False

    # Handles OSError and TimeoutExpired cleanly
    def raise_timeout(*_args: object, **_kwargs: object) -> None:
        raise subprocess.TimeoutExpired(cmd=["powershell.exe"], timeout=30)

    monkeypatch.setattr(common.subprocess, "run", raise_timeout)
    assert common.create_shortcut(link, target) is False


def test_delete_self_later_passes_paths_via_env_and_rejects_nul(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(common.sys, "platform", "win32")
    monkeypatch.setenv("DIGLOTA_INHERITED_SENTINEL", "keep-me")

    tricky_dir = tmp_path / "O'Brien \u2018Dir\u2019; $(whoami)"
    tricky_exe = tricky_dir / "Uninstall\u201a.exe"

    calls: list[tuple[list[str], dict[str, object]]] = []

    def fake_popen(cmd: list[str], **kwargs: object) -> None:
        calls.append((cmd, kwargs))

    monkeypatch.setattr(common.subprocess, "Popen", fake_popen)

    # Without remove_parent_if_empty, delay clamped to >= 1
    common.delete_self_later(tricky_exe, delay_seconds=0, remove_parent_if_empty=False)
    assert len(calls) == 1
    cmd, kwargs = calls[0]
    script = cmd[-1]
    assert "Start-Sleep -Seconds 1;" in script
    assert "$env:DIGLOTA_DELETE_PATH" in script
    assert "$env:DIGLOTA_DELETE_PARENT" not in script
    assert "whoami" not in script
    assert "\u2018" not in script
    env = kwargs["env"]
    assert isinstance(env, dict)
    assert env["DIGLOTA_INHERITED_SENTINEL"] == "keep-me"
    assert env["DIGLOTA_DELETE_PATH"] == str(tricky_exe)
    assert "DIGLOTA_DELETE_PARENT" not in env

    # With remove_parent_if_empty=True
    common.delete_self_later(tricky_exe, delay_seconds=4, remove_parent_if_empty=True)
    assert len(calls) == 2
    cmd2, kwargs2 = calls[1]
    script2 = cmd2[-1]
    assert "Start-Sleep -Seconds 4;" in script2
    assert "$env:DIGLOTA_DELETE_PARENT" in script2
    assert "whoami" not in script2
    env2 = kwargs2["env"]
    assert isinstance(env2, dict)
    assert env2["DIGLOTA_DELETE_PATH"] == str(tricky_exe)
    assert env2["DIGLOTA_DELETE_PARENT"] == str(tricky_dir)

    # NUL byte in path is rejected without invoking Popen
    calls.clear()
    common.delete_self_later(Path("bad\x00Uninstall.exe"))
    assert calls == []

    # OSError from Popen is swallowed
    def raise_oserror(*_args: object, **_kwargs: object) -> None:
        raise OSError("no powershell")

    monkeypatch.setattr(common.subprocess, "Popen", raise_oserror)
    common.delete_self_later(tricky_exe)


# -- setup error logging -------------------------------------------------- #

def test_log_setup_error_writes_to_target_and_falls_back_to_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "install"
    target.mkdir()
    temp_dir = tmp_path / "temp"
    temp_dir.mkdir()
    monkeypatch.setattr(common.tempfile, "gettempdir", lambda: str(temp_dir))

    try:
        raise RuntimeError("boom in target")
    except RuntimeError as exc:
        written = common.log_setup_error("installer (silent)", exc, target)

    assert written == target / common.SETUP_LOG_NAME
    assert written is not None and written.is_file()
    content = written.read_text(encoding="utf-8")
    assert "installer (silent)" in content
    assert "RuntimeError: boom in target" in content
    assert "Traceback (most recent call last):" in content

    # Missing target falls back to temp dir without recreating target
    missing = tmp_path / "deleted-folder"
    try:
        raise OSError("disk full")
    except OSError as exc:
        fallback = common.log_setup_error("uninstaller (silent)", exc, missing)

    assert not missing.exists()
    assert fallback == temp_dir / common.SETUP_LOG_NAME
    assert fallback is not None and "OSError: disk full" in fallback.read_text(encoding="utf-8")

    # When every candidate fails to open, returns None without raising
    def fail_open(*_args: object, **_kwargs: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr("builtins.open", fail_open)
    assert common.log_setup_error("installer", RuntimeError("x"), target) is None


# -- mocked winreg and close_running_app helpers -------------------------- #

def test_winreg_uninstall_entry_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(common.sys, "platform", "win32")
    store: dict[str, dict[str, tuple[int, object]]] = {}
    deleted: list[str] = []

    class _FakeKey:
        def __init__(self, subkey: str) -> None:
            self.subkey = subkey

        def __enter__(self) -> _FakeKey:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

    def create_key(_root: object, subkey: str) -> _FakeKey:
        store.setdefault(subkey, {})
        return _FakeKey(subkey)

    def open_key(_root: object, subkey: str) -> _FakeKey:
        if subkey not in store:
            raise FileNotFoundError(subkey)
        return _FakeKey(subkey)

    def set_value_ex(key: _FakeKey, name: str, _reserved: int, kind: int, value: object) -> None:
        store[key.subkey][name] = (kind, value)

    def query_value_ex(key: _FakeKey, name: str) -> tuple[object, int]:
        kind, value = store[key.subkey][name]
        return value, kind

    def delete_key(_root: object, subkey: str) -> None:
        if subkey not in store:
            raise FileNotFoundError(subkey)
        del store[subkey]
        deleted.append(subkey)

    fake_winreg = SimpleNamespace(
        HKEY_CURRENT_USER=1,
        REG_DWORD=4,
        REG_SZ=1,
        CreateKey=create_key,
        OpenKey=open_key,
        SetValueEx=set_value_ex,
        QueryValueEx=query_value_ex,
        DeleteKey=delete_key,
    )
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)

    assert common.registered_install_dir() is None
    common.write_uninstall_entry(tmp_path, size_bytes=2048)
    assert common.registered_install_dir() == tmp_path
    common.remove_uninstall_entry()
    assert deleted == [common.UNINSTALL_KEY]
    # Deleting again is a no-op (FileNotFoundError swallowed)
    common.remove_uninstall_entry()
    assert common.registered_install_dir() is None


def test_close_running_app_win32_flow(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(common.sys, "platform", "win32")

    # No running window returns True immediately
    monkeypatch.setattr(common, "_find_app_window", lambda: None)
    assert common.close_running_app(timeout=0.1) is True

    # Running window receives WM_CLOSE and exits
    posted: list[tuple[object, int, int, int]] = []
    fake_user32 = SimpleNamespace(
        PostMessageW=lambda h, msg, w, lparam: posted.append((h, msg, w, lparam))
    )
    monkeypatch.setattr(common.ctypes, "windll", SimpleNamespace(user32=fake_user32), raising=False)
    monkeypatch.setattr(common, "_find_app_window", lambda: 0x1234)
    states = iter([True, False])
    monkeypatch.setattr(common, "app_is_running", lambda: next(states, False))

    assert common.close_running_app(timeout=2.0) is True
    assert len(posted) == 1
    assert posted[0][1] == 0x0010


