"""Keeping Windows awake while the bot plays.

On 17/12 the laptop went into standby at 21:43, twenty-five minutes after
the last touch of mouse or keyboard: the bot's taps go to the emulator over
ADB, and Windows does not count them as activity. The game sat frozen for a
quarter of an hour and Supercell's servers dropped it ("Anyone there?").

SetThreadExecutionState with ES_SYSTEM_REQUIRED is the request a video
player makes: no idle sleep while it holds. On its own it was not enough: on
22/12, on mains power, the screen timed out at 18:59 and the laptop went into
modern standby with the request granted, freezing a battle for 48 minutes.
It does not happen every time: the day before, 150 minutes with the screen
off went by without a freeze.
On these machines standby starts when the screen goes off, so the screen is
kept on too (ES_DISPLAY_REQUIRED). Closing the lid still sleeps it. With ES_CONTINUOUS it lasts
until the thread changes it or the process ends, so a bot that is stopped or
killed gives the PC back its usual behaviour without doing anything.
"""
from __future__ import annotations

import sys

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def keep_awake() -> bool:
    """Ask Windows not to sleep while this process runs. True if granted."""
    if sys.platform != "win32":
        return False
    import ctypes
    previous = ctypes.windll.kernel32.SetThreadExecutionState(
        ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
    return previous != 0


def let_sleep() -> None:
    """Drop the request (also happens by itself when the process ends)."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
