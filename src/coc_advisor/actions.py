"""The action layer: turning a client-relative target into a real click.

Three things the rest of the code should not have to think about.

**Focus.** Reading works in the background (`printwindow` does not need the
window in front), but SendInput delivers to whatever window is *foreground*.
So every click has to steal focus first, and we must verify we actually got
it -- Windows refuses SetForegroundWindow from a process that does not own the
current foreground window, and it refuses *silently*. Clicking without that
check would send the click to whatever the user is typing in.

**Coordinates.** Everything above this layer speaks client coordinates; only
here do they become screen pixels.

**Humanisation.** Travel along a Bezier path, land on a jittered point inside
the target radius, hold for a randomised time. See `humanize`.

`dry_run=True` does all of it except the actual button press, so a sequence can
be rehearsed and logged before it is allowed to spend anything.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from . import humanize
from .device import input as input_mod
from .device.game import WindowDevice
from .device.winapi import foreground_window
from .humanize import Target
from .safety import KillSwitch, NullSwitch


class FocusError(RuntimeError):
    """We could not bring the game window to the foreground."""


@dataclass(frozen=True)
class TapResult:
    """What a tap actually did, for logging and for the confirmation prompt."""

    target: Target
    client: tuple[int, int]
    screen: tuple[int, int]
    dry_run: bool

    def describe(self) -> str:
        kind = "SIMULATO" if self.dry_run else "eseguito"
        return (
            f"click {kind}: client {self.client} -> schermo {self.screen} "
            f"(bersaglio {self.target.x},{self.target.y} r={self.target.radius})"
        )


def ensure_focus(
    device: WindowDevice,
    kill: KillSwitch | NullSwitch | None = None,
    attempts: int = 3,
) -> None:
    """Bring the game to the front and confirm it got there.

    Raises FocusError rather than clicking blind.
    """
    kill = kill or NullSwitch()
    for attempt in range(attempts):
        kill.check("focus")
        if device.game.is_foreground():
            return
        device.focus()
        # The window manager needs a moment; the game also redraws on activate.
        kill.sleep(0.12 + 0.1 * attempt)
        device.refresh()
    if device.game.is_foreground():
        return
    current = foreground_window()
    where = f" (in primo piano: {current.title!r})" if current else ""
    raise FocusError(
        "impossibile portare la finestra del gioco in primo piano"
        f"{where}. Clicca una volta sulla finestra del gioco e riprova."
    )


def tap(
    device: WindowDevice,
    target: Target,
    *,
    kill: KillSwitch | NullSwitch | None = None,
    dry_run: bool = False,
    settle: float = 0.35,
) -> TapResult:
    """Click a client-relative target, humanised.

    `settle` is the mean pause after focus and before the press -- a person does
    not click the instant a window comes forward.
    """
    kill = kill or NullSwitch()
    kill.check("tap")

    x, y = target.sample()
    screen = device.to_screen(x, y)

    if not dry_run:
        if device.needs_focus:
            # A real mouse: steal the screen, then travel to the point. None
            # of this applies to a device that delivers events directly, and
            # pretending otherwise would only add latency and a stolen screen.
            ensure_focus(device, kill)
            # Re-resolve after focus: activating can move or resize the window.
            screen = device.to_screen(x, y)

            start = input_mod.cursor_position()
            path = humanize.bezier_path((start.x, start.y), screen)
            # Spread the travel over roughly a fifth of a second, which is
            # what a short mouse movement takes; the pause between points has
            # to be tiny.
            step_pause = min(0.012, 0.2 / max(len(path), 1))
            for px, py in path:
                kill.check("movimento")
                input_mod.move_to(px, py)
                time.sleep(step_pause)

        humanize.sleep(settle)
        kill.check("press")
        screen = device.press(x, y)

    return TapResult(
        target=target, client=(x, y), screen=screen, dry_run=dry_run
    )
