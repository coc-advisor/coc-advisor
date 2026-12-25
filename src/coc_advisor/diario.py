"""A day-by-day tally, kept on disk so the launcher can show it.

Small on purpose: a dict of days, each a dict of counters. The runner adds
to it as it goes and the launcher reads it; neither holds it open, so a
crash in one cannot leave the other with half a file.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from datetime import date
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parent.parent.parent / "stato" / "diario.json"

MURI = "muri"
ATTACCHI = "attacchi"           # both villages together
ATTACCHI_COSTRUTTORE = "attacchi_costruttore"   # the Builder Base's share
SCARTATI = "villaggi_scartati"
ORO = "oro_guadagnato"
ELISIR = "elisir_guadagnato"
NERO = "elisir_nero_guadagnato"
SPESO = "risorse_spese"
NERO_SPESO = "elisir_nero_speso"    # pets and laboratory: nothing spends yet
RECUPERI = "recuperi"
RIAVVII = "riavvii"
# Seconds the bot was at work. Not a tile like the others: shown as a time,
# and kept out of ORDER so the runner's "oggi:" lines stay as they were.
TEMPO = "secondi_di_gioco"

LABELS = {
    MURI: "muri migliorati",
    ATTACCHI: "attacchi fatti",
    ATTACCHI_COSTRUTTORE: "di cui nel villaggio secondario",
    SCARTATI: "villaggi scartati",
    ORO: "oro guadagnato",
    ELISIR: "elisir guadagnato",
    NERO: "elisir nero guadagnato",
    SPESO: "risorse spese nei muri",
    NERO_SPESO: "elisir nero speso",
    RECUPERI: "recuperi del cane da guardia",
    RIAVVII: "riavvii del gioco",
}
ORDER = (MURI, ATTACCHI, ATTACCHI_COSTRUTTORE, SCARTATI, ORO, ELISIR, NERO,
         SPESO, NERO_SPESO, RECUPERI, RIAVVII)


def _today() -> str:
    return date.today().isoformat()


def load(path: Path | None = None) -> dict:
    path = Path(path or DEFAULT_PATH)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        # A half-written or hand-edited file is not worth crashing a run
        # over; the tally is a convenience, not a record of account.
        return {}


# Windows refuses to replace a file that another process has open, and the
# launcher reads this one every few seconds. On 17/12 the two met: the
# replace failed with "Accesso negato" and the run stopped dead after a good
# attack. So the replace is retried, and if it still cannot be done the count
# is let go -- a counter is never worth stopping the bot for.
REPLACE_TRIES = 20
REPLACE_WAIT = 0.1


def add(counter: str, amount: int = 1, *, path: Path | None = None) -> bool:
    """Add to today's tally, writing the whole file in one move.

    True if it was written. False if the file could not be replaced, in
    which case nothing is raised: the run goes on without that count.
    """
    path = Path(path or DEFAULT_PATH)
    data = load(path)
    day = data.setdefault(_today(), {})
    day[counter] = int(day.get(counter, 0)) + int(amount)
    return _write(path, data)


def _write(path: Path, data: dict) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=str(path.parent), suffix=".json")
    except OSError:
        return False
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False, indent=1, sort_keys=True)
        for attempt in range(REPLACE_TRIES):
            try:
                os.replace(temporary, path)
                return True
            except PermissionError:
                if attempt == REPLACE_TRIES - 1:
                    return False
                time.sleep(REPLACE_WAIT)
        return False
    except OSError:
        return False
    finally:
        if os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def home_attacks(counts: dict) -> int:
    """The attacks made in the main village: all but the Builder Base's."""
    return max(0, int(counts.get(ATTACCHI, 0))
               - int(counts.get(ATTACCHI_COSTRUTTORE, 0)))


# What the log says when an attack in the Builder Base is over.
BUILDER_DONE = re.compile(r"attacco finito: \d+ streghe|attacco chiuso con la "
                          r"resa|attacco finito senza resa")


def builder_attacks_in(log_text: str) -> int:
    """Builder Base attacks in one day's log, up to midnight.

    A run that goes past midnight keeps writing in the same file: the clock
    jumping back to 00 is where the day ends.
    """
    found, last = 0, ""
    for line in log_text.splitlines():
        stamp = line[:8]
        if re.fullmatch(r"\d\d:\d\d:\d\d", stamp):
            if last[:2] == "23" and stamp[:2] == "00":
                break
            last = stamp
        found += bool(BUILDER_DONE.search(line))
    return found


def recover_builder_attacks(path: Path | None = None) -> None:
    """Fill in the Builder Base's share for days counted before it existed."""
    path = Path(path or DEFAULT_PATH)
    data = load(path)
    changed = False
    for day, counts in data.items():
        log_file = path.parent / f"log-{day}.txt"
        if ATTACCHI_COSTRUTTORE in counts or not log_file.exists():
            continue
        found = builder_attacks_in(
            log_file.read_text(encoding="utf-8", errors="replace"))
        if found:
            counts[ATTACCHI_COSTRUTTORE] = min(found,
                                               int(counts.get(ATTACCHI, 0)))
            changed = True
    if changed:
        _write(path, data)


def skipped_in(log_text: str) -> int:
    """Villages left behind in one day's log, up to midnight.

    Another loot after a Next: the same one again means it did nothing.
    """
    found, last, loot, pressed = 0, "", None, False
    for line in log_text.splitlines():
        stamp = line[:8]
        if re.fullmatch(r"\d\d:\d\d:\d\d", stamp):
            if last[:2] == "23" and stamp[:2] == "00":
                break
            last = stamp
        if "premo Next" in line:
            pressed = True
        elif " bottino: " in line:
            seen = line.split(" bottino: ", 1)[1].strip()
            found += pressed and seen != loot
            loot, pressed = seen, False
    return found


def recover_skipped(path: Path | None = None) -> None:
    """Put right the days on which hardly any skipped village was counted.

    Until 25/12 only a search that broke off was. The log has them all.
    """
    path = Path(path or DEFAULT_PATH)
    data = load(path)
    changed = False
    for day, counts in data.items():
        log_file = path.parent / f"log-{day}.txt"
        if not log_file.exists():
            continue
        found = skipped_in(
            log_file.read_text(encoding="utf-8", errors="replace"))
        if found > int(counts.get(SCARTATI, 0)):
            counts[SCARTATI] = found
            changed = True
    if changed:
        _write(path, data)


def today(path: Path | None = None) -> dict:
    return load(path).get(_today(), {})


def describe_today(path: Path | None = None) -> list[tuple[str, str]]:
    """Label and value pairs, in a fixed order, ready to print or display."""
    day = today(path)
    rows = []
    for key in ORDER:
        value = int(day.get(key, 0))
        rows.append((LABELS[key], f"{value:,}".replace(",", " ")))
    return rows


def days(path: Path | None = None) -> list[tuple[str, dict]]:
    """Every day on file, newest first."""
    return sorted(load(path).items(), reverse=True)


def duration(seconds: int | float | None) -> str:
    """3h 05m, 12m, or a dash when there is nothing to show."""
    if not seconds:
        return "\u2014"
    minutes = int(seconds) // 60
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02}m" if hours else f"{minutes}m"


RATE_MIN_SECONDS = 20 * 60    # less play than this and the rate is noise


def per_hour(count: int | float, seconds: int | float | None) -> str | None:
    """Walls (or anything) per hour of play: "14", "2,5"; None if too little."""
    if not seconds or seconds < RATE_MIN_SECONDS:
        return None
    rate = count * 3600 / seconds
    return f"{rate:.0f}" if rate >= 10 else f"{rate:.1f}".replace(".", ",")


class WorkClock:
    """Adds the time the bot is at work to today's tally, a piece at a time.

    `tick()` books what has passed since the last tick; `skip()` drops it,
    for time that is not work (the automatic breaks, with the game shut).
    Booked often, so a run killed from the launcher loses a few minutes at
    most.
    """

    def __init__(self, path: Path | None = None, now=None) -> None:
        import time as _time
        self._now = now or _time.monotonic
        self._path = path
        self._mark = self._now()

    def tick(self) -> int:
        now = self._now()
        seconds = int(now - self._mark)
        if seconds > 0:
            add(TEMPO, seconds, path=self._path)
            self._mark += seconds
        return seconds

    def skip(self) -> None:
        self._mark = self._now()
