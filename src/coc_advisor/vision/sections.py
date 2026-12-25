"""The tabs at the bottom of the Build panel: which is open, what is free.

Buildings, army, equipment, pets, from the left. One not built yet shows a
padlock, so the army and the pets are found by their icon; the buildings,
where the walls are, are always the first. The open tab is lighter than the
others: 138 to 140 against 99 to 101, under its icon.

The number under an icon is there whichever tab is open: "1/1" one may be
upgraded, "0/1" one already is.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from .digits import WHITE_ON_SCENE, DigitBank, segment

MARKS = Path(__file__).resolve().parent / "marks"
PETS, LAB = "zampa", "laboratorio"  # the icons, by their file
# With the laboratory at work and the Goblin Researcher free, his face takes
# the place of the usual icon, over a "1/2" (25/12).
ALSO = {LAB: ("goblin",)}
MARK_SCORE = 0.85                   # 0.93 and up when there, 0.40 at most when not
TABS = (1165, 795, 1600, 860)       # left, top, right, bottom of the icons
FOOT = (884, 896)                   # a strip of plain tab, under the numbers
OPEN_MIN = 120                      # halfway between an open tab and a shut one
FIRST_TAB = (1205, 838)
CHIP_MIN_SCORE = 0.70


@lru_cache(maxsize=4)
def _mark(name: str) -> np.ndarray | None:
    return cv2.imread(str(MARKS / f"{name}.png"))


def _lit(frame: np.ndarray, left: int, right: int) -> bool:
    return float(frame[FOOT[0]:FOOT[1], left:right].mean()) >= OPEN_MIN


def first_is_open(frame: np.ndarray) -> bool | None:
    """Whether the panel is on the buildings. None if no tab looks open."""
    if getattr(frame, "shape", ())[:2] != (900, 1600):
        return None
    if _lit(frame, 1178, 1200):
        return True
    foot = frame[FOOT[0]:FOOT[1], 1178:1596].mean(axis=(0, 2))
    return False if (foot >= OPEN_MIN).sum() >= 60 else None


def find_tab(frame: np.ndarray, which: str) -> tuple[int, int] | None:
    """The icon's centre, or None: a padlock there, or not the panel."""
    if getattr(frame, "shape", ())[:2] != (900, 1600):
        return None
    left, top, right, bottom = TABS
    for name in (which, *ALSO.get(which, ())):
        mark = _mark(name)
        if mark is None:
            continue
        scores = cv2.matchTemplate(frame[top:bottom, left:right], mark,
                                   cv2.TM_CCOEFF_NORMED)
        _mn, best, _ml, where = cv2.minMaxLoc(scores)
        if best >= MARK_SCORE:
            high, wide = mark.shape[:2]
            return left + where[0] + wide // 2, top + where[1] + high // 2
    return None


def is_open(frame: np.ndarray, which: str) -> bool:
    tab = find_tab(frame, which)
    return tab is not None and _lit(frame, tab[0] - 30, tab[0] + 30)


def places(frame: np.ndarray, which: str, bank: DigitBank
           ) -> tuple[int, int] | None:
    """Free and total under that icon, or None if it cannot be read."""
    tab = find_tab(frame, which)
    if tab is None:
        return None
    x, y = tab
    marks = segment(frame[y + 20:y + 50, x - 34:x + 34], WHITE_ON_SCENE,
                    min_area=15, min_height=6)
    if marks:
        tallest = max(m.h for m in marks)
        marks = [m for m in marks if m.h >= 0.6 * tallest]
    if len(marks) != 3:                     # a digit, the slash, a digit
        return None
    (free, sure), (total, sure_too) = (bank.classify(marks[i]) for i in (0, 2))
    if not (free.isdigit() and total.isdigit()) \
            or min(sure, sure_too) < CHIP_MIN_SCORE or int(free) > int(total):
        return None
    return int(free), int(total)
