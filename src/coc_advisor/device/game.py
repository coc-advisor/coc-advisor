"""Finding and launching Clash of Clans under Google Play Games on PC.

With no ADB we cannot ask the system which Android package is running, so
identification is done on the Windows side: window title, window class, and the
owning process image name. `coc doctor` dumps all three for every candidate so
the patterns below can be corrected against what your machine actually reports
-- they are a starting guess, not gospel.
"""

from __future__ import annotations

import os
import re
import subprocess
import time

from .. import humanize
from . import input as input_mod
from dataclasses import dataclass
from pathlib import Path

from .capture import CaptureBackend, CaptureError
from .winapi import (
    IS_WINDOWS,
    WindowInfo,
    _require_windows,
    focus_window,
    foreground_window,
    info_for,
    list_child_windows,
    list_windows,
    restore_window,
)

# Google Play Games opens each game in its own window. The title has been seen
# as the plain game name and as "<game> - Google Play Games"; match loosely.
GAME_TITLE_PATTERN = re.compile(r"clash\s*of\s*clans", re.IGNORECASE)
LAUNCHER_TITLE_PATTERN = re.compile(r"google\s*play\s*(games|giochi)", re.IGNORECASE)

# Windows that are definitely not the game surface.
_IGNORED_CLASSES = {
    "Progman",            # desktop
    "WorkerW",            # desktop helper
    "Shell_TrayWnd",      # taskbar
    "Windows.UI.Core.CoreWindow",
}


@dataclass
class GameWindow:
    """A window we believe is the running game."""

    window: WindowInfo
    children: list[WindowInfo]
    matched_on: str

    @property
    def hwnd(self) -> int:
        return self.window.hwnd

    def is_foreground(self) -> bool:
        current = foreground_window()
        if current is None:
            return False
        return current.hwnd == self.window.hwnd or any(
            current.hwnd == child.hwnd for child in self.children
        )


def candidate_windows() -> list[WindowInfo]:
    """Visible windows large enough to plausibly be a game surface."""
    _require_windows()
    out = []
    for info in list_windows():
        if info.class_name in _IGNORED_CLASSES:
            continue
        # A minimised window measures 0x0, so the size test would throw the
        # game away and `coc doctor` would report it as not running at all.
        # Keep it: focus() knows how to restore one.
        if not info.minimised and (info.width < 200 or info.height < 200):
            continue
        out.append(info)
    return out


def find_game(title_pattern: re.Pattern[str] = GAME_TITLE_PATTERN) -> GameWindow | None:
    """Locate the Clash of Clans window, if it is open."""
    _require_windows()
    for info in candidate_windows():
        if title_pattern.search(info.title):
            return GameWindow(
                window=info,
                children=list_child_windows(info.hwnd),
                matched_on=f"title matched {title_pattern.pattern!r}",
            )
    return None


def find_launcher() -> WindowInfo | None:
    """The Google Play Games shell window (not the game itself)."""
    _require_windows()
    for info in candidate_windows():
        if GAME_TITLE_PATTERN.search(info.title):
            continue
        if LAUNCHER_TITLE_PATTERN.search(info.title):
            return info
    return None


# --------------------------------------------------------------------------
# Launching
# --------------------------------------------------------------------------

def _start_menu_dirs() -> list[Path]:
    dirs = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        dirs.append(Path(appdata) / "Microsoft/Windows/Start Menu/Programs")
    program_data = os.environ.get("PROGRAMDATA")
    if program_data:
        dirs.append(Path(program_data) / "Microsoft/Windows/Start Menu/Programs")
    return [d for d in dirs if d.is_dir()]


def find_shortcuts(pattern: re.Pattern[str] = GAME_TITLE_PATTERN) -> list[Path]:
    """Start Menu .lnk files whose name matches.

    Google Play Games installs a per-game shortcut; launching that is far more
    reliable than guessing at a URI scheme, which Google does not document.
    """
    found: list[Path] = []
    for directory in _start_menu_dirs():
        for path in directory.rglob("*.lnk"):
            if pattern.search(path.stem):
                found.append(path)
    return sorted(set(found))


def launch(shortcut: Path | None = None) -> Path:
    """Start the game via its Start Menu shortcut. Returns the one used."""
    _require_windows()
    if shortcut is None:
        shortcuts = find_shortcuts()
        if not shortcuts:
            raise CaptureError(
                "no Clash of Clans shortcut found in the Start Menu. "
                "Launch the game once by hand, then run `coc doctor` so we can "
                "see what the window is actually called."
            )
        shortcut = shortcuts[0]
    os.startfile(str(shortcut))  # type: ignore[attr-defined]
    return shortcut


# --------------------------------------------------------------------------
# The device facade the rest of the codebase talks to
# --------------------------------------------------------------------------

class WindowDevice:
    """Screenshot + tap against a single game window.

    Coordinates in the public API are *client-relative*: (0, 0) is the top-left
    of the game surface, independent of where the window sits on screen. The
    vision layer works entirely in these coordinates, so templates stay valid
    when the window moves.
    """

    # The action layer asks this before doing any focus dance. SendInput only
    # reaches the foreground window, so this device cannot avoid it; the
    # emulator device can, and says so by setting this False.
    needs_focus = True

    def __init__(self, game: GameWindow, backend: CaptureBackend) -> None:
        self._game = game
        self._backend = backend

    @property
    def game(self) -> GameWindow:
        return self._game

    def refresh(self) -> None:
        """Re-read the window rectangle, in case it moved or resized."""
        self._game = GameWindow(
            window=info_for(self._game.hwnd),
            children=self._game.children,
            matched_on=self._game.matched_on,
        )

    def screenshot(self):
        self.refresh()
        return self._backend.grab(self._game.window)

    @property
    def size(self) -> tuple[int, int]:
        """(width, height) of the client area, as the emulator device has."""
        return self._game.window.width, self._game.window.height

    def press(self, x: int, y: int) -> tuple[int, int]:
        """One click at client coordinates, via SendInput."""
        screen = self.to_screen(x, y)
        input_mod.left_click(*screen, hold_seconds=humanize.hold_time())
        return screen

    def to_screen(self, x: int, y: int) -> tuple[int, int]:
        """Client coordinates -> absolute screen pixels."""
        w = self._game.window
        return w.left + x, w.top + y

    def focus(self) -> None:
        focus_window(self._game.hwnd)

    @property
    def minimised(self) -> bool:
        return self._game.window.minimised

    def ensure_visible(self, settle: float = 0.8) -> bool:
        """Restore the window if it is minimised, so it can be captured.

        `printwindow` reads a window that is behind others quite happily, but
        a minimised one has no client area to read -- it measures 0x0 -- so
        every frame would come back empty. Returns True if it had to restore.
        """
        if not restore_window(self._game.hwnd):
            return False
        time.sleep(settle)
        self.refresh()
        return True

    def close(self) -> None:
        self._backend.close()
