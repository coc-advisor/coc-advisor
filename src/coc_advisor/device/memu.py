"""Starting and stopping the emulator itself, not the game inside it.

The game can be restarted over ADB -- `watchdog.restart_game` does it many
times a day. MEmu cannot: when the emulator is the thing that has wedged,
ADB is exactly what stops answering, so the repair has to come from the
Windows side, through MEmu's own command line tool.

Two jobs:

* **At start-up.** The bot no longer needs the emulator to be up already.
  If nothing answers on the ADB port, MEmu is started and the run waits for
  Android to finish booting before the first screenshot.
* **At every long break.** The run already closes the game for ten to
  twenty-five minutes. Closing the whole emulator instead costs nothing --
  nothing is happening -- and it clears whatever MEmu has accumulated over
  hours of screenshots and injected touches, which is where the ADB errors
  that stop a run overnight seem to come from.

Nothing here is trusted by its exit code. `memuc stop` answered "Unknown
option 'u'" and "operation timed out" on 18/12 and had shut the emulator
down all the same, so every step is judged by whether ADB went away or came
back, never by what memuc printed.

A PC without MEmu, or with it somewhere unusual, is not an error: every
function says so and returns False, and the run carries on exactly as it
did before, against whatever is already listening.
"""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

from .adb import NO_WINDOW, AdbError, _setting

# Where MEmu's own command line tool lives, next to the adb.exe that
# `find_adb` looks for. Same drives, same folders: an install that one
# finds, the other finds too.
_MEMU_DIRS = (
    r"Program Files\Microvirt\MEmu",
    r"Program Files (x86)\Microvirt\MEmu",
    r"Program Files\Microvirt\MEmuHyperv",
    r"Microvirt\MEmu",
)
MEMUC_CANDIDATES = tuple(
    Path(f"{drive}:\\") / folder / "memuc.exe"
    for drive in "CDEFGH" for folder in _MEMU_DIRS
)

# MEmu's first instance listens on 21503, the second on 21513, and so on,
# so the port says which instance to drive.
FIRST_PORT, PORT_STEP = 21503, 10

# How long each half of a restart may take. Booting Android on a cold start
# is the slow one; on this PC it takes about 40 s, and a tired machine can
# take much longer, so the ceiling is generous. Both are checked by polling,
# so a fast PC is not made to wait.
BOOT_WAIT = 240.0
SHUTDOWN_WAIT = 90.0
POLL = 3.0
# After Android says it has booted, the home screen and the graphics stack
# still need a moment. Taking a screenshot before that returns black frames.
SETTLE_AFTER_BOOT = 12.0
# How many times to ask before deciding a quiet emulator is really off.
# Only for the first question of a run: see `android_is_up`.
FIRST_TRIES = 3


def find_memuc() -> Path | None:
    """MEmu's command line tool: the settings win, then the usual folders."""
    override = _setting("memuc")
    if override and Path(override).exists():
        return Path(override)
    for candidate in MEMUC_CANDIDATES:
        if candidate.exists():
            return candidate
    return None


def instance_index(serial: str) -> int:
    """Which MEmu instance a serial belongs to. 127.0.0.1:21513 -> 1."""
    try:
        port = int(str(serial).rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return 0
    index = (port - FIRST_PORT) // PORT_STEP
    return index if index >= 0 else 0


def _memuc(tool: Path, *args: str, timeout: float = 120.0) -> str:
    """Run memuc and hand back whatever it said, errors included.

    It is allowed to fail: see the module docstring. The caller decides by
    looking at the emulator, not at this.
    """
    try:
        done = subprocess.run(
            [str(tool), *args], capture_output=True, text=True,
            timeout=timeout, creationflags=NO_WINDOW,
        )
        return (done.stdout or "") + (done.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"{type(exc).__name__}: {exc}"


def android_is_up(adb, *, tries: int = 1, pause: float = 2.0) -> bool:
    """True when ADB answers and Android has finished booting.

    `is_connected` is not enough on its own: the port accepts a connection
    while the system is still coming up, and a screenshot taken then is
    black or fails outright.

    `tries` is for the first question of a run. The very first call to
    adb.exe has to start the ADB server, and that call can come back empty
    while it does -- measured here on 20/12 against an emulator that was up
    and well: one failure, then "1" every time after. Asked once, the bot
    decided MEmu was down and started an emulator that was already running.
    Inside `start` one try is right, because the polling loop is the retry.
    """
    for attempt in range(max(1, tries)):
        try:
            adb.ensure_connected()
            if adb.shell("getprop", "sys.boot_completed",
                         allow_fail=True).strip() == "1":
                return True
        except (AdbError, OSError):
            pass
        if attempt + 1 < tries:
            time.sleep(pause)
    return False


def is_off(adb) -> bool:
    """True when nothing is answering on the emulator's port."""
    try:
        return not adb.is_connected()
    except (AdbError, OSError):
        return True


def stop(adb, *, log=print, wait: float = SHUTDOWN_WAIT) -> bool:
    """Shut the emulator down and wait for ADB to go quiet."""
    tool = find_memuc()
    if tool is None:
        log("   memuc.exe non trovato: lascio MEmu com'e'")
        return False
    index = instance_index(adb.serial)
    log(f"   chiudo MEmu (istanza {index})")
    said = _memuc(tool, "stop", "-i", str(index)).strip()
    deadline = time.time() + wait
    while time.time() < deadline:
        if is_off(adb):
            return True
        time.sleep(POLL)
    log(f"   MEmu risponde ancora dopo {wait:.0f}s"
        + (f" (memuc: {said.splitlines()[0]})" if said else ""))
    return False


def start(adb, *, log=print, wait: float = BOOT_WAIT) -> bool:
    """Start the emulator and wait for Android to finish booting."""
    tool = find_memuc()
    if tool is None:
        log("   memuc.exe non trovato: non posso avviare MEmu")
        return False
    index = instance_index(adb.serial)
    log(f"   avvio MEmu (istanza {index})")
    said = _memuc(tool, "start", "-i", str(index)).strip()
    deadline = time.time() + wait
    while time.time() < deadline:
        if android_is_up(adb):
            waited = wait - (deadline - time.time())
            log(f"   MEmu pronto dopo {waited:.0f}s, aspetto ancora "
                f"{SETTLE_AFTER_BOOT:.0f}s che si assesti")
            time.sleep(SETTLE_AFTER_BOOT)
            return True
        time.sleep(POLL)
    log(f"   MEmu non e' partito entro {wait:.0f}s"
        + (f" (memuc: {said.splitlines()[0]})" if said else ""))
    return False


def ensure_running(adb, *, log=print) -> bool:
    """Make sure the emulator is up. True if it is, by now."""
    if android_is_up(adb, tries=FIRST_TRIES):
        return True
    log("   MEmu non risponde: lo avvio")
    return start(adb, log=log)


def restart(adb, *, log=print) -> bool:
    """Close the emulator and open it again. True if it came back.

    A stop that does not finish is not a reason to skip the start: the
    emulator may be half down, and starting it is what gets a usable one
    back. Only the final state is reported.
    """
    stop(adb, log=log)
    time.sleep(5.0)
    return start(adb, log=log)
