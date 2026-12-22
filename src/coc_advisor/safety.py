"""ESC kill switch for the action layer.

Every automatic sequence must be interruptible, and it must be interruptible
*while the game holds the foreground* -- which it will, because SendInput only
reaches the foreground window. That rules out anything that needs our own
window to receive the key, so we poll `GetAsyncKeyState`, which reads the
global key state regardless of who has focus.

The switch runs in its own daemon thread and only ever sets a flag; the actors
call `check()` between steps and raise. Nothing is killed mid-click: a click is
a down/up pair and leaving the button down would be worse than finishing it.
"""

from __future__ import annotations

import ctypes
import threading
import time

from .device.winapi import IS_WINDOWS, _require_windows, user32

VK_ESCAPE = 0x1B

if IS_WINDOWS:
    # Returns SHORT. Without this the sign bit lands in the wrong place and the
    # "key is down" test (0x8000) never fires.
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]


class Aborted(RuntimeError):
    """The user hit the kill switch."""


class KillSwitch:
    """Watches a key; `check()` raises Aborted once it has been pressed.

    Use as a context manager so the watcher thread always stops::

        with KillSwitch() as kill:
            kill.check()
            ...
    """

    def __init__(self, key: int = VK_ESCAPE, poll_seconds: float = 0.02,
                 hold_seconds: float = 0.0) -> None:
        # The key is seen whatever window has the focus. In a run that lasts
        # hours next to other work, one ESC meant for a browser or a video
        # stopped the bot -- twice on 22/12. Held down, it is on purpose.
        self._hold = hold_seconds
        self._key = key
        self._poll = poll_seconds
        self._pressed = threading.Event()
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> "KillSwitch":
        _require_windows()
        # GetAsyncKeyState latches "pressed since last call", so one throwaway
        # read clears any press that happened before we started watching --
        # otherwise an ESC typed a minute ago aborts the run instantly.
        user32.GetAsyncKeyState(self._key)
        self._thread = threading.Thread(
            target=self._watch, name="killswitch", daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stopping.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

    def __enter__(self) -> "KillSwitch":
        return self.start()

    def __exit__(self, *exc_info: object) -> bool:
        self.stop()
        return False

    # -- state -------------------------------------------------------------

    def _watch(self) -> None:
        since = None
        while not self._stopping.is_set():
            if user32.GetAsyncKeyState(self._key) & 0x8000:
                now = time.monotonic()
                since = now if since is None else since
                if now - since >= self._hold:
                    self._pressed.set()
                    return
            else:
                since = None
            time.sleep(self._poll)

    @property
    def triggered(self) -> bool:
        return self._pressed.is_set()

    def check(self, where: str = "") -> None:
        """Raise if the key has been pressed. Call between steps, not inside clicks."""
        if self._pressed.is_set():
            suffix = f" ({where})" if where else ""
            raise Aborted(f"ESC premuto: sequenza interrotta{suffix}")

    def sleep(self, seconds: float) -> None:
        """Wait, but wake up early and raise if the switch fires."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.check()
            time.sleep(min(self._poll, max(deadline - time.monotonic(), 0.0)))
        self.check()


class NullSwitch:
    """Stand-in for code paths that take a switch but are not interruptible."""

    triggered = False

    def check(self, where: str = "") -> None:
        return None

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def __enter__(self) -> "NullSwitch":
        return self

    def __exit__(self, *exc_info: object) -> bool:
        return False

    def stop(self) -> None:
        return None
