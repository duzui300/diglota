"""The desktop shell's own logic: placement, saved state, and the bridge surface.

None of this needs a window. The bugs worth pinning are the ones that only showed
up on a real screen -- a window saved on another monitor, a resize that grows off
the right edge, and a js_api object that exposed more than it meant to.
"""

from __future__ import annotations

import ast
import ctypes
import ctypes.wintypes
import json
import os
import re
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

WIN = Path(__file__).resolve().parents[1]          # packages/win
REPO_ROOT = WIN.parent.parent
sys.path.insert(0, str(WIN))
sys.path.insert(0, str(WIN.parent / "core"))

import setup_common  # noqa: E402
import win32_process  # noqa: E402
from app.config import Settings, write_server_info  # noqa: E402
from diglota_win import engine as engine_mod  # noqa: E402
from diglota_win import shell  # noqa: E402
from diglota_win import win32 as win32_mod  # noqa: E402

AREA = (0, 0, 1707, 1019)   # 2560x1600 at 150%, taskbar excluded


@pytest.fixture
def state(tmp_path: Path) -> shell.DesktopState:
    settings = Settings(data_dir=tmp_path, corpus_dir=tmp_path / "corpus")
    return shell.DesktopState(settings=settings, log_path=tmp_path / "desktop.log")


@pytest.fixture
def area(monkeypatch: pytest.MonkeyPatch) -> tuple[int, int, int, int]:
    monkeypatch.setattr(shell, "_work_area", lambda: AREA)
    return AREA


# -- placement ------------------------------------------------------------ #

def test_a_window_that_fits_is_left_where_the_reader_put_it(area) -> None:
    assert shell._place(100, 100, 1280, 860) == (100, 100)


def test_a_window_half_off_screen_is_centred_instead(area) -> None:
    assert shell._place(640, 334, 1280, 860) == (213, 79)


def test_a_window_saved_on_a_larger_monitor_comes_back(area) -> None:
    assert shell._place(3000, 2000, 1280, 860) == (213, 79)


def test_a_saved_size_is_fitted_to_the_work_area(area) -> None:
    assert shell._fit_to_screen(3000, 2000) == (1707, 1019)
    assert shell._fit_to_screen(1280, 860) == (1280, 860)


def test_centring_uses_the_work_area_not_the_screen(area) -> None:
    # 1019 is the work area's height; centring on the full 1067 leaves the window
    # under the taskbar.
    assert shell._centered(1280, 860) == (213, 79)


def test_without_geometry_nothing_is_invented(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shell, "_work_area", lambda: None)
    assert shell._place(12, 34, 800, 600) == (12, 34)
    assert shell._centered(800, 600) is None
    assert shell._fit_to_screen(800, 600) == (800, 600)


# -- saved state ---------------------------------------------------------- #

def test_theme_and_geometry_survive_a_round_trip(state: shell.DesktopState) -> None:
    state.theme = "night"
    state.geometry = {"width": 1200, "height": 800, "x": 40, "y": 50}
    state.save_ui()

    other = shell.DesktopState(settings=state.settings, log_path=state.log_path)
    other.load_ui()
    assert other.theme == "night"
    assert other.size == (1200, 800)
    assert other.position == (40, 50)


def test_an_unknown_theme_falls_back_to_paper(state: shell.DesktopState) -> None:
    state.ui_file.parent.mkdir(parents=True, exist_ok=True)
    state.ui_file.write_text(json.dumps({"theme": "neon"}), encoding="utf-8")
    state.load_ui()
    assert state.theme == "paper"


def test_a_tiny_saved_window_is_ignored(state: shell.DesktopState) -> None:
    state.ui_file.parent.mkdir(parents=True, exist_ok=True)
    state.ui_file.write_text(json.dumps({"window": {"width": 100, "height": 80}}),
                             encoding="utf-8")
    state.load_ui()
    assert state.size == shell.DEFAULT_SIZE


def test_a_missing_ui_file_is_not_an_error(state: shell.DesktopState) -> None:
    state.load_ui()
    assert state.theme == "paper"
    assert state.size == shell.DEFAULT_SIZE


# -- the bridge ----------------------------------------------------------- #

def test_the_bridge_exposes_only_its_own_methods(state: shell.DesktopState) -> None:
    """pywebview walks every public attribute of js_api. A public `state` here
    would hand it the window, and the walk recurses through .NET until the stack
    ends -- which is exactly what stalled the first launch."""
    bridge = shell.Bridge(state)
    assert sorted(n for n in dir(bridge) if not n.startswith("_")) == ["quit", "retry"]


# -- the splash ----------------------------------------------------------- #

def test_the_splash_gets_the_saved_theme(state: shell.DesktopState) -> None:
    state.theme = "night"
    html = shell._splash_html(state)
    assert 'data-theme="night"' in html
    assert "__THEME__" not in html


def test_the_splash_names_the_failure_state(state: shell.DesktopState) -> None:
    html = shell._splash_html(state)
    assert "The reader did not start." in html
    assert "window.diglota" in html


# -- the engine ----------------------------------------------------------- #

class _StubASGI:
    """Minimal ASGI app with lifespan support for isolated Engine tests."""

    def __init__(self) -> None:
        self.state = SimpleNamespace(app=SimpleNamespace())

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            while True:
                msg = await receive()
                if msg["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif msg["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return


def test_the_port_is_the_one_the_operating_system_chose(tmp_path: Path) -> None:
    class Socket:
        def getsockname(self):
            return ("127.0.0.1", 51234)

    settings = Settings(data_dir=tmp_path, corpus_dir=tmp_path / "corpus")
    engine = shell.Engine(settings, port=0, asgi_app=_StubASGI())
    engine.server = cast(Any, SimpleNamespace(servers=[SimpleNamespace(sockets=[Socket()])]))
    assert engine.port == 51234
    assert engine.url == "http://127.0.0.1:51234/"


def test_boot_handles_missing_window_safely(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeEngine:
        def __init__(self, settings: Settings, asgi_app: Any = None) -> None:
            self.url = "http://127.0.0.1:51234/"
            self.error: str | None = None

        def start(self) -> bool:
            return True

    settings = Settings(data_dir=tmp_path, corpus_dir=tmp_path / "corpus")
    state = shell.DesktopState(settings=settings, log_path=tmp_path / "shell.log")
    state.window = None
    state.splash_loaded.set()

    monkeypatch.setattr(shell, "Engine", _FakeEngine)
    monkeypatch.setattr(shell.time, "sleep", lambda _s: None)

    shell._boot(state)
    assert state.navigated is False


def test_stopping_twice_is_harmless(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, corpus_dir=tmp_path / "corpus")
    engine = shell.Engine(settings, port=0, asgi_app=_StubASGI())
    engine.stop()
    engine.stop()
    assert engine.server.should_exit is True


def test_pick_desktop_port_skips_occupied_and_falls_back_to_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s1 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s1.bind(("127.0.0.1", 0))
        s2.bind(("127.0.0.1", 0))
        p1 = s1.getsockname()[1]
        p2 = s2.getsockname()[1]
        s2.close()

        monkeypatch.setattr(shell, "PREFERRED_DESKTOP_PORTS", (p1, p2))
        assert shell._pick_desktop_port("127.0.0.1") == p2

        monkeypatch.setattr(shell, "PREFERRED_DESKTOP_PORTS", (p1,))
        assert shell._pick_desktop_port("127.0.0.1") == 0
    finally:
        s1.close()
        s2.close()


def test_engine_sets_desktop_mode_and_cleans_owned_server_info(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, corpus_dir=tmp_path / "corpus")
    injected = _StubASGI()
    untouched = _StubASGI()

    engine = shell.Engine(settings, port=0, asgi_app=injected)
    assert injected.state.runtime_mode == "desktop"
    assert injected.state.app.runtime_mode == "desktop"
    assert not hasattr(untouched.state, "runtime_mode")

    write_server_info(settings.server_file, mode="desktop", host="127.0.0.1", port=18787)
    data = json.loads(settings.server_file.read_text(encoding="utf-8"))
    assert data["mode"] == "desktop"
    assert data["pid"] == os.getpid()

    engine.stop()
    assert not settings.server_file.exists()


def test_engine_accepts_app_factory_and_rejects_both(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, corpus_dir=tmp_path / "corpus")
    created: list[_StubASGI] = []

    def make_app() -> _StubASGI:
        app = _StubASGI()
        created.append(app)
        return app

    engine = shell.Engine(settings, port=0, app_factory=make_app)
    assert len(created) == 1
    assert engine.asgi_app is created[0]
    assert created[0].state.runtime_mode == "desktop"
    assert created[0].state.app.runtime_mode == "desktop"

    with pytest.raises(ValueError, match="either asgi_app or app_factory"):
        shell.Engine(settings, port=0, asgi_app=_StubASGI(), app_factory=make_app)


def test_engine_falls_back_to_ephemeral_port_on_preferred_port_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    occupied = blocker.getsockname()[1]

    # Simulate _pick_desktop_port returning a port that another process claims before bind.
    monkeypatch.setattr(shell, "_pick_desktop_port", lambda host="127.0.0.1": occupied)
    settings = Settings(data_dir=tmp_path, corpus_dir=tmp_path / "corpus")
    engine = shell.Engine(settings, asgi_app=_StubASGI())
    try:
        assert engine.start(timeout=10.0) is True
        assert engine.port != occupied
        assert engine.port > 0
        written = json.loads(settings.server_file.read_text(encoding="utf-8"))
        assert written["port"] == engine.port
        assert written["url"] == f"http://127.0.0.1:{engine.port}"
    finally:
        engine.stop()
        blocker.close()


def test_engine_does_not_override_explicit_occupied_port(tmp_path: Path) -> None:
    blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    blocker.bind(("127.0.0.1", 0))
    blocker.listen(1)
    occupied = blocker.getsockname()[1]
    settings = Settings(data_dir=tmp_path, corpus_dir=tmp_path / "corpus")
    engine = shell.Engine(settings, port=occupied, asgi_app=_StubASGI())
    try:
        assert engine.start(timeout=5.0) is False
        assert not settings.server_file.exists()
    finally:
        engine.stop()
        blocker.close()


# -- lazy import & single-instance boot ----------------------------------- #

def test_importing_shell_in_fresh_subprocess_is_lazy() -> None:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(WIN)
    script = (
        "import json, sys\n"
        "before = list(sys.path)\n"
        "import diglota_win.shell as shell\n"
        "after = list(sys.path)\n"
        "print(json.dumps({\n"
        "    'path_unchanged': before == after,\n"
        "    'app_imported': any(m == 'app' or m.startswith('app.') for m in sys.modules),\n"
        "    'has_global_asgi_app': hasattr(shell, 'asgi_app'),\n"
        "}))\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    result = json.loads(proc.stdout.strip())
    assert result["path_unchanged"] is True
    assert result["app_imported"] is False
    assert result["has_global_asgi_app"] is False


def test_main_exits_early_when_second_instance_detected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shell, "webview", SimpleNamespace())
    monkeypatch.setattr(shell, "_single_instance", lambda: False)

    def fail_ensure_core_path() -> Path:
        raise AssertionError("_ensure_core_path should not run on duplicate launch")

    monkeypatch.setattr(shell, "_ensure_core_path", fail_ensure_core_path)
    assert shell.main() == 0


# -- shared stdlib-only 64-bit Win32 process helper ----------------------- #

def test_win32_process_imports_only_stdlib() -> None:
    path = WIN / "win32_process.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".", 1)[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".", 1)[0])
    non_stdlib = imported - sys.stdlib_module_names
    assert non_stdlib == set(), f"Non-stdlib imports in win32_process.py: {sorted(non_stdlib)}"


def test_win32_process_sets_explicit_64bit_ctypes_and_closes_handle() -> None:
    closed_handles: list[int] = []
    fake_handle = 0x0000_0001_0000_1234  # exceeds 32-bit signed c_int

    class FakeFunc:
        def __init__(self, impl) -> None:
            self.argtypes = None
            self.restype = None
            self._impl = impl

        def __call__(self, *args):
            return self._impl(*args)

    def get_tid(hwnd_ptr, pid_ref) -> int:
        assert isinstance(hwnd_ptr, ctypes.c_void_p)
        pid_ref._obj.value = 4242
        return 1

    def open_process(access, inherit, pid) -> int:
        assert access == win32_process.PROCESS_QUERY_LIMITED_INFORMATION
        assert inherit is False
        assert pid == 4242
        return fake_handle

    def query_image(handle, flags, buf, size_ref) -> int:
        assert handle == fake_handle
        assert flags == 0
        buf.value = r"C:\Apps\Diglota\Diglota.exe"
        size_ref._obj.value = len(buf.value)
        return 1

    def close_handle(handle) -> int:
        closed_handles.append(handle)
        return 1

    user32 = SimpleNamespace(GetWindowThreadProcessId=FakeFunc(get_tid))
    kernel32 = SimpleNamespace(
        OpenProcess=FakeFunc(open_process),
        QueryFullProcessImageNameW=FakeFunc(query_image),
        CloseHandle=FakeFunc(close_handle),
    )

    image = win32_process.window_process_image(0x99, user32=user32, kernel32=kernel32)
    assert image == r"C:\Apps\Diglota\Diglota.exe"
    assert closed_handles == [fake_handle]

    assert kernel32.OpenProcess.argtypes == [
        ctypes.wintypes.DWORD,
        ctypes.wintypes.BOOL,
        ctypes.wintypes.DWORD,
    ]
    assert kernel32.OpenProcess.restype is ctypes.c_void_p
    assert kernel32.QueryFullProcessImageNameW.argtypes == [
        ctypes.c_void_p,
        ctypes.wintypes.DWORD,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.wintypes.DWORD),
    ]
    assert kernel32.QueryFullProcessImageNameW.restype is ctypes.wintypes.BOOL
    assert kernel32.CloseHandle.argtypes == [ctypes.c_void_p]
    assert kernel32.CloseHandle.restype is ctypes.wintypes.BOOL

    assert win32_process.window_process_name(0x99, user32=user32, kernel32=kernel32) == "diglota.exe"

    # Verify CloseHandle is still called when QueryFullProcessImageNameW fails.
    closed_handles.clear()
    kernel32.QueryFullProcessImageNameW = FakeFunc(lambda *_args: 0)
    assert win32_process.window_process_image(0x99, user32=user32, kernel32=kernel32) == ""
    assert closed_handles == [fake_handle]


def test_setup_common_and_win32_delegate_to_win32_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(setup_common, "window_process_image", lambda hwnd: r"C:\Apps\Diglota\Diglota.exe")
    assert setup_common._process_image(123) == r"C:\Apps\Diglota\Diglota.exe"

    monkeypatch.setattr(win32_mod, "window_process_name", lambda hwnd: "diglota.exe")
    assert win32_mod._window_process_name(123) == "diglota.exe"
    assert shell._window_process_name(123) == "diglota.exe"


# -- desktop port / extension parity -------------------------------------- #

def test_preferred_desktop_ports_match_extension_candidate_urls() -> None:
    server_js = (REPO_ROOT / "packages" / "extension" / "lib" / "server.js").read_text(encoding="utf-8")
    match = re.search(
        r"export\s+const\s+DEFAULT_CANDIDATE_URLS\s*=\s*\[(.*?)\];",
        server_js,
        flags=re.DOTALL,
    )
    assert match is not None, "DEFAULT_CANDIDATE_URLS not found in packages/extension/lib/server.js"
    urls = re.findall(r"['\"]http://127\.0\.0\.1:(\d+)['\"]", match.group(1))
    ports = [int(port) for port in urls]
    assert 8787 in ports, "Expected default web port 8787 in DEFAULT_CANDIDATE_URLS"
    desktop_ports = tuple(port for port in ports if port != 8787)
    assert desktop_ports == engine_mod.PREFERRED_DESKTOP_PORTS
    assert desktop_ports == shell.PREFERRED_DESKTOP_PORTS
