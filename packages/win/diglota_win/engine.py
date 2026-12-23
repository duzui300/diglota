"""Background Uvicorn engine lifecycle and preferred loopback port selection."""

from __future__ import annotations

import logging
import socket
import sys
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import uvicorn

    from app.config import Settings

PREFERRED_DESKTOP_PORTS = tuple(range(18787, 18792))
_DEFAULT_PREFERRED_PORTS = PREFERRED_DESKTOP_PORTS

log = logging.getLogger("diglot.desktop")


def _resolve_preferred_ports() -> tuple[int, ...]:
    if PREFERRED_DESKTOP_PORTS is not _DEFAULT_PREFERRED_PORTS:
        return tuple(PREFERRED_DESKTOP_PORTS)
    shell_mod = sys.modules.get("diglota_win.shell")
    if shell_mod is not None:
        shell_ports = getattr(shell_mod, "PREFERRED_DESKTOP_PORTS", _DEFAULT_PREFERRED_PORTS)
        if shell_ports is not _DEFAULT_PREFERRED_PORTS:
            return tuple(shell_ports)
    return PREFERRED_DESKTOP_PORTS


def _pick_desktop_port(host: str = "127.0.0.1") -> int:
    for candidate in _resolve_preferred_ports():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((host, candidate))
            except OSError:
                continue
            return candidate
    return 0


_DEFAULT_PICK_DESKTOP_PORT = _pick_desktop_port


def _resolve_pick_desktop_port() -> Callable[[str], int]:
    if _pick_desktop_port is not _DEFAULT_PICK_DESKTOP_PORT:
        return _pick_desktop_port
    shell_mod = sys.modules.get("diglota_win.shell")
    if shell_mod is not None:
        shell_fn = getattr(shell_mod, "_pick_desktop_port", _DEFAULT_PICK_DESKTOP_PORT)
        if shell_fn is not _DEFAULT_PICK_DESKTOP_PORT:
            return shell_fn
    return _pick_desktop_port


def _default_app_factory() -> Any:
    from app.api import create_app

    return create_app()


class Engine:
    """The FastAPI app on a background thread, on a loopback desktop port."""

    def __init__(
        self,
        settings: Settings,
        port: int | None = None,
        *,
        asgi_app: Any | None = None,
        app_factory: Callable[[], Any] | None = None,
    ) -> None:
        if asgi_app is not None and app_factory is not None:
            raise ValueError("Pass either asgi_app or app_factory, not both.")
        self.settings = settings
        self._port_explicit = port is not None
        self._chosen_port = _resolve_pick_desktop_port()("127.0.0.1") if port is None else port
        if asgi_app is not None:
            resolved_app = asgi_app
        elif app_factory is not None:
            resolved_app = app_factory()
        else:
            resolved_app = _default_app_factory()
        self.asgi_app = resolved_app
        state = getattr(self.asgi_app, "state", None)
        if state is not None:
            state.runtime_mode = "desktop"
            bound = getattr(state, "app", None)
            if bound is not None:
                bound.runtime_mode = "desktop"
        self.server = self._make_server(self._chosen_port)
        self.thread = threading.Thread(target=self._run, name="diglota-engine", daemon=True)
        self.error: str | None = None
        self._stopped = False

    def _make_server(self, port: int) -> uvicorn.Server:
        import uvicorn

        return uvicorn.Server(uvicorn.Config(
            self.asgi_app, host="127.0.0.1", port=port, log_config=None, access_log=False))

    def _run(self) -> None:
        try:
            self.server.run()
        except BaseException as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            log.exception("engine thread failed")

    def _start_once(self, deadline: float, timeout: float) -> bool:
        self.thread.start()
        while time.monotonic() < deadline:
            if self.server.started:
                return True
            if self.error:
                return False
            if not self.thread.is_alive():
                self.error = self.error or "The engine stopped before it was ready."
                return False
            time.sleep(0.05)
        self.error = f"The engine did not answer within {int(timeout)} seconds."
        return False

    def start(self, timeout: float = 30.0) -> bool:
        from app.config import write_server_info

        deadline = time.monotonic() + timeout
        if not self._start_once(deadline, timeout):
            # Fall back to an OS-assigned ephemeral port if the preferred port
            # was claimed between _pick_desktop_port probing and uvicorn bind.
            if not self._port_explicit and self._chosen_port != 0 and time.monotonic() < deadline:
                log.warning(
                    "preferred desktop port %d failed to start (%s); retrying on port 0",
                    self._chosen_port,
                    self.error,
                )
                self.server.should_exit = True
                self.error = None
                self._chosen_port = 0
                self.server = self._make_server(0)
                self.thread = threading.Thread(target=self._run, name="diglota-engine", daemon=True)
                if not self._start_once(deadline, timeout):
                    return False
            else:
                return False
        try:
            write_server_info(
                self.settings.server_file,
                mode="desktop",
                host="127.0.0.1",
                port=self.port,
            )
        except OSError:
            log.warning("could not write server.json", exc_info=True)
        return True

    @property
    def port(self) -> int:
        for server in self.server.servers:
            for sock in server.sockets:
                return int(sock.getsockname()[1])
        raise RuntimeError("the engine is not listening")

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def stop(self) -> None:
        """Idempotent: the quit button, the title-bar X and a failed boot can all
        reach this, in any order."""
        if self._stopped:
            return
        self._stopped = True
        self.server.should_exit = True
        settings = getattr(self, "settings", None)
        if settings is not None:
            from app.config import remove_server_info

            remove_server_info(settings.server_file)
