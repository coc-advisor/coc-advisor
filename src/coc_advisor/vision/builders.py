"""Reading the free-builder counter.

Why this is not optional: a wall upgrade is instant, but it still takes a
builder for the instant it lasts, so with every builder busy the game refuses
it. Only a Wall Ring bypasses that. Without this check the advisor happily
reports "cost 500 000, you have 2 388 767, click here" for an upgrade that
cannot happen.

The chip sits at the bottom right of the HUD and reads "N/M" -- free over
total. Unlike the resource counters there is no coloured orb to anchor on, so
this is measured from the bottom-right corner, which is what the HUD itself is
anchored to. That makes it the one place in the vision layer that leans on
fixed offsets, so everything read here is validated before it is believed:

- exactly three glyphs, because the chip is always one digit, a slash and one
  digit (the home village caps out at six builders);
- the slash is simply the middle glyph, discarded. It is *not* identified by
  shape: its ink density is 0.22 and a '1' measures 0.20-0.27, so the two
  cannot be told apart that way, and adding a '/' template to the digit bank
  would put that confusion into every cost it reads instead;
- free <= total, and total in 1..6.

Anything else returns `unknown`, which callers must treat as "do not spend".
When the upgrade panel is open the HUD slides and the chip is no longer here;
the validation is what turns that into a refusal rather than a wrong number.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .digits import MIN_GLYPH_HEIGHT_RATIO, WHITE_ON_SCENE, DigitBank, segment

# The chip is found relative to the Build button, not to the corner of the
# screen. A corner offset was tried first and does not survive the move to the
# emulator: measured from the bottom, the button's top edge sits at 0.163 of
# the height on the 1297x729 desktop window and at 0.197 on the emulator's
# 1600x900. The Android UI at 300 DPI is not a scaled copy of the Windows one,
# so no single fraction of the frame can point at the chip on both.
#
# What does hold on both is the layout: the chip sits directly above the Build
# button, left-aligned with it, and the button is the one big saturated-yellow
# block in that corner. Anchoring on it costs one extra search and removes the
# only magic numbers left in the vision layer.
BUTTON_H_MIN, BUTTON_H_MAX = 14, 34
BUTTON_S_MIN, BUTTON_V_MIN = 120, 150
BUTTON_SEARCH_TOP, BUTTON_SEARCH_LEFT = 0.60, 0.72
BUTTON_MIN_AREA = 0.002
BUTTON_MAX_AREA = 0.030
BUTTON_MIN_ASPECT, BUTTON_MAX_ASPECT = 0.75, 1.35
BUTTON_MIN_FILL = 0.55          # of the frame, to ignore small yellow trim

# The chip, as fractions of the button's own box.
CHIP_ABOVE, CHIP_BELOW = 0.45, -0.02
CHIP_FROM_LEFT, CHIP_TO_RIGHT = -0.15, 0.55

MAX_BUILDERS = 6
MIN_CONFIDENCE = 0.60


@dataclass(frozen=True)
class Builders:
    """Free and total builders, or None for each when unreadable."""

    free: int | None
    total: int | None
    confidence: float

    @property
    def known(self) -> bool:
        return self.free is not None and self.total is not None

    @property
    def any_free(self) -> bool:
        """True only when we positively read at least one free builder."""
        return self.free is not None and self.free > 0

    def describe(self) -> str:
        if not self.known:
            return "costruttori: non leggibili"
        return (
            f"costruttori liberi: {self.free}/{self.total}  "
            f"conf={self.confidence:.2f}"
        )


def find_build_button(game_bgr: np.ndarray) -> tuple[int, int, int, int] | None:
    """(x, y, w, h) of the Build button, the HUD's anchor in that corner."""
    height, width = game_bgr.shape[:2]
    y0, x0 = int(height * BUTTON_SEARCH_TOP), int(width * BUTTON_SEARCH_LEFT)
    corner = game_bgr[y0:height, x0:width]
    hsv = cv2.cvtColor(corner, cv2.COLOR_BGR2HSV)
    mask = (
        (hsv[:, :, 0] > BUTTON_H_MIN)
        & (hsv[:, :, 0] < BUTTON_H_MAX)
        & (hsv[:, :, 1] > BUTTON_S_MIN)
        & (hsv[:, :, 2] > BUTTON_V_MIN)
    ).astype(np.uint8) * 255
    # Open before closing, and keep the closing small.
    #
    # "The biggest yellow blob in that corner" is not the Build button. When a
    # building popup is open the corner also holds the gem button and the two
    # chest buttons, all the same yellow, and a 7x7 closing welds them into one
    # 343x232 region whose centre is not a button at all. Pressing that centre
    # is how this project once opened the Magic Items window, and on the
    # desktop window the same class of mistake closed the game.
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))

    count, _labels, stats, _cent = cv2.connectedComponentsWithStats(mask, 8)
    floor = height * width * BUTTON_MIN_AREA
    ceiling = height * width * BUTTON_MAX_AREA
    best = None
    for i in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[i])
        if not floor <= area <= ceiling:
            continue
        if not BUTTON_MIN_ASPECT <= w / max(h, 1) <= BUTTON_MAX_ASPECT:
            continue
        if area < w * h * BUTTON_MIN_FILL:        # a button is a solid square
            continue
        # The Build button is the one nearest the bottom-right corner.
        reach = (corner.shape[1] - (x + w)) ** 2 + (corner.shape[0] - (y + h)) ** 2
        if best is None or reach < best[0]:
            best = (reach, x, y, w, h)
    if best is None:
        return None
    _reach, x, y, w, h = best
    return x0 + x, y0 + y, w, h


def read_builders(game_bgr: np.ndarray, bank: DigitBank) -> Builders:
    """Read the builder chip. Returns unknown rather than guessing."""
    button = find_build_button(game_bgr)
    if button is None:
        return Builders(None, None, 0.0)
    bx, by, bw, bh = button
    height, width = game_bgr.shape[:2]
    chip_top = max(0, by - round(bh * CHIP_ABOVE))
    chip_bottom = max(0, by - round(bh * CHIP_BELOW))
    chip_left = max(0, bx + round(bw * CHIP_FROM_LEFT))
    chip_right = min(width, bx + round(bw * CHIP_TO_RIGHT))
    box = game_bgr[chip_top:chip_bottom, chip_left:chip_right]
    if box.size == 0:
        return Builders(None, None, 0.0)

    glyphs = segment(box, WHITE_ON_SCENE, min_area=15, min_height=6)
    if glyphs:
        # The chip's three marks are all the same height. Trim to that and the
        # chip's own border highlight -- 14x6 against glyphs of 20, and only
        # tall enough to survive on the emulator's larger HUD -- stops being a
        # fourth glyph that fails the count below.
        tallest = max(g.h for g in glyphs)
        glyphs = [g for g in glyphs if g.h >= MIN_GLYPH_HEIGHT_RATIO * tallest]
    if len(glyphs) != 3:
        return Builders(None, None, 0.0)

    free_label, free_score = bank.classify(glyphs[0])
    total_label, total_score = bank.classify(glyphs[2])
    score = min(free_score, total_score)
    if not (free_label.isdigit() and total_label.isdigit()):
        return Builders(None, None, score)
    if score < MIN_CONFIDENCE:
        return Builders(None, None, score)

    free, total = int(free_label), int(total_label)
    if not (1 <= total <= MAX_BUILDERS) or not (0 <= free <= total):
        return Builders(None, None, score)
    return Builders(free=free, total=total, confidence=score)
