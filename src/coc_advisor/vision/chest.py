"""The reward chest a won battle can leave in the way.

The chest itself changes (two stars, five stars, straps or none), so it is
the kitchen around it that is matched: the pancakes, the bowl and the table
never move. Over every capture kept until 24/12 the worst of the 24 chests
scored 0.999 and the best of 2645 other screens 0.30.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import cv2

MARKS = Path(__file__).resolve().parent / "marks"
# x, y of the top left corner of each piece, at 1600x900.
PIECES = {"cassa-frittelle": (60, 500), "cassa-ciotola": (1330, 330),
          "cassa-tavolo": (330, 660)}
ENOUGH = 0.90


@lru_cache(maxsize=None)
def _mark(name: str):
    return cv2.imread(str(MARKS / f"{name}.png"), cv2.IMREAD_GRAYSCALE)


def is_chest(frame) -> bool:
    """Whether the reward chest is on screen, still waiting for its taps."""
    if frame.shape[:2] != (900, 1600):
        return False
    for name, (x, y) in PIECES.items():
        mark = _mark(name)
        if mark is None:
            return False
        height, width = mark.shape
        piece = cv2.cvtColor(frame[y:y + height, x:x + width],
                             cv2.COLOR_BGR2GRAY)
        if cv2.matchTemplate(piece, mark,
                             cv2.TM_CCOEFF_NORMED)[0, 0] < ENOUGH:
            return False
    return True
