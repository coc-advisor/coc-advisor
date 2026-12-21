"""Thin ctypes/pywin32 layer over the Win32 calls we need.

Kept separate from the capture backends so the rest of the codebase never
imports win32 directly -- that way the project still *imports* on Linux/macOS
(useful for tests on saved screenshots) and only fails when you actually try to
touch a window.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    # Tell Windows we handle DPI ourselves, otherwise window rectangles come
    # back in virtualised coordinates and every click lands slightly off.
    try:
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)  # PER_MONITOR_DPI_AWARE
    except Exception:  # pragma: no cover - older Windows
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass
else:  # pragma: no cover - placeholders so the module imports anywhere
    user32 = None
    gdi32 = None


class Win32Unavailable(RuntimeError):
    """Raised when a Win32-only call is attempted off Windows."""


def _require_windows() -> None:
    if not IS_WINDOWS:
        raise Win32Unavailable(
            "This command needs Windows: Google Play Games only runs there."
        )


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    class_name: str
    # Client area in screen coordinates: this is the pixel region the game
    # actually draws into, excluding title bar and borders.
    left: int
    top: int
    width: int
    height: int
    visible: bool
    pid: int
    # A minimised window reports a 0x0 rectangle at (-32000, -32000). It is
    # still a perfectly good window; callers must not mistake it for absent.
    minimised: bool = False
    # Full window including title bar and borders, also screen-relative.
    # PrintWindow draws from *this* origin, not the client origin, so the
    # capture backend needs both rectangles to crop correctly.
    win_left: int = 0
    win_top: int = 0
    win_width: int = 0
    win_height: int = 0

    @property
    def size(self) -> tuple[int, int]:
        return self.width, self.height

    @property
    def client_offset(self) -> tuple[int, int]:
        """Where the client area starts inside the window bitmap, in pixels."""
        return self.left - self.win_left, self.top - self.win_top

    def describe(self) -> str:
        return (
            f"hwnd=0x{self.hwnd:08X} pid={self.pid} "
            f"client {self.width}x{self.height}+{self.left}+{self.top} "
            f"window {self.win_width}x{self.win_height}+{self.win_left}+{self.win_top} "
            f"offset={self.client_offset} "
            f"class={self.class_name!r} title={self.title!r}"
        )


def _client_rect_on_screen(hwnd: int) -> tuple[int, int, int, int]:
    """Return (left, top, width, height) of the client area, screen-relative."""
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    width = rect.right - rect.left
    height = rect.bottom - rect.top

    point = wintypes.POINT(rect.left, rect.top)
    user32.ClientToScreen(hwnd, ctypes.byref(point))
    return point.x, point.y, width, height


def _window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """Return (left, top, width, height) of the whole window, screen-relative."""
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return (
        rect.left,
        rect.top,
        rect.right - rect.left,
        rect.bottom - rect.top,
    )


def _window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _window_text(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def _class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def info_for(hwnd: int) -> WindowInfo:
    _require_windows()
    left, top, width, height = _client_rect_on_screen(hwnd)
    win_left, win_top, win_width, win_height = _window_rect(hwnd)
    return WindowInfo(
        hwnd=hwnd,
        title=_window_text(hwnd),
        class_name=_class_name(hwnd),
        left=left,
        top=top,
        width=width,
        height=height,
        visible=bool(user32.IsWindowVisible(hwnd)),
        pid=_window_pid(hwnd),
        minimised=bool(user32.IsIconic(hwnd)),
        win_left=win_left,
        win_top=win_top,
        win_width=win_width,
        win_height=win_height,
    )


# WINFUNCTYPE only exists on Windows, so build the callback type lazily -- this
# keeps the module importable elsewhere for tests against saved screenshots.
_enum_proc_type = None


def _enum_proc(callback):
    global _enum_proc_type
    if _enum_proc_type is None:
        _enum_proc_type = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
        )
    return _enum_proc_type(callback)


def list_windows(include_invisible: bool = False) -> list[WindowInfo]:
    """Every top-level window, newest Z-order first."""
    _require_windows()
    found: list[int] = []

    def _collect(hwnd, _lparam):
        found.append(hwnd)
        return True

    user32.EnumWindows(_enum_proc(_collect), 0)

    out: list[WindowInfo] = []
    for hwnd in found:
        inf = info_for(hwnd)
        if not include_invisible and not inf.visible:
            continue
        # Windows with no title and no size are almost always invisible helper
        # windows; they only add noise to `coc doctor`.
        if not include_invisible and not inf.title and inf.width * inf.height == 0:
            continue
        out.append(inf)
    return out


def list_child_windows(hwnd: int) -> list[WindowInfo]:
    """Direct and nested children of a window.

    Google Play Games may render the game into a child surface rather than the
    top-level frame, so `doctor` inspects these too.
    """
    _require_windows()
    found: list[int] = []

    def _collect(child, _lparam):
        found.append(child)
        return True

    user32.EnumChildWindows(hwnd, _enum_proc(_collect), 0)
    return [info_for(child) for child in found]


def foreground_window() -> WindowInfo | None:
    _require_windows()
    hwnd = user32.GetForegroundWindow()
    return info_for(hwnd) if hwnd else None


def restore_window(hwnd: int) -> bool:
    """Un-minimise a window. Returns True if it had to be restored."""
    _require_windows()
    SW_RESTORE = 9
    if not user32.IsIconic(hwnd):
        return False
    user32.ShowWindow(hwnd, SW_RESTORE)
    return True


def focus_window(hwnd: int) -> None:
    """Bring a window to the front.

    Windows refuses SetForegroundWindow from a process that does not own the
    current foreground window, so we nudge it: restore if minimised, then try.
    Failure is not fatal -- some capture backends do not need focus.
    """
    _require_windows()
    SW_RESTORE = 9
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)


def virtual_screen() -> tuple[int, int, int, int]:
    """(left, top, width, height) of the whole virtual desktop."""
    _require_windows()
    SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
    SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79
    return (
        user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        user32.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )
