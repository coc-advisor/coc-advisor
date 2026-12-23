"""What an attack brings in, hour by hour, read back from the logs.

The user leaves the bot on for ten hours and wants to know when the villages
are fullest. The tally only has the day's sums, but the log has had a line
with the time and the gain for every attack since the first day.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parents[2] / "stato"
STAMP = re.compile(r"(\d\d):\d\d:\d\d  ")
STARTED = "log anche su "                # the first thing a run writes
GAIN = re.compile(r"   (gold|elixir): [\d ]+ -> [\d ]+ \(([+-]\d+)\)")


@dataclass(frozen=True)
class Hour:
    hour: int
    attacks: int
    gold: int | None
    elixir: int | None


def _runs(text: str) -> list[list[dict]]:
    """The attacks of each run in one log: hours since its first midnight."""
    runs: list[list[dict]] = [[]]
    days, last = 0, None
    for line in text.splitlines():
        stamp = STAMP.match(line)
        if stamp is None:
            continue
        hour, said = int(stamp[1]), line[stamp.end():]
        if said.startswith(STARTED):
            runs.append([])
            days, last = 0, None
        if last is not None and hour < last:
            days += 1                    # the run went past midnight
        last = hour
        gain = GAIN.match(said)
        if gain is None:
            continue
        name, amount = gain[1], max(0, int(gain[2]))    # as the tally does
        run = runs[-1]
        # Gold is written first, elixir right after: one attack.
        if name == "gold" or not run or "elixir" in run[-1]:
            run.append({"at": days * 24 + hour})
        run[-1][name] = amount
    return runs


def _by_hour(attacks: list[dict]) -> list[Hour]:
    hours: dict[int, list[dict]] = {}
    for attack in attacks:
        hours.setdefault(attack["at"], []).append(attack)

    def mean(some, name):
        values = [a[name] for a in some if name in a]
        return round(sum(values) / len(values)) if values else None

    return [Hour(at, len(some), mean(some, "gold"), mean(some, "elixir"))
            for at, some in sorted(hours.items())]


_read: dict[Path, tuple] = {}            # log -> (size and time, its runs)


def _logs(folder: Path) -> list[tuple[float, list[list[dict]]]]:
    found = []
    for path in sorted(Path(folder).glob("log-*.txt")):
        try:
            info = path.stat()
            mark = (info.st_size, info.st_mtime_ns)
            if _read.get(path, (None,))[0] != mark:
                _read[path] = (mark, _runs(
                    path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
        found.append((info.st_mtime, _read[path][1]))
    return found


def last_run(folder: Path | None = None) -> list[Hour]:
    """Since the bot was last started. Hours go past 24 after midnight."""
    logs = _logs(folder or LOG_DIR)
    return _by_hour(max(logs, key=lambda log: log[0])[1][-1]) if logs else []


def every_day(folder: Path | None = None) -> list[Hour]:
    """All the days on file put together: 19 is every seven in the evening."""
    return _by_hour([{**attack, "at": attack["at"] % 24}
                     for _when, runs in _logs(folder or LOG_DIR)
                     for run in runs for attack in run])
