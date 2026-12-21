"""Mouse input via SendInput.

SendInput is used rather than mouse_event (what pyautogui reaches for) because
it is the modern API and games built on DirectX/Hyper-V surfaces -- which is
what Google Play Games is -- are far more likely to see the events.
"""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from dataclasses import dataclass

from .winapi import IS_WINDOWS, _require_windows, user32, virtual_screen

INPUT_MOUSE = 0
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_WHEEL = 0x0800


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _send(*inputs: INPUT) -> None:
    n = len(inputs)
    array = (INPUT * n)(*inputs)
    sent = user32.SendInput(n, array, ctypes.sizeof(INPUT))
    if sent != n:
        raise OSError(f"SendInput delivered {sent}/{n} events: {ctypes.get_last_error()}")


def _abs_coords(x: int, y: int) -> tuple[int, int]:
    """Screen pixels -> the 0..65535 normalised space SendInput expects."""
    vleft, vtop, vwidth, vheight = virtual_screen()
    nx = int(((x - vleft) * 65535) / max(vwidth - 1, 1))
    ny = int(((y - vtop) * 65535) / max(vheight - 1, 1))
    return nx, ny


def move_to(x: int, y: int) -> None:
    """Jump the cursor to an absolute screen pixel."""
    _require_windows()
    nx, ny = _abs_coords(x, y)
    mi = MOUSEINPUT(
        nx, ny, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
        0, None,
    )
    _send(INPUT(type=INPUT_MOUSE, mi=mi))


def left_click(x: int, y: int, hold_seconds: float = 0.05) -> None:
    """Move, press, hold briefly, release.

    The hold matters: a down/up pair in the same millisecond is sometimes
    swallowed by touch-emulation layers, and it is also the single most obvious
    signature of a script.
    """
    _require_windows()
    move_to(x, y)
    time.sleep(0.012)
    down = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, None)
    up = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, None)
    _send(INPUT(type=INPUT_MOUSE, mi=down))
    time.sleep(max(hold_seconds, 0.0))
    _send(INPUT(type=INPUT_MOUSE, mi=up))


def scroll(x: int, y: int, clicks: int) -> None:
    """Wheel scroll, used later for zooming the village view."""
    _require_windows()
    move_to(x, y)
    mi = MOUSEINPUT(0, 0, ctypes.c_long(clicks * 120).value, MOUSEEVENTF_WHEEL, 0, None)
    _send(INPUT(type=INPUT_MOUSE, mi=mi))


@dataclass(frozen=True)
class CursorPos:
    x: int
    y: int


def cursor_position() -> CursorPos:
    _require_windows()
    point = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return CursorPos(point.x, point.y)
