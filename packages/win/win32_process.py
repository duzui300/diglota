"""64-bit-safe Win32 process-image lookup shared by setup and desktop shell.

Strictly standard library only: ``installer.spec`` and ``uninstaller.spec``
import this module through ``setup_common.py`` and must never pull in ``app``,
``webview``, ``uvicorn``, ``fastapi``, or ``starlette``.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import sys
from pathlib import PureWindowsPath
from typing import Any

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _configure_win32_apis(user32: Any, kernel32: Any) -> None:
    """Attach explicit 64-bit-safe ``argtypes`` and ``restype`` declarations."""
    user32.GetWindowThreadProcessId.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.wintypes.DWORD),
    ]
    user32.GetWindowThreadProcessId.restype = ctypes.wintypes.DWORD

    kernel32.OpenProcess.argtypes = [
        ctypes.wintypes.DWORD,
        ctypes.wintypes.BOOL,
        ctypes.wintypes.DWORD,
    ]
    kernel32.OpenProcess.restype = ctypes.c_void_p

    kernel32.QueryFullProcessImageNameW.argtypes = [
        ctypes.c_void_p,
        ctypes.wintypes.DWORD,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = ctypes.wintypes.BOOL

    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.wintypes.BOOL


def executable_basename(path: str) -> str:
    """Case-folded executable filename parsed with ``PureWindowsPath``."""
    if not path:
        return ""
    return PureWindowsPath(path).name.casefold()


def window_process_image(
    hwnd: int,
    *,
    user32: Any | None = None,
    kernel32: Any | None = None,
) -> str:
    """Return the full executable path owning ``hwnd``, or empty string."""
    if user32 is None or kernel32 is None:
        if sys.platform != "win32":
            return ""
        if user32 is None:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
        if kernel32 is None:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _configure_win32_apis(user32, kernel32)

    pid = ctypes.wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(ctypes.c_void_p(hwnd), ctypes.byref(pid))
    if not pid.value:
        return ""

    process = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not process:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(1024)
        size = ctypes.wintypes.DWORD(len(buffer))
        if not kernel32.QueryFullProcessImageNameW(process, 0, buffer, ctypes.byref(size)):
            return ""
        return buffer.value
    finally:
        kernel32.CloseHandle(process)


def window_process_name(
    hwnd: int,
    *,
    user32: Any | None = None,
    kernel32: Any | None = None,
) -> str:
    """Return the case-folded executable basename owning ``hwnd``, or empty string."""
    return executable_basename(window_process_image(hwnd, user32=user32, kernel32=kernel32))
