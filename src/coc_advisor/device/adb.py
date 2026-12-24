"""Talking to an Android emulator over ADB.

This is the second transport, next to `winapi` + `SendInput`. It exists
because the first one has a flaw no amount of care removes: SendInput only
reaches the *foreground* window, so every click steals the screen from
whoever is using the computer. ADB delivers into the emulator regardless of
what is in front, and it also gives us swipes, which the mouse wheel does not
reliably provide inside the game's own scrolling lists.

The emulator is MEmu, which ships its own `adb.exe` and listens on 21503.
Coordinates here are device pixels, which with a fixed emulator resolution are
the same thing as the game's client coordinates -- so everything the vision
layer already computes can be passed straight through.
"""

from __future__ import annotations

import os
import random
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

# Optional settings for a PC where MEmu is not where it usually is:
# impostazioni.json at the top of the project, e.g.
#     {"adb": "D:\\Giochi\\Microvirt\\MEmu\\adb.exe", "serial": "127.0.0.1:21513"}
# The environment variables COC_ADB and COC_SERIAL win over the file.
SETTINGS_FILE = Path(__file__).resolve().parents[3] / "impostazioni.json"


def _setting(key: str) -> str | None:
    env = os.environ.get(f"COC_{key.upper()}")
    if env:
        return env
    try:
        import json
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8")).get(key)
    except (OSError, ValueError, AttributeError):
        return None


# MEmu's first instance listens on 21503; a second one on 21513, and so on.
DEFAULT_SERIAL = _setting("serial") or "127.0.0.1:21503"

# Where MEmu puts its own adb, on whichever drive it was installed. Using
# the emulator's own binary avoids the version-skew warnings you get when a
# system-wide adb of a different build tries to drive it.
_MEMU_DIRS = (
    r"Program Files\Microvirt\MEmu",
    r"Program Files (x86)\Microvirt\MEmu",
    r"Program Files\Microvirt\MEmuHyperv",
    r"Microvirt\MEmu",
)
ADB_CANDIDATES = tuple(
    Path(f"{drive}:\\") / folder / "adb.exe"
    for drive in "CDEFGH" for folder in _MEMU_DIRS
)

# What the templates and offsets assume. MEmu must be set to this.
EXPECTED_SIZE = (1600, 900)

# The game is driven as a mouse, not as a touchscreen.
#
# MEmu presents both: a virtual touchscreen ("User Input", with ABS_MT axes)
# and a mouse. A host click reaches the game as a mouse event, and that is the
# only kind the game acts on. `input tap`, `input touchscreen tap` and raw
# `sendevent` writes to the touchscreen all arrive -- the kernel and Android
# accept them, and key events injected the same way work -- yet the game
# ignores every one of them. `input mouse tap` opens the panel on the first
# try. Cost of learning this the slow way: an afternoon.
MOUSE = "mouse"
# How far one gap in a series of taps may be from the usual one: a dragon
# every 0.12 s becomes one every 0.07 to 0.19 s.
PAUSE_SPREAD = (0.6, 1.6)

# How many of a recording's final frames to choose the sharpest from.
SHARPEST_OF_LAST = 12


def _sharpness(frame: np.ndarray) -> float:
    """How much fine detail a frame holds; blur destroys it."""
    small = frame[::2, ::2]
    grey = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(grey, cv2.CV_64F).var())


def _looks_blank(frame: np.ndarray) -> bool:
    """A frame with almost no colours in it is a failed capture, not a screen.

    A real game frame carries hundreds of thousands of distinct colours; the
    blank ones screencap returns here carry one or two.
    """
    sample = frame[::8, ::8].reshape(-1, frame.shape[2])
    return len(np.unique(sample, axis=0)) < 32


class AdbError(RuntimeError):
    """ADB is missing, unreachable, or answered with something unusable."""


class NoPicture(AdbError):
    """ADB answers, but no photo of the screen comes out of it."""


def find_adb() -> Path:
    """Locate adb.exe: the settings win, then MEmu's own, then the PATH."""
    override = _setting("adb")
    if override and Path(override).exists():
        return Path(override)
    for candidate in ADB_CANDIDATES:
        if candidate.exists():
            return candidate
    from shutil import which

    found = which("adb")
    if found:
        return Path(found)
    raise AdbError(
        "adb.exe non trovato. Installa MEmu, oppure scrivi il percorso di "
        "adb.exe in impostazioni.json (vedi LEGGIMI.txt)."
    )


SCREENSHOT_TRIES = 3
# Plain photos to try when the recording comes back empty. Measured on 24/12:
# more than half of them are blank white, never more than eight in a row.
SCREENCAP_TRIES = 8

# adb.exe is a console program. Started from a process with no console --
# the runner, when the launcher runs it under pythonw -- each call opened a
# console window of its own for a moment: dozens a minute, flashing over
# the desktop. CREATE_NO_WINDOW keeps them all invisible.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Multi-touch, for the one gesture that needs two fingers: the pinch that
# zooms out. Taps have to go through `input mouse` on this emulator -- the
# game ignores injected touches -- but a pinch has no mouse equivalent, and
# the touch device does accept this.
#
# /dev/input/event6 is "User Input": sixteen slots, ABS_MT_POSITION_X up to
# 1600 and Y up to 900. The whole gesture goes out as one shell command;
# sent one sendevent at a time it is far too slow to read as a gesture.
TOUCH_DEVICE = "/dev/input/event6"
MT_SLOT, MT_TRACKING, MT_X, MT_Y, MT_PRESSURE = 47, 57, 53, 54, 58
BTN_TOUCH = 330
NO_FINGER = -1
MT_SLOTS = 16                   # what the device declares: ABS_MT_SLOT 0..15

# The touch device is shared. Contacts can be left "down" in Android's eyes
# -- found that way after a pinch stopped working: two phantom fingers in
# slots the gesture never used, both with the same pointer id. With two
# fingers already on the glass the game no longer sees a new pinch. Worse,
# a plain release does not clear them: the kernel drops a tracking id of -1
# for a slot it already holds at -1, so Android never hears about it.
#
# So every gesture starts by giving each slot a fresh id and taking it away
# again inside one frame. The kernel passes both (they differ from what it
# holds), Android ends the frame with the slot empty, and no touch is ever
# delivered to the game. Checked with dumpsys input: pointerCount=0 after.


@dataclass
class Adb:
    """A connection to one emulator."""

    serial: str = DEFAULT_SERIAL
    path: Path | None = None
    # Pulling a one-second recording off this emulator normally takes a
    # couple of seconds, but twice in an afternoon it did not come back
    # inside twenty and took the whole run down with it.
    timeout: float = 35.0

    def __post_init__(self) -> None:
        self.path = Path(self.path) if self.path else find_adb()
        self._use_recording = False

    # -- plumbing ---------------------------------------------------------

    def _run(self, *args: str, binary: bool = False,
             allow_fail: bool = False) -> bytes | str:
        cmd = [str(self.path), "-s", self.serial, *args]
        try:
            done = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=self.timeout,
                check=False, creationflags=NO_WINDOW,
            )
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"adb {' '.join(args)}: tempo scaduto") from exc
        if done.returncode != 0 and not allow_fail:
            err = done.stderr.decode("utf-8", "replace").strip()
            raise AdbError(f"adb {' '.join(args)}: {err or 'errore sconosciuto'}")
        return done.stdout if binary else done.stdout.decode("utf-8", "replace")

    def shell(self, *args: str, allow_fail: bool = False) -> str:
        out = self._run("shell", *args, allow_fail=allow_fail)
        assert isinstance(out, str)
        return out

    def connect(self) -> str:
        """Attach to the emulator. Safe to call when already attached."""
        cmd = [str(self.path), "connect", self.serial]
        done = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=self.timeout, check=False, creationflags=NO_WINDOW,
        )
        answer = (done.stdout + done.stderr).decode("utf-8", "replace").strip()
        if "cannot connect" in answer or "failed" in answer.lower():
            raise AdbError(
                f"non riesco a connettermi a {self.serial}: {answer}\n"
                "  MEmu e' acceso? L'ADB va abilitato nelle sue impostazioni."
            )
        return answer

    def is_connected(self) -> bool:
        cmd = [str(self.path), "devices"]
        done = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=self.timeout, check=False, creationflags=NO_WINDOW,
        )
        for line in done.stdout.decode("utf-8", "replace").splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[0] == self.serial and parts[1] == "device":
                return True
        return False

    def ensure_connected(self) -> None:
        if not self.is_connected():
            self.connect()
            if not self.is_connected():
                raise AdbError(f"{self.serial} non risponde dopo il connect")

    # -- what the emulator is -------------------------------------------

    def screen_size(self) -> tuple[int, int]:
        """(width, height) in device pixels, from `wm size`."""
        out = self.shell("wm", "size")
        # "Physical size: 1600x900", sometimes with an Override line after it.
        best = None
        for line in out.splitlines():
            if "size:" not in line:
                continue
            value = line.split("size:")[1].strip()
            try:
                w, h = (int(v) for v in value.lower().split("x"))
            except ValueError:
                continue
            best = (w, h)
            if line.lower().startswith("override"):
                break          # an override is what is actually in effect
        if best is None:
            raise AdbError(f"non riesco a leggere la risoluzione da: {out!r}")
        return best

    def check_size(self) -> tuple[int, int, bool]:
        """Size plus whether it matches what the vision layer expects."""
        size = self.screen_size()
        return size[0], size[1], size == EXPECTED_SIZE

    # -- reading ----------------------------------------------------------

    def screenshot(self) -> np.ndarray:
        """A frame, retrying when the emulator stalls.

        Capture is the one call every loop makes, over and over, so a
        single stall used to end an attack mid-battle with a traceback. The
        emulator recovers on its own within a second or two; waiting for it
        is cheaper than losing the run.
        """
        trouble: Exception | None = None
        for attempt in range(SCREENSHOT_TRIES):
            try:
                return self._screenshot_once()
            except AdbError as exc:
                trouble = exc
                time.sleep(1.5 * (attempt + 1))
        assert trouble is not None
        raise trouble

    def _screenshot_once(self) -> np.ndarray:
        """One frame, as BGR.

        Two routes, cheap first. `screencap` takes about 120 ms, but on this
        emulator it sometimes returns a blank white frame: the game draws into
        a surface that is not composited into the buffer screencap reads, and
        after a game update it stopped appearing there at all. A one-second
        `screenrecord` does contain it, at about 2.4 s a frame.

        Which route works is a property of the session, not of the moment, so
        once the recording is needed it stays in use and the blank screencap
        is not paid for again.

        Unless the recording is the one that fails: it only holds the frames
        that changed, so on a screen standing still it is empty. On 24/12
        that ended the run, with plain photos coming out one in two.
        """
        if not self._use_recording:
            frame = self._screencap()
            if frame is not None and not _looks_blank(frame):
                return frame
            self._use_recording = True
        frame = self._recorded_frame()
        for _try in range(SCREENCAP_TRIES):
            if frame is not None:
                break
            frame = self._screencap()
            if frame is not None and _looks_blank(frame):
                frame = None
        if frame is None:
            raise NoPicture(
                "nessuna cattura utilizzabile: screencap restituisce una "
                "schermata vuota e la registrazione non e' riuscita"
            )
        return frame

    def _screencap(self) -> np.ndarray | None:
        data = self._run("exec-out", "screencap", "-p", binary=True)
        assert isinstance(data, bytes)
        if not data:
            self.shell("screencap", "-p", "/sdcard/coc-shot.png", allow_fail=True)
            data = self._run("exec-out", "cat", "/sdcard/coc-shot.png",
                             binary=True, allow_fail=True)
            assert isinstance(data, bytes)
        if not data:
            return None
        return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)

    def _recorded_frame(self, seconds: int = 1) -> np.ndarray | None:
        """The last frame of a short screen recording."""
        remote = "/sdcard/coc-frame.mp4"
        try:
            self.shell("screenrecord", "--time-limit", str(seconds), remote,
                       allow_fail=True)
            data = self._run("exec-out", "cat", remote, binary=True, allow_fail=True)
            assert isinstance(data, bytes)
            if len(data) < 1000:
                return None
            handle, local = tempfile.mkstemp(suffix=".mp4")
            try:
                with os.fdopen(handle, "wb") as out:
                    out.write(data)
                # Keep the sharpest of the last frames, not simply the last.
                #
                # A second of H.264 is about fifty frames and they are not
                # equally sharp: on a soft one the purple cost orb loses its
                # colour and is not found at all, so a button that is plainly
                # on screen reads as missing, and 100 000 reads as 1 000 000.
                # We were decoding every frame and discarding all but one
                # anyway. Taking the crispest of the last few costs nothing,
                # and they all show the same screen -- the game is sitting
                # still by the time we look.
                capture = cv2.VideoCapture(local)
                recent: list[np.ndarray] = []
                while True:
                    ok, image = capture.read()
                    if not ok:
                        break
                    recent.append(image)
                    if len(recent) > SHARPEST_OF_LAST:
                        recent.pop(0)
                capture.release()
                frame = max(recent, key=_sharpness) if recent else None
            finally:
                try:
                    os.remove(local)
                except OSError:
                    pass
            return frame
        finally:
            self.shell("rm", "-f", remote, allow_fail=True)

    # -- writing ----------------------------------------------------------

    def tap(self, x: int, y: int, jitter: int = 0) -> tuple[int, int]:
        """Tap a device pixel. Returns where it actually landed."""
        if jitter:
            x += random.randint(-jitter, jitter)
            y += random.randint(-jitter, jitter)
        self.shell("input", MOUSE, "tap", str(int(x)), str(int(y)))
        return int(x), int(y)

    def taps(self, points, *, pause: float = 0.08, jitter: int = 0) -> list[tuple[int, int]]:
        """Several taps in one adb call, about `pause` seconds apart.

        A line of eight dragons tapped one adb call at a time came out a
        second apart; the line is meant to land together. Each gap is drawn
        on its own (PAUSE_SPREAD), so no two lines have the same rhythm.
        """
        landed, steps = [], []
        for x, y in points:
            if jitter:
                x += random.randint(-jitter, jitter)
                y += random.randint(-jitter, jitter)
            landed.append((int(x), int(y)))
            steps.append(f"input {MOUSE} tap {int(x)} {int(y)}")
        if steps:
            # One string, no "sh -c": adb joins its arguments with spaces,
            # so "sh -c input mouse tap ...; ..." ran a bare `input` and
            # lost the first tap of every series -- the eighth dragon, the
            # one Earthquake, a Rage (first real E-Drag attack, 16/12).
            line = steps[0]
            for step in steps[1:]:
                gap = pause * random.uniform(*PAUSE_SPREAD)
                line += f"; sleep {gap:.3f}; {step}"
            self.shell(line)
        return landed

    def swipe(self, x1: int, y1: int, x2: int, y2: int, ms: int = 300) -> None:
        """Drag from one point to another over `ms` milliseconds.

        This is what scrolls the game's own lists. A wheel event does not: the
        game is a touch application and reads drags, not notches.
        """
        self.shell(
            "input", MOUSE, "swipe",
            str(int(x1)), str(int(y1)), str(int(x2)), str(int(y2)), str(int(ms)),
        )

    def back(self) -> None:
        self.shell("input", "keyevent", "4")

    # -- the app ----------------------------------------------------------

    def is_in_front(self, package: str) -> bool:
        """Is this app the one a tap will actually reach?

        The question to ask before acting. `is_running` answers a different
        and weaker one, and an advert on top makes them disagree.
        """
        return self.foreground_package() == package

    def is_running(self, package: str) -> bool:
        # `pidof` exits 1 when it finds nothing, which is an answer, not a
        # failure -- so a non-zero exit must not be treated as an error here.
        return bool(self.shell("pidof", package, allow_fail=True).strip())

    def launch(self, package: str) -> None:
        self.shell("monkey", "-p", package, "-c",
                   "android.intent.category.LAUNCHER", "1", allow_fail=True)

    def pinch(self, cx: int, cy: int, *, start_gap: int, end_gap: int,
              steps: int = 12, device: str | None = None) -> None:
        """Two fingers moving together or apart, centred on (cx, cy).

        start_gap larger than end_gap pinches in, which zooms out. Each
        gesture uses tracking ids it has never used before: reusing 1 and 2
        every time let the kernel treat a new finger as the old one.
        """
        node = device or self.touch_device()
        out: list[str] = []

        def event(kind: int, code: int, value: int) -> None:
            out.append(f"sendevent {node} {kind} {code} {value}")

        def sync() -> None:
            event(0, 0, 0)

        for slot in range(MT_SLOTS):
            event(3, MT_SLOT, slot)
            event(3, MT_TRACKING, 30_000 + slot)
            event(3, MT_TRACKING, NO_FINGER)
        event(1, BTN_TOUCH, 0)
        sync()

        self._touch_ids = getattr(self, "_touch_ids", random.randint(100, 20_000))
        self._touch_ids = (self._touch_ids + 2) % 29_000 or 100
        ids = (self._touch_ids, self._touch_ids + 1)

        for step in range(steps):
            share = step / float(max(1, steps - 1))
            gap = int(start_gap + (end_gap - start_gap) * share)
            for slot, sign in ((0, -1), (1, 1)):
                event(3, MT_SLOT, slot)
                if step == 0:
                    event(3, MT_TRACKING, ids[slot])
                    event(3, MT_PRESSURE, 10)
                event(3, MT_X, max(0, cx + sign * gap))
                event(3, MT_Y, cy)
            if step == 0:
                event(1, BTN_TOUCH, 1)
            sync()
        for slot in (0, 1):
            event(3, MT_SLOT, slot)
            event(3, MT_TRACKING, NO_FINGER)
        event(1, BTN_TOUCH, 0)
        sync()
        # Same reason as `taps`: with "sh -c" in front the first event was
        # swallowed. It was the harmless first slot-clear, but still.
        self.shell(" ; ".join(out), allow_fail=True)

    def touch_device(self) -> str:
        """The touch device's node, found by what it can do, not by number.

        On this PC it is /dev/input/event6, but the number is just the order
        the emulator created its devices in, and another MEmu install need
        not agree. A wrong node fails silently -- the pinch goes nowhere and
        the attack opens zoomed in -- so look for the device that reports
        multi-touch positions, preferring the one named "User Input".
        """
        cached = getattr(self, "_touch_node", None)
        if cached:
            return cached
        found = None
        try:
            listing = self.shell("getevent", "-pl", allow_fail=True) or ""
        except AdbError:
            listing = ""
        node, name, best = None, "", []
        for line in listing.splitlines():
            line = line.strip()
            if line.startswith("add device"):
                node = line.split(":", 1)[1].strip()
                name = ""
            elif line.startswith("name:"):
                name = line.split(":", 1)[1].strip().strip('"')
            elif "ABS_MT_POSITION_X" in line and node:
                best.append((name == "User Input", node))
                node = None
        if best:
            found = sorted(best, reverse=True)[0][1]
        self._touch_node = found or TOUCH_DEVICE
        return self._touch_node

    def touches_down(self) -> int | None:
        """How many fingers Android thinks are on the touch device."""
        import re
        out = self.shell("dumpsys", "input", allow_fail=True) or ""
        state = out.split("Input Reader State:")[-1]
        block = state[state.find("User Input"):]
        hit = re.search(r"Last Raw Touch: pointerCount=(\d+)", block)
        return int(hit.group(1)) if hit else None

    def force_stop(self, package: str) -> None:
        """Kill an app outright. The last rung of the watchdog's ladder."""
        self.shell("am", "force-stop", package, allow_fail=True)

    def list_packages(self, needle: str = "") -> list[str]:
        out = self.shell("pm", "list", "packages", needle, allow_fail=True)
        return sorted(line.split(":", 1)[-1].strip()
                      for line in out.splitlines() if line.strip())

    def foreground_package(self) -> str:
        """Which app is in front.

        Ask `dumpsys window`, not `dumpsys window displays`: on this emulator
        the displays dump holds only the display's geometry and no focus line
        at all, so the narrower query silently returned nothing and every
        caller read "no idea" as "fine".

        This is the question that matters, and `is_running` is not it. MEmu
        opens a Play Store advert over whatever is running, and the game sits
        behind it: still running, not in front, and not listening. Asking the
        wrong question cost a start-up: the launch was skipped as unnecessary
        and the advert stayed up for two and a half minutes.
        """
        out = self.shell("dumpsys", "window")
        for line in out.splitlines():
            if "mCurrentFocus" in line or "mFocusedApp" in line:
                for token in line.replace("/", " ").split():
                    if "." in token and not token.startswith("mCurrent"):
                        return token.strip("{}")
        return ""
