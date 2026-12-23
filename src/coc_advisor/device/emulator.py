"""The emulator as a device: same facade as `WindowDevice`, over ADB.

Everything above the device layer -- the digit bank, the popup reader, the
guards -- works in client coordinates and does not care how a frame arrives
or how a tap is delivered. So a second device that speaks ADB slots in
underneath without any of that changing.

Two differences from the window device, and both are improvements:

* **No focus.** `SendInput` reaches only the foreground window, so the window
  device must steal the screen for every click. ADB delivers into the
  emulator whatever is in front, which means the bot can run while the
  computer is used for something else.
* **Real drags.** The game is a touch application: its lists scroll by drag,
  not by wheel notches. `input swipe` is the gesture it actually expects.

Coordinates are device pixels. With the emulator fixed at the resolution the
templates assume, those are the client coordinates, so `to_screen` is the
identity -- it exists only to keep the two devices interchangeable.
"""

from __future__ import annotations

import random
import time

import numpy as np

from .. import humanize
from .adb import Adb, AdbError, EXPECTED_SIZE

COC_PACKAGE = "com.supercell.clashofclans"


class EmulatorDevice:
    """Screenshot + tap against an Android emulator over ADB."""

    # The action layer asks this before doing any focus dance.
    needs_focus = False

    def __init__(self, adb: Adb | None = None, *, package: str = COC_PACKAGE) -> None:
        self._adb = adb or Adb()
        self._package = package
        self._size: tuple[int, int] | None = None
        # Called with every frame before it is handed out; may raise.
        self.on_frame = None

    # -- identity ---------------------------------------------------------

    @property
    def adb(self) -> Adb:
        return self._adb

    @property
    def size(self) -> tuple[int, int]:
        """(width, height) in device pixels, read once and remembered."""
        if self._size is None:
            self._size = self._adb.screen_size()
        return self._size

    def describe(self) -> str:
        w, h = self.size
        ok = "" if (w, h) == EXPECTED_SIZE else (
            f"  ATTENZIONE: atteso {EXPECTED_SIZE[0]}x{EXPECTED_SIZE[1]}"
        )
        return f"emulatore {self._adb.serial}  {w}x{h}{ok}"

    # -- lifecycle --------------------------------------------------------

    def connect(self) -> None:
        self._adb.ensure_connected()
        self._size = None

    def hold(self, x: int, y: int, *, seconds: float = 3.0,
             jitter: int = 0) -> tuple[int, int]:
        """Press and keep pressing, which is how troops are deployed.

        A swipe that starts and ends on the same point is a long press, and
        the game reads it as a finger held down: one hold of about three
        seconds empties a whole troop slot. Verified -- the bar went from
        eight filled slots to seven, and eight dragons appeared on the map.
        """
        if jitter:
            x += random.randint(-jitter, jitter)
            y += random.randint(-jitter, jitter)
        x, y = int(x), int(y)
        self.adb.swipe(x, y, x, y, int(seconds * 1000))
        return x, y

    def zoom_out(self, *, rounds: int = 5, settle: float = 1.4,
                 log=None) -> int:
        """Pinch out until the view stops changing. Returns the pinches used.

        The attack screen is usually already zoomed out, but not always --
        one real round opened zoomed in, every corner of the screen landed
        inside the enemy's base, and four slots in a row refused to deploy
        before the run gave up. Rather than count on it, pinch and watch:
        when a pinch changes nothing, the view is as wide as it goes.
        """
        import cv2

        width, height = self.size
        done = 0
        before = self.screenshot()
        for _round in range(rounds):
            self.adb.pinch(width // 2, height // 2,
                           start_gap=int(width * 0.19),
                           end_gap=int(width * 0.03))
            time.sleep(settle)
            after = self.screenshot()
            moved = float((cv2.absdiff(before, after) > 28).mean() * 100)
            done += 1
            if log:
                log(f"   zoom indietro {done}: schermo cambiato {moved:.1f}%")
            before = after
            if moved < 8.0:
                break
        return done

    def back(self) -> None:
        """Android's Back, which closes whatever the game has open.

        Worth having because it needs no coordinates: when the screen is one
        we do not recognise, pressing Back is safer than pressing a place we
        have guessed at.
        """
        self.adb.back()

    def refresh(self) -> None:
        """Nothing to re-measure: an emulator screen does not move or resize."""

    def ensure_visible(self, settle: float = 0.0) -> bool:
        """Always readable. ADB captures the framebuffer, not the desktop."""
        return False

    def close(self) -> None:
        """Leave the connection up: other tools may be using the same adb."""

    # -- reading ----------------------------------------------------------

    def screenshot(self) -> np.ndarray:
        frame = self._adb.screenshot()
        if self.on_frame is not None:
            self.on_frame(frame)
        return frame

    def game_is_running(self) -> bool:
        return self._adb.is_running(self._package)

    def game_in_foreground(self) -> bool:
        return self._package in self._adb.foreground_package()

    # -- writing ----------------------------------------------------------

    def to_screen(self, x: int, y: int) -> tuple[int, int]:
        """Identity: device pixels already are the coordinates we speak."""
        return x, y

    def press(self, x: int, y: int) -> tuple[int, int]:
        """One tap. The jitter is the humanisation a touch event can carry."""
        return self._adb.tap(x, y, jitter=2)

    def taps(self, points, *, pause: float = 0.08) -> list[tuple[int, int]]:
        """A quick series of taps, each nudged a little like `press`."""
        return self._adb.taps(points, pause=pause, jitter=2)

    def drag(self, x1: int, y1: int, x2: int, y2: int, ms: int | None = None) -> None:
        """A swipe, with a duration that varies the way a thumb does."""
        if ms is None:
            ms = int(humanize.delay(0.22, spread=0.25) * 1000)
        self._adb.swipe(x1, y1, x2, y2, max(60, ms))


def find_emulator(serial: str | None = None) -> EmulatorDevice | None:
    """Connect to the emulator, or None with the reason printed by the caller."""
    adb = Adb(serial=serial) if serial else Adb()
    try:
        adb.ensure_connected()
    except AdbError:
        return None
    return EmulatorDevice(adb)
