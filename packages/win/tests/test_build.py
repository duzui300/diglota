"""Unit tests for packages/win/build.py using mocked subprocesses and tmp_path."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

import build as win_build


def test_build_app_orchestrates_icon_lexicons_pyinstaller_and_companion_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_root = tmp_path / "repo"
    fake_here = fake_root / "packages" / "win"
    fake_dist = fake_here / "dist" / "Diglota"
    fake_icon = fake_here / "assets" / "diglota.ico"

    (fake_root / "corpus").mkdir(parents=True)
    (fake_root / "corpus" / "sample.md").write_text("hola\n", encoding="utf-8")
    (fake_root / "README.md").write_text("# Diglota\n", encoding="utf-8")
    (fake_root / "LICENSE").write_text("MIT\n", encoding="utf-8")
    (fake_root / ".env.example").write_text("LLM_MODEL=\n", encoding="utf-8")
    (fake_root / "tools").mkdir(parents=True)
    (fake_root / "tools" / "build_lexicons.py").write_text("# stub\n", encoding="utf-8")
    fake_here.mkdir(parents=True)

    monkeypatch.setattr(win_build, "ROOT", fake_root)
    monkeypatch.setattr(win_build, "HERE", fake_here)
    monkeypatch.setattr(win_build, "ICON", fake_icon)
    monkeypatch.setattr(win_build, "DIST", fake_dist)

    commands: list[tuple[str, ...]] = []

    def fake_run(*args: str) -> None:
        commands.append(args)
        if any("diglota.spec" in a for a in args):
            fake_dist.mkdir(parents=True, exist_ok=True)
            (fake_dist / "Diglota.exe").write_bytes(b"MZ-fake-exe")

    monkeypatch.setattr(win_build, "run", fake_run)

    win_build.build_app()

    assert any("make_icon.py" in " ".join(c) for c in commands)
    assert any("build_lexicons.py" in " ".join(c) for c in commands)
    assert any("diglota.spec" in " ".join(c) for c in commands)
    assert (fake_dist / "corpus" / "sample.md").is_file()
    assert (fake_dist / "README.md").is_file()
    assert (fake_dist / "LICENSE").is_file()
    assert (fake_dist / ".env.example").is_file()
    assert not (fake_dist / "data").exists()


def test_build_app_fails_when_pyinstaller_produces_no_exe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_root = tmp_path / "repo"
    fake_here = fake_root / "packages" / "win"
    fake_dist = fake_here / "dist" / "Diglota"
    fake_icon = fake_here / "assets" / "diglota.ico"
    fake_icon.parent.mkdir(parents=True)
    fake_icon.write_bytes(b"ico")
    (fake_root / "lexicons").mkdir(parents=True)
    (fake_root / "lexicons" / "en-es.db").write_bytes(b"db")

    monkeypatch.setattr(win_build, "ROOT", fake_root)
    monkeypatch.setattr(win_build, "HERE", fake_here)
    monkeypatch.setattr(win_build, "ICON", fake_icon)
    monkeypatch.setattr(win_build, "DIST", fake_dist)
    monkeypatch.setattr(win_build, "run", lambda *args: None)

    with pytest.raises(SystemExit, match="without an executable"):
        win_build.build_app()


def test_make_payload_excludes_user_data_and_build_installer_orchestrates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_here = tmp_path / "win"
    fake_dist = fake_here / "dist" / "Diglota"
    fake_work = fake_here / "build"
    fake_payload = fake_work / "payload.zip"

    fake_dist.mkdir(parents=True)
    (fake_dist / "Diglota.exe").write_bytes(b"exe-bytes")
    (fake_dist / "README.md").write_text("readme", encoding="utf-8")
    (fake_dist / "data").mkdir()
    (fake_dist / "data" / "diglot.db").write_bytes(b"private-user-db")

    monkeypatch.setattr(win_build, "HERE", fake_here)
    monkeypatch.setattr(win_build, "DIST", fake_dist)
    monkeypatch.setattr(win_build, "SETUP_WORK", fake_work)
    monkeypatch.setattr(win_build, "PAYLOAD", fake_payload)

    def fake_run(*args: str) -> None:
        if any("uninstaller.spec" in a for a in args):
            out = fake_work / "uninstaller-dist" / "Uninstall.exe"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(b"uninstall-exe")
        elif any("installer.spec" in a for a in args):
            setup = fake_here / "dist" / f"Diglota-Setup-{win_build.VERSION}.exe"
            setup.parent.mkdir(parents=True, exist_ok=True)
            setup.write_bytes(b"setup-exe")

    monkeypatch.setattr(win_build, "run", fake_run)

    win_build.build_installer()

    assert fake_payload.is_file()
    with zipfile.ZipFile(fake_payload, "r") as zf:
        names = set(zf.namelist())
        assert "Diglota.exe" in names
        assert "Uninstall.exe" in names
        assert "README.md" in names
        assert not any(n.startswith("data/") for n in names)


def test_build_installer_fails_without_app_exe_and_main_flag_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(win_build, "DIST", tmp_path / "missing-dist")
    with pytest.raises(SystemExit, match="no app folder to install"):
        win_build.build_installer()

    called: list[str] = []
    monkeypatch.setattr(win_build, "build_app", lambda: called.append("app"))
    monkeypatch.setattr(win_build, "build_installer", lambda: called.append("installer"))

    assert win_build.main([]) == 0
    assert called == ["app"]

    called.clear()
    assert win_build.main(["--installer"]) == 0
    assert called == ["app", "installer"]

    called.clear()
    assert win_build.main(["--installer-only"]) == 0
    assert called == ["installer"]
