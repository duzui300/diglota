"""Windows desktop helpers: DPI-aware placement, single-instance mutex, and dialogs."""

from __future__ import annotations

import ctypes
import sys
import time
from collections.abc import Callable

from win32_process import executable_basename, window_process_name

APP_NAME = "Diglota"
MUTEX_NAME = "Local\\Diglota.Desktop"


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def _dpi_scale() -> float:
    """Windows' display scale (1.5 at 150%), as pywebview uses it.

    pywebview calls ``SetProcessDPIAware`` when it starts, so from that point on
    Windows reports this process physical pixels -- 2560 wide, not 1707 -- while
    ``window.move`` takes logical ones. This is the divisor between the two.
    """
    if sys.platform != "win32":
        return 1.0
    try:
        dpi = int(ctypes.windll.user32.GetDpiForSystem())
    except Exception:
        return 1.0
    return dpi / 96.0 if 72 <= dpi <= 480 else 1.0


def _work_area() -> tuple[int, int, int, int] | None:
    """The desktop minus the taskbar, in the logical units ``window.move`` uses.

    ``SPI_GETWORKAREA``, not the full screen: a window sized to the screen puts its
    bottom edge under the taskbar, which is exactly how a maximised-looking app
    starts with a button no one can reach.
    """
    if sys.platform != "win32":
        return None
    rect = _RECT()
    try:
        ok = ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)
    except Exception:
        return None
    if not ok:
        return None
    scale = _dpi_scale()
    return (round(rect.left / scale), round(rect.top / scale),
            round(rect.right / scale), round(rect.bottom / scale))


_DEFAULT_WORK_AREA = _work_area


def _resolve_work_area() -> Callable[[], tuple[int, int, int, int] | None]:
    if _work_area is not _DEFAULT_WORK_AREA:
        return _work_area
    shell_mod = sys.modules.get("diglota_win.shell")
    if shell_mod is not None:
        shell_fn = getattr(shell_mod, "_work_area", _DEFAULT_WORK_AREA)
        if shell_fn is not _DEFAULT_WORK_AREA:
            return shell_fn
    return _work_area


def _fit_to_screen(width: int, height: int) -> tuple[int, int]:
    """A window saved on a larger monitor must not open off this one."""
    area = _resolve_work_area()()
    if not area:
        return width, height
    left, top, right, bottom = area
    return min(width, right - left), min(height, bottom - top)


def _place(x: int, y: int, width: int, height: int) -> tuple[int, int]:
    """Pull a saved position back onto the work area.

    A position saved on a monitor that is no longer connected is not a reason to
    open the app somewhere invisible; neither is a position that was already
    half off-screen when it was saved. Clamping keeps the whole window reachable
    and still respects a window the reader moved deliberately.
    """
    area = _resolve_work_area()()
    if not area:
        return x, y
    left, top, right, bottom = area
    if left <= x and top <= y and x + width <= right and y + height <= bottom:
        return x, y
    return _centered(width, height) or (x, y)


def _centered(width: int, height: int) -> tuple[int, int] | None:
    area = _resolve_work_area()()
    if not area:
        return None
    left, top, right, bottom = area
    return left + max(0, (right - left - width) // 2), top + max(0, (bottom - top - height) // 2)


# -- single instance ------------------------------------------------------ #

_mutex_handle: object | None = None


def _single_instance() -> bool:
    """One copy per user. A second double-click restores the first window instead
    of starting a second engine against the same database."""
    global _mutex_handle
    if sys.platform != "win32":
        return True
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p)
    _mutex_handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return True
    _focus_existing()
    return False


def _window_process_name(hwnd: int) -> str:
    """Case-folded executable basename owning ``hwnd``, or empty string."""
    return window_process_name(hwnd)


def _focus_existing() -> None:
    if sys.platform != "win32":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.FindWindowW.restype = ctypes.c_void_p
    expected = executable_basename(sys.executable) if getattr(sys, "frozen", False) else ""
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        hwnd = user32.FindWindowW(None, APP_NAME)
        if hwnd and (not expected or _window_process_name(hwnd) == expected):
            user32.ShowWindow(ctypes.c_void_p(hwnd), 9)       # SW_RESTORE
            user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
            return
        time.sleep(0.2)


def _message_box(text: str) -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, 0x10)
        except Exception:
            pass
