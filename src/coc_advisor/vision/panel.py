"""Reading the "Edifici ed eroi" upgrade panel.

This panel is the best data source in the game for an advisor: it already
lists, in regular rows, everything that can be upgraded right now, with the
cost, the resource and how many of each you own. Reading it avoids having to
recognise buildings in the isometric village view, which would need a labelled
dataset and a detector.

What this module extracts today: where the panel is, where each row sits, the
resource each row is paid in, and the cost. Building identity and the level
badge are not read yet -- see the notes on PanelRow.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .digits import PANEL_TEXT, DigitBank
from .resources import UNKNOWN, OrbHit, dominant_column, find_orbs

# A row is this tall around its orb; enough for the cost text, not enough to
# reach into the neighbouring row.
ROW_HALF_HEIGHT = 16
# The cost sits immediately left of the orb.
COST_WIDTH = 176

# Where a row's resource orb sits across the panel, as a fraction of the
# panel's width, and how big it is.
#
# The column test below asks for three orbs in a line, and a panel can hold
# fewer than three rows: a village with one wall left to upgrade shows
# exactly one. The column test then finds nothing and the round reports
# "righe muro: []" with the wall in plain sight -- which is what another
# player's village did on 19/12, and what the two-hero dark elixir capture
# in captures/ref has always done.
#
# Measured over the four reference panels and that village's screen: a row's
# orb lands between 0.928 and 0.935 of the panel's width and is 14 to 19 px
# a side. The nearest thing that is not a row orb sits at 0.886 and is 8 px
# wide; every other blob that passes the colour test is at 0.63 or further
# left. The band below holds every real orb and nothing else, and the size
# floor throws out the 0.886 sliver on its own as well.
ROW_ORB_LEFT, ROW_ORB_RIGHT = 0.90, 0.96
ROW_ORB_MIN_W, ROW_ORB_MIN_H = 12, 10
ROW_ORB_MAX_ROWS = 2
ROW_ORB_SAME_ROW = 12        # two blobs this close in y are one orb


@dataclass
class PanelRow:
    """One upgradeable entry in the panel."""

    y: int                       # orb centre, in panel coordinates
    resource: str
    cost: int | None
    confidence: float
    icon: np.ndarray = field(repr=False)       # crop, for identifying the building later
    name_strip: np.ndarray = field(repr=False)  # crop, for reading the name later
    # Where the cost text was cut from, in panel coordinates. Kept so the
    # labelling script can re-cut exactly the strip the reader saw.
    cost_left: int = 0
    cost_right: int = 0

    def describe(self) -> str:
        cost = f"{self.cost:,}".replace(",", " ") if self.cost is not None else "?"
        return f"y={self.y:4d}  {self.resource:12} {cost:>12}  conf={self.confidence:.2f}"


def find_panel(game_bgr: np.ndarray, min_width: int = 200) -> int | None:
    """Return the panel's left edge in game coordinates, or None if closed.

    The panel is an opaque band pasted over the village, so its left edge is a
    large, sustained jump in column brightness. Requiring the band to be wide
    enough stops a bright building edge from passing as a panel.
    """
    height, width = game_bgr.shape[:2]
    column_mean = game_bgr.mean(axis=(0, 2))
    search_from = int(width * 0.55)
    deltas = np.abs(np.diff(column_mean))

    best_x, best_delta = None, 0.0
    for x in range(search_from, width - min_width):
        if deltas[x] > best_delta:
            best_delta, best_x = float(deltas[x]), x + 1
    if best_x is None or best_delta < 25:
        return None
    return best_x


def short_list_rows(candidates: list[OrbHit], panel_width: int) -> list[OrbHit]:
    """The orbs of a panel too short for the column test, found by position.

    Only consulted when the column test comes back empty, so a panel with a
    proper list is read exactly as it was before. Nothing is returned when
    more than two orbs qualify: three in a line is what the column test
    already handles, and three it has rejected are not a list we have
    understood, so we say nothing rather than guess at one.
    """
    if panel_width <= 0:
        return []
    keep = [o for o in candidates
            if ROW_ORB_LEFT <= o.x / panel_width <= ROW_ORB_RIGHT
            and o.w >= ROW_ORB_MIN_W and o.h >= ROW_ORB_MIN_H]
    # One orb can come back as two blobs; keep the larger, as the column
    # test does, or a single row would read as two.
    merged: list[OrbHit] = []
    for hit in sorted(keep, key=lambda o: o.y):
        if merged and hit.y - merged[-1].y < ROW_ORB_SAME_ROW:
            if hit.w * hit.h > merged[-1].w * merged[-1].h:
                merged[-1] = hit
            continue
        merged.append(hit)
    if not merged or len(merged) > ROW_ORB_MAX_ROWS:
        return []
    return merged


def read_rows(
    game_bgr: np.ndarray,
    bank: DigitBank,
    panel_x: int | None = None,
    min_score: float = 0.6,
) -> tuple[int | None, list[PanelRow]]:
    """Find the panel and read every visible row.

    Rows are located by their resource orb rather than by a fixed pitch: rows
    carrying a description are about 35 px taller than plain ones, so counting
    in fixed steps drifts after the first of them.
    """
    if panel_x is None:
        panel_x = find_panel(game_bgr)
    if panel_x is None:
        return None, []

    panel = game_bgr[:, panel_x:]
    candidates = [o for o in find_orbs(panel, min_area=60) if o.resource != UNKNOWN]
    orbs = dominant_column(candidates, tolerance=6, min_size=3)
    if not orbs:
        orbs = short_list_rows(candidates, panel.shape[1])

    rows: list[PanelRow] = []
    for orb in orbs:
        cy = orb.y + orb.h // 2
        top = max(0, cy - ROW_HALF_HEIGHT)
        bottom = min(panel.shape[0], cy + ROW_HALF_HEIGHT)
        right = max(0, orb.x - 4)
        left = max(0, right - COST_WIDTH)
        cost_strip = panel[top:bottom, left:right]
        cost, score = (None, 0.0)
        if cost_strip.size:
            cost, score = bank.read_int(cost_strip, PANEL_TEXT, min_score=min_score)

        # The icon sits at the row's left edge, a little above the orb; the
        # name runs between them. Both are kept as crops so the next step can
        # learn to identify buildings without re-capturing anything.
        icon = panel[max(0, cy - 34):cy + 14, 4:66]
        name_strip = panel[max(0, cy - 36):cy - 6, 66:right]

        rows.append(
            PanelRow(
                y=cy,
                resource=orb.resource,
                cost=cost,
                confidence=score,
                icon=icon,
                name_strip=name_strip,
                cost_left=left,
                cost_right=right,
            )
        )
    return panel_x, rows
