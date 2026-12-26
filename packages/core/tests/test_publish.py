"""Unit tests for tools/publish.py using mocked git/sleep and temporary directories."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import publish  # noqa: E402


def test_tracked_files_applies_exclusion_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_ls = "\n".join(
        [
            "README.md",
            "LOG.md",
            "design/mockup.png",
            "shots/capture.png",
            "assets/screenshot.png",
            "packages/core/app/server.py",
        ]
    )
    monkeypatch.setattr(
        publish,
        "git",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            ("git", *args), 0, stdout=fake_ls, stderr=""
        ),
    )

    files = publish.tracked_files()
    assert files == ["README.md", "assets/screenshot.png", "packages/core/app/server.py"]
    assert "LOG.md" not in files
    assert not any(f.startswith(("design/", "shots/")) for f in files)


def test_copy_one_retries_transient_permission_error_and_fails_after_exhaustion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src.txt"
    dst = tmp_path / "dst.txt"
    src.write_text("hello", encoding="utf-8")

    sleeps: list[float] = []
    monkeypatch.setattr(publish.time, "sleep", lambda s: sleeps.append(s))

    # 1. Succeeds on 2nd attempt
    attempts = {"count": 0}
    real_copy2 = publish.shutil.copy2

    def flaky_copy(s: Path, d: Path) -> object:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise PermissionError("sharing violation")
        return real_copy2(s, d)

    monkeypatch.setattr(publish.shutil, "copy2", flaky_copy)
    publish.copy_one(src, dst)
    assert dst.read_text(encoding="utf-8") == "hello"
    assert len(sleeps) == 1

    # 2. Exhausts all 3 attempts and raises SystemExit
    monkeypatch.setattr(
        publish.shutil,
        "copy2",
        lambda _s, _d: (_ for _ in ()).throw(PermissionError("still locked")),
    )
    with pytest.raises(SystemExit, match="another process is using it"):
        publish.copy_one(src, dst)
    assert len(sleeps) == 3


def test_copy_out_stages_files_and_prunes_stale_entries_preserving_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_root = tmp_path / "repo"
    (fake_root / "corpus").mkdir(parents=True)
    (fake_root / "README.md").write_text("# Diglota\n", encoding="utf-8")
    (fake_root / "corpus" / "sample.md").write_text("hola\n", encoding="utf-8")

    target = tmp_path / "export"
    (target / ".git").mkdir(parents=True)
    (target / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (target / "stale.txt").write_text("old", encoding="utf-8")

    monkeypatch.setattr(publish, "ROOT", fake_root)
    monkeypatch.setattr(publish, "tracked_files", lambda: ["README.md", "corpus/sample.md"])

    count = publish.copy_out(target)
    assert count == 2
    assert (target / "README.md").read_text(encoding="utf-8") == "# Diglota\n"
    assert (target / "corpus" / "sample.md").read_text(encoding="utf-8") == "hola\n"
    assert not (target / "stale.txt").exists()
    assert (target / ".git" / "config").is_file()


def test_publish_main_refuses_self_target_and_orchestrates_export_and_push(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_root = tmp_path / "repo"
    fake_root.mkdir()
    (fake_root / "README.md").write_text("hi\n", encoding="utf-8")
    monkeypatch.setattr(publish, "ROOT", fake_root)

    # 1. Refuses exporting into the source repository itself
    monkeypatch.setattr(sys, "argv", ["publish.py", "--target", str(fake_root / "subdir")])
    with pytest.raises(SystemExit, match="refusing to export"):
        publish.main()

    # 2. Fresh export with remote + push
    target = tmp_path / "out-export"
    git_calls: list[tuple[str, ...]] = []

    def fake_git(*args: str, cwd: Path = fake_root, check: bool = True) -> subprocess.CompletedProcess[str]:
        git_calls.append(args)
        if args == ("ls-files",):
            return subprocess.CompletedProcess(("git", *args), 0, stdout="README.md\nLOG.md\n", stderr="")
        if args == ("diff", "--cached", "--name-only"):
            return subprocess.CompletedProcess(("git", *args), 0, stdout="README.md\n", stderr="")
        if args == ("remote", "get-url", "origin"):
            return subprocess.CompletedProcess(
                ("git", *args), 0, stdout="https://example.invalid/diglota.git\n", stderr=""
            )
        if args[:2] == ("push", "-u"):
            return subprocess.CompletedProcess(("git", *args), 0, stdout="pushed\n", stderr="")
        return subprocess.CompletedProcess(("git", *args), 0, stdout="", stderr="")

    monkeypatch.setattr(publish, "git", fake_git)
    monkeypatch.setattr(
        sys,
        "argv",
        ["publish.py", "--target", str(target), "--remote", "https://example.invalid/diglota.git", "--push"],
    )
    assert publish.main() == 0
    assert ("init", "-b", "main") in git_calls
    assert ("add", "-A") in git_calls
    assert any(c[0] == "commit" for c in git_calls)
    assert ("remote", "add", "origin", "https://example.invalid/diglota.git") in git_calls
    assert ("push", "-u", "origin", "main") in git_calls
    assert (target / "README.md").is_file()
    assert not (target / "LOG.md").exists()

    # 3. Refuses --push when no remote is configured
    def fake_git_no_remote(*args: str, cwd: Path = fake_root, check: bool = True) -> subprocess.CompletedProcess[str]:
        if args == ("ls-files",):
            return subprocess.CompletedProcess(("git", *args), 0, stdout="README.md\n", stderr="")
        if args == ("diff", "--cached", "--name-only"):
            return subprocess.CompletedProcess(("git", *args), 0, stdout="", stderr="")
        if args == ("remote", "get-url", "origin"):
            return subprocess.CompletedProcess(("git", *args), 1, stdout="", stderr="")
        return subprocess.CompletedProcess(("git", *args), 0, stdout="", stderr="")

    (target / ".git").mkdir(exist_ok=True)
    monkeypatch.setattr(publish, "git", fake_git_no_remote)
    monkeypatch.setattr(sys, "argv", ["publish.py", "--target", str(target), "--push"])
    assert publish.main() == 1
