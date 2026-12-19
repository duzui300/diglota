"""Run the diglot reader.

    python run.py            # http://127.0.0.1:8787
    python run.py --port 9000 --reload
    pythonw run.py --log data/app.log     # no console; the log file takes its place

``--log`` exists for the double-click launcher, which starts the app with
``pythonw.exe``. That interpreter has no console at all, so ``sys.stdout`` is
``None`` and the first ``print`` would raise instead of being ignored -- and
uvicorn's own log would go nowhere. Pointing both at a file is what makes a
windowless start diagnosable when something goes wrong.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# The engine lives one package over, in packages/core, under its own name `app`.
# A path bootstrap rather than an installed dependency: this repository is the
# distribution, and a checkout should run without a build step.
_WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_WORKSPACE / "packages" / "core"))

import uvicorn  # noqa: E402

from app.config import Settings, remove_server_info, write_server_info  # noqa: E402
from app.server import set_shutdown_hook  # noqa: E402


class _DiglotaServer(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, *, server_file: Path) -> None:
        super().__init__(config)
        self._server_file = server_file
        self.published_server_info = False

    def _bound_port(self) -> int:
        for srv in getattr(self, "servers", ()):
            for sock in getattr(srv, "sockets", None) or ():
                try:
                    return int(sock.getsockname()[1])
                except (OSError, IndexError, TypeError, ValueError):
                    continue
        return int(self.config.port)

    async def startup(self, sockets: list | None = None) -> None:
        await super().startup(sockets=sockets)
        if not self.started:
            return
        write_server_info(
            self._server_file,
            mode="web",
            host=self.config.host,
            port=self._bound_port(),
        )
        self.published_server_info = True


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the diglot reader.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--reload", action="store_true", help="restart on file changes")
    parser.add_argument("--log", default="", metavar="FILE",
                        help="append the banner and the server log to FILE "
                             "(needed when there is no console to print to)")
    args = parser.parse_args()

    if args.log:
        log_path = Path(args.log)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        # Line buffered, and appended: a restart should not erase why the last one
        # failed. Set before uvicorn is configured so its StreamHandler -- which
        # resolves sys.stderr when it is built -- picks this up too.
        stream = open(log_path, "a", encoding="utf-8", buffering=1)
        sys.stdout = stream
        sys.stderr = stream

    settings = Settings.load()
    print(f"env file : {settings.env_path or '(none found)'}")
    print(f"corpus   : {settings.corpus_dir}  ({'found' if settings.corpus_dir.is_dir() else 'MISSING'})")
    print(f"library  : {settings.library_dir}")
    print(f"database : {settings.db_path}")
    print(f"pair     : {settings.active_pair}")
    print(f"ai model : {'ready (' + settings.llm_model + ')' if settings.llm_ready else 'not configured (offline reading and review still work)'}")
    lookup_ep = settings.resolve_llm("lookup")
    if not lookup_ep.inherited and lookup_ep.ready:
        print(f"lookup   : local/override ({lookup_ep.model})")
    print(f"\n  -> http://{args.host}:{args.port}\n")

    # Built by hand rather than with ``uvicorn.run`` so the server object exists to
    # be stopped: the reader can quit from the app, which matters because the
    # launcher starts it with no console and no window to close.
    config = uvicorn.Config("app.server:app", host=args.host, port=args.port,
                            reload=args.reload, log_level="info")
    server = _DiglotaServer(config, server_file=settings.server_file)
    set_shutdown_hook(lambda: setattr(server, "should_exit", True))
    try:
        server.run()
    finally:
        if server.published_server_info:
            remove_server_info(settings.server_file)


if __name__ == "__main__":
    main()
