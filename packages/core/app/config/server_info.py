"""Atomic ``server.json`` process-discovery IPC helpers for web and desktop runners."""

from __future__ import annotations

import ipaddress
import json
import os
import uuid
from pathlib import Path

APP_VERSION = "2.2.0"


def _client_url_host(host: str) -> str:
    cleaned = (host or "").strip()
    bare = cleaned[1:-1] if cleaned.startswith("[") and cleaned.endswith("]") else cleaned
    try:
        ip = ipaddress.ip_address(bare)
    except ValueError:
        return cleaned or "127.0.0.1"
    if ip.is_unspecified:
        return "[::1]" if isinstance(ip, ipaddress.IPv6Address) else "127.0.0.1"
    if isinstance(ip, ipaddress.IPv6Address):
        return f"[{ip.compressed}]"
    return str(ip)


def write_server_info(
    path: Path, *, mode: str, host: str, port: int, version: str = APP_VERSION
) -> None:
    """Atomically publish the running server's loopback address for local clients."""
    path.parent.mkdir(parents=True, exist_ok=True)
    url_host_part = _client_url_host(host)
    payload = (
        json.dumps(
            {
                "app": "diglota",
                "version": version,
                "mode": mode,
                "url": f"http://{url_host_part}:{int(port)}",
                "host": host,
                "port": int(port),
                "pid": os.getpid(),
            },
            indent=2,
        )
        + "\n"
    )
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def remove_server_info(path: Path) -> None:
    """Remove ``server.json`` only if this process owns it."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return
    if isinstance(data, dict) and data.get("pid") == os.getpid():
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
