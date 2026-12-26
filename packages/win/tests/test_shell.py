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

def test_a_window_that_fits_is_left_where_the_reader_put_it(area: tuple[int, int, int, int]) -> None:
    assert shell._place(100, 100, 1280, 860) == (100, 100)


def test_a_window_half_off_screen_is_centred_instead(area: tuple[int, int, int, int]) -> None:
    assert shell._place(640, 334, 1280, 860) == (213, 79)


def test_a_window_saved_on_a_larger_monitor_comes_back(area: tuple[int, int, int, int]) -> None:
    assert shell._place(3000, 2000, 1280, 860) == (213, 79)


def test_a_saved_size_is_fitted_to_the_work_area(area: tuple[int, int, int, int]) -> None:
    assert shell._fit_to_screen(3000, 2000) == (1707, 1019)
    assert shell._fit_to_screen(1280, 860) == (1280, 860)


def test_centring_uses_the_work_area_not_the_screen(area: tuple[int, int, int, int]) -> None:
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

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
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
        def getsockname(self) -> tuple[str, int]:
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
        def __init__(self, impl: Any) -> None:
            self.argtypes = None
            self.restype = None
            self._impl = impl

        def __call__(self, *args: Any) -> Any:
            return self._impl(*args)

    def get_tid(hwnd_ptr: Any, pid_ref: Any) -> int:
        assert isinstance(hwnd_ptr, ctypes.c_void_p)
        pid_ref._obj.value = 4242
        return 1

    def open_process(access: int, inherit: bool, pid: int) -> int:
        assert access == win32_process.PROCESS_QUERY_LIMITED_INFORMATION
        assert inherit is False
        assert pid == 4242
        return fake_handle

    def query_image(handle: int, flags: int, buf: Any, size_ref: Any) -> int:
        assert handle == fake_handle
        assert flags == 0
        buf.value = r"C:\Apps\Diglota\Diglota.exe"
        size_ref._obj.value = len(buf.value)
        return 1

    def close_handle(handle: int) -> int:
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


# -- desktop shell orchestration (mocked webview / engine / Win32) -------- #

class _FakeEvent:
    def __init__(self) -> None:
        self.handlers: list[Any] = []

    def __iadd__(self, fn: Any) -> _FakeEvent:
        self.handlers.append(fn)
        return self

    def fire(self, *args: Any) -> None:
        for fn in list(self.handlers):
            fn(*args)


class _FakeWindow:
    def __init__(self, *, width: int = 1280, height: int = 860, x: int = 40, y: int = 50) -> None:
        self.width = width
        self.height = height
        self.x = x
        self.y = y
        self.events = SimpleNamespace(
            loaded=_FakeEvent(),
            closing=_FakeEvent(),
            closed=_FakeEvent(),
        )
        self.js_calls: list[str] = []
        self.resized: list[tuple[int, int]] = []
        self.moved: list[tuple[int, int]] = []
        self.loaded_urls: list[str] = []
        self.destroyed = False
        self.eval_result: Any = ""
        self.eval_error: Exception | None = None
        self.load_url_error: Exception | None = None

    def evaluate_js(self, code: str) -> Any:
        self.js_calls.append(code)
        if self.eval_error is not None:
            raise self.eval_error
        return self.eval_result

    def resize(self, width: int, height: int) -> None:
        self.resized.append((width, height))

    def move(self, x: int, y: int) -> None:
        self.moved.append((x, y))

    def load_url(self, url: str) -> None:
        self.loaded_urls.append(url)
        if self.load_url_error is not None:
            raise self.load_url_error

    def destroy(self) -> None:
        self.destroyed = True


def test_workspace_root_and_ensure_core_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Diglota.exe"))
    assert shell._workspace_root() == tmp_path

    monkeypatch.delattr(sys, "frozen", raising=False)
    fake_root = tmp_path / "repo"
    monkeypatch.setattr(shell, "_workspace_root", lambda: fake_root)
    core_dir = fake_root / "packages" / "core"
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p != str(core_dir)])
    returned = shell._ensure_core_path()
    assert returned == core_dir
    assert sys.path[0] == str(core_dir)


def test_bridge_quit_and_retry_stop_engine_and_join_boot_thread(
    state: shell.DesktopState, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    quit_called = False
    monkeypatch.setattr(state, "request_quit", lambda: setattr(state, "closed", True))
    bridge = shell.Bridge(state)
    assert bridge.quit() is True
    assert state.closed is True
    quit_called = state.closed
    assert quit_called is True

    stopped = False

    class _StubEngine:
        def stop(self) -> None:
            nonlocal stopped
            stopped = True

    state.engine = cast(Any, _StubEngine())

    boot_done = threading.Event()
    booted_states: list[shell.DesktopState] = []

    def fake_boot(s: shell.DesktopState) -> None:
        booted_states.append(s)
        boot_done.set()

    spawned: list[threading.Thread] = []
    real_thread = threading.Thread

    def capture_thread(*args: Any, **kwargs: Any) -> threading.Thread:
        thread = real_thread(*args, **kwargs)
        spawned.append(thread)
        return thread

    monkeypatch.setattr(shell, "_boot", fake_boot)
    monkeypatch.setattr(shell.threading, "Thread", capture_thread)

    assert bridge.retry() is True
    assert stopped is True
    assert boot_done.wait(timeout=2.0) is True
    for thread in spawned:
        thread.join(timeout=2.0)
        assert not thread.is_alive()
    assert booted_states == [state]


def test_js_evaluates_and_swallows_errors() -> None:
    win = _FakeWindow()
    shell._js(win, "window.diglota.ready()")
    assert win.js_calls == ["window.diglota.ready()"]

    win.eval_error = RuntimeError("webview gone")
    shell._js(win, "window.diglota.fail()")  # must not raise


def test_boot_failure_reports_error_and_default_reason(
    state: shell.DesktopState, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.api as api_mod

    win = _FakeWindow()
    state.window = win
    monkeypatch.setattr(state.splash_loaded, "wait", lambda _timeout=None: False)
    monkeypatch.setattr(api_mod, "create_app", lambda: _StubASGI())
    monkeypatch.setattr(api_mod, "set_shutdown_hook", lambda _app, _cb: None)

    class _FailEngine:
        error: str | None = "port 18787 occupied"

        def __init__(self, settings: Settings, asgi_app: Any = None) -> None:
            self.url = "http://127.0.0.1:18787/"

        def start(self) -> bool:
            return False

    monkeypatch.setattr(shell, "Engine", _FailEngine)
    shell._boot(state)
    assert state.navigated is False
    assert len(win.js_calls) == 1
    assert "port 18787 occupied" in win.js_calls[0]
    assert str(state.log_path.name) in win.js_calls[0]

    # When engine.error is None, fall back to the default message
    _FailEngine.error = None
    win.js_calls.clear()
    shell._boot(state)
    assert "No reason was reported." in win.js_calls[0]


def test_boot_success_places_window_and_handles_handover_error(
    state: shell.DesktopState,
    area: tuple[int, int, int, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.api as api_mod

    hooks: list[Any] = []
    monkeypatch.setattr(api_mod, "create_app", lambda: _StubASGI())
    monkeypatch.setattr(api_mod, "set_shutdown_hook", lambda _app, cb: hooks.append(cb))
    monkeypatch.setattr(shell.time, "sleep", lambda _s: None)

    class _OkEngine:
        def __init__(self, settings: Settings, asgi_app: Any = None) -> None:
            self.url = "http://127.0.0.1:18787/"
            self.error: str | None = None

        def start(self) -> bool:
            return True

    monkeypatch.setattr(shell, "Engine", _OkEngine)

    # Saved position is respected
    win = _FakeWindow()
    state.window = win
    state.size = (1280, 860)
    state.position = (100, 100)
    state.splash_loaded.set()

    shell._boot(state)
    assert hooks == [state.request_quit]
    assert state.navigated is True
    assert win.js_calls == ["window.diglota && window.diglota.ready()"]
    assert win.resized == [(1280, 860)]
    assert win.moved == [(100, 100)]
    assert win.loaded_urls == ["http://127.0.0.1:18787/"]

    # Without saved position, window is centred on the work area
    win2 = _FakeWindow()
    state.window = win2
    state.position = None
    state.navigated = False
    shell._boot(state)
    assert win2.moved == [(213, 79)]
    assert win2.loaded_urls == ["http://127.0.0.1:18787/"]

    # Handover exception is caught and logged
    win3 = _FakeWindow()
    win3.load_url_error = RuntimeError("load failed")
    state.window = win3
    state.navigated = False
    shell._boot(state)
    assert state.navigated is True


def test_remember_theme_updates_valid_theme_and_ignores_invalid_or_errors(
    state: shell.DesktopState, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    monkeypatch.setattr(shell.time, "sleep", lambda _s: None)
    spawned: list[threading.Thread] = []
    real_thread = threading.Thread

    def capture_thread(*args: Any, **kwargs: Any) -> threading.Thread:
        thread = real_thread(*args, **kwargs)
        spawned.append(thread)
        return thread

    monkeypatch.setattr(shell.threading, "Thread", capture_thread)

    # Valid theme updates state.theme
    win = _FakeWindow()
    win.eval_result = "night"
    shell._remember_theme(win, state)
    spawned[-1].join(timeout=2.0)
    assert state.theme == "night"

    # Unknown theme leaves state.theme untouched
    win.eval_result = "neon"
    shell._remember_theme(win, state)
    spawned[-1].join(timeout=2.0)
    assert state.theme == "night"

    # evaluate_js failure is swallowed
    win.eval_error = RuntimeError("closed")
    shell._remember_theme(win, state)
    spawned[-1].join(timeout=2.0)
    assert state.theme == "night"


def test_setup_logging_configures_rotating_desktop_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.logging_setup as logging_setup

    recorded: dict[str, Any] = {}

    def fake_configure(**kwargs: Any) -> None:
        recorded.update(kwargs)

    monkeypatch.setattr(logging_setup, "configure_logging", fake_configure)
    settings = Settings(data_dir=tmp_path / "data", corpus_dir=tmp_path / "corpus")
    log_path = shell._setup_logging(settings)

    assert settings.data_dir.is_dir()
    assert log_path == settings.data_dir / "desktop.log"
    assert recorded["log_file"] == log_path
    assert recorded["console"] is False
    assert recorded["redirect_stdio"] == "missing"


def test_main_missing_webview_and_full_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.config as config_mod

    messages: list[str] = []
    monkeypatch.setattr(shell, "_message_box", lambda msg: messages.append(msg))

    # Missing pywebview returns exit code 2
    monkeypatch.setattr(shell, "webview", None)
    assert shell.main() == 2
    assert messages and "pywebview" in messages[0]

    # Full happy-path lifecycle with fake webview
    settings = Settings(data_dir=tmp_path / "data", corpus_dir=tmp_path / "corpus")
    win = _FakeWindow(width=1100, height=760, x=25, y=35)
    created_kwargs: dict[str, Any] = {}
    remembered: list[tuple[Any, shell.DesktopState]] = []
    removed_server_files: list[Path] = []
    engine_stopped = False

    class _StubEngine:
        def stop(self) -> None:
            nonlocal engine_stopped
            engine_stopped = True

    def fake_create_window(title: str, **kwargs: Any) -> _FakeWindow:
        created_kwargs["title"] = title
        created_kwargs.update(kwargs)
        return win

    def fake_start(func: Any, args: tuple[shell.DesktopState], **kwargs: Any) -> None:
        assert func is shell._boot
        (st,) = args
        assert kwargs["private_mode"] is False
        assert kwargs["storage_path"] == str(settings.data_dir / "webview")

        # Simulate splash loaded -> navigated -> reader loaded -> closing -> closed
        win.events.loaded.fire()
        assert st.splash_loaded.is_set() is True

        st.engine = cast(Any, _StubEngine())
        st.navigated = True
        win.events.loaded.fire()
        win.events.closing.fire()
        win.events.closed.fire()

    fake_webview = SimpleNamespace(create_window=fake_create_window, start=fake_start)
    monkeypatch.setattr(shell, "webview", fake_webview)
    monkeypatch.setattr(shell, "_single_instance", lambda: True)
    monkeypatch.setattr(shell, "_setup_logging", lambda s: s.data_dir / "desktop.log")
    monkeypatch.setattr(shell, "_remember_theme", lambda w, s: remembered.append((w, s)))
    monkeypatch.setattr(config_mod.Settings, "load", classmethod(lambda cls: settings))
    monkeypatch.setattr(config_mod, "remove_server_info", lambda p: removed_server_files.append(p))

    assert shell.main() == 0
    assert created_kwargs["title"] == shell.APP_NAME
    assert isinstance(created_kwargs["js_api"], shell.Bridge)
    assert len(remembered) == 1
    assert engine_stopped is True
    assert removed_server_files == [settings.server_file]

    saved = json.loads((settings.data_dir / "ui.json").read_text(encoding="utf-8"))
    assert saved["window"] == {"width": 1100, "height": 760, "x": 25, "y": 35}


def test_run_returns_main_code_and_reports_unhandled_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shell, "main", lambda: 0)
    assert shell.run() == 0

    messages: list[str] = []
    monkeypatch.setattr(shell, "_message_box", lambda msg: messages.append(msg))

    def boom() -> int:
        raise RuntimeError("broken startup")

    monkeypatch.setattr(shell, "main", boom)
    assert shell.run() == 1
    assert len(messages) == 1
    assert "RuntimeError: broken startup" in messages[0]
    assert "desktop.log" in messages[0]


def test_desktop_state_capture_geometry_request_quit_and_destroy(
    state: shell.DesktopState, monkeypatch: pytest.MonkeyPatch
) -> None:
    from diglota_win import state as state_mod

    # None window is a no-op
    state.window = None
    state.capture_geometry()
    assert state.geometry is None

    # Broken window attributes are swallowed
    class _BrokenWindow:
        @property
        def width(self) -> int:
            raise RuntimeError("gone")

    state.window = _BrokenWindow()
    state.capture_geometry()
    assert state.geometry is None

    # request_quit stops engine, captures geometry, and triggers _destroy via Timer
    stopped = False

    class _StubEngine:
        def stop(self) -> None:
            nonlocal stopped
            stopped = True

    class _ImmediateTimer:
        def __init__(self, _delay: float, fn: Any, args: tuple[Any, ...] = ()) -> None:
            self._fn = fn
            self._args = args

        def start(self) -> None:
            self._fn(*self._args)

    win = _FakeWindow(width=900, height=700, x=10, y=20)
    state.engine = cast(Any, _StubEngine())
    state.window = win
    monkeypatch.setattr(state_mod.threading, "Timer", _ImmediateTimer)

    state.request_quit()
    assert stopped is True
    assert state.geometry == {"width": 900, "height": 700, "x": 10, "y": 20}
    assert win.destroyed is True

    # _destroy swallows exceptions
    class _FailDestroy:
        def destroy(self) -> None:
            raise RuntimeError("already closed")

    shell._destroy(_FailDestroy())


def test_boot_catches_create_app_and_engine_exceptions_and_notifies_splash(
    state: shell.DesktopState,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    import logging

    import app.api as api_mod

    win = _FakeWindow()
    state.window = win
    state.splash_loaded.set()

    def boom_create_app() -> Any:
        raise RuntimeError("corrupt config")

    monkeypatch.setattr(api_mod, "create_app", boom_create_app)

    with caplog.at_level(logging.ERROR, logger="diglot.desktop"):
        shell._boot(state)

    assert len(win.js_calls) == 1
    assert "window.diglota.fail(" in win.js_calls[0]
    assert "RuntimeError: corrupt config" in win.js_calls[0]
    assert state.log_path.name in win.js_calls[0]
    assert any("desktop boot failed" in rec.message for rec in caplog.records)
    assert any(rec.exc_info and isinstance(rec.exc_info[1], RuntimeError) for rec in caplog.records)

    # Engine.__init__ raising is also caught and forwarded to splash
    win.js_calls.clear()
    caplog.clear()
    monkeypatch.setattr(api_mod, "create_app", lambda: _StubASGI())
    monkeypatch.setattr(api_mod, "set_shutdown_hook", lambda _app, _cb: None)

    class _CrashEngine:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("engine init boom")

    monkeypatch.setattr(shell, "Engine", _CrashEngine)
    with caplog.at_level(logging.ERROR, logger="diglot.desktop"):
        shell._boot(state)

    assert len(win.js_calls) == 1
    assert "window.diglota.fail(" in win.js_calls[0]
    assert "RuntimeError: engine init boom" in win.js_calls[0]

    # _js with None window is a safe no-op
    shell._js(None, "window.diglota.fail('x', 'y')")


def test_run_writes_fallback_desktop_log_when_settings_load_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.config as config_mod

    monkeypatch.setattr(shell, "WORKSPACE", tmp_path)
    monkeypatch.setattr(shell, "webview", SimpleNamespace())
    monkeypatch.setattr(shell, "_single_instance", lambda: True)

    def fail_load(_cls: Any) -> Any:
        raise OSError("cannot read settings")

    monkeypatch.setattr(config_mod.Settings, "load", classmethod(fail_load))

    messages: list[str] = []
    monkeypatch.setattr(shell, "_message_box", lambda msg: messages.append(msg))

    assert shell.run() == 1
    assert len(messages) == 1
    expected_log = tmp_path / "data" / "desktop.log"
    assert str(expected_log) in messages[0]
    assert expected_log.is_file()
    log_text = expected_log.read_text(encoding="utf-8")
    assert "OSError: cannot read settings" in log_text
    assert "Traceback (most recent call last):" in log_text

    # When workspace data dir is unwritable, falls back to temp dir
    blocker = tmp_path / "blocked"
    blocker.write_text("file, not dir", encoding="utf-8")
    temp_dir = tmp_path / "fallback_tmp"
    temp_dir.mkdir()
    monkeypatch.setattr(shell, "WORKSPACE", blocker)
    monkeypatch.setattr(shell.tempfile, "gettempdir", lambda: str(temp_dir))
    messages.clear()

    assert shell.run() == 1
    fallback_log = temp_dir / "diglota-desktop.log"
    assert str(fallback_log) in messages[0]
    assert fallback_log.is_file()
    assert "OSError: cannot read settings" in fallback_log.read_text(encoding="utf-8")

    # When all disk writes fail, _write_fallback_log returns None and notice is omitted
    monkeypatch.setattr(shell.tempfile, "gettempdir", lambda: str(blocker))
    messages.clear()
    assert shell.run() == 1
    assert "The details are in:" not in messages[0]
    assert "OSError: cannot read settings" in messages[0]


