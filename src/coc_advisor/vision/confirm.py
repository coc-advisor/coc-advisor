"""The game's own confirmation dialog.

Pressing "Migliora" does not spend anything. The game answers with a modal --
*Vuoi portare "Muro" al livello 12?* -- carrying a green **Conferma** button
with the price on it. Nothing leaves your account until that is pressed.

This is a gift, and it is treated as one: the price printed on the green
button is read and must match the price the caller already approved. If the
dialog says something else, the run stops with the dialog still open, which
costs nothing and leaves the decision with a person.

Finding the button is the same trick used for the Migliora buttons, inverted.
There the face was pale and the scenery saturated; here the button is strongly
saturated green while the modal behind it is flat brown. Grass is green too,
which is why the dialog itself has to be confirmed first: a modal covers most
of the screen with large, flat, desaturated panels, and that is tested before
any green is believed.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .digits import DigitBank
from .popup import _read_cost

# The green of the Conferma button. Village grass sits in the same hue range,
# which is why this is only ever applied once a modal is confirmed present.
GREEN_H_MIN, GREEN_H_MAX = 35, 80
GREEN_S_MIN = 80
GREEN_V_MIN = 120
# Measured at 204x87 on a 1297x729 client; the bounds allow for other sizes.
BTN_MIN_W, BTN_MAX_W = 120, 340
BTN_MIN_H, BTN_MAX_H = 50, 150

# A modal dims and covers the view. Its panels are large, flat and dull, quite
# unlike the village, so the share of such pixels separates the two cleanly.
# Measured: with these bounds an open dialog covers 0.45 of the frame, while
# the busiest non-dialog screen seen -- the upgrade panel over a village --
# reaches 0.17. The threshold sits halfway between, so neither side is close.
MODAL_S_MAX = 60
MODAL_V_MIN, MODAL_V_MAX = 40, 255
MODAL_MIN_SHARE = 0.30


@dataclass(frozen=True)
class ConfirmDialog:
    """The green Conferma button of an open confirmation modal."""

    cost: int | None
    confidence: float
    x: int
    y: int
    width: int
    height: int

    @property
    def radius(self) -> int:
        return max(4, min(self.width, self.height) // 4)

    def describe(self) -> str:
        cost = f"{self.cost:,}".replace(",", " ") if self.cost is not None else "?"
        return (
            f"Conferma {cost}  conf={self.confidence:.2f}  "
            f"click ({self.x},{self.y}) r={self.radius}"
        )


def modal_is_open(game_bgr: np.ndarray) -> bool:
    """True when a large flat dialog covers the view."""
    hsv = cv2.cvtColor(game_bgr, cv2.COLOR_BGR2HSV)
    flat = (
        (hsv[:, :, 1] < MODAL_S_MAX)
        & (hsv[:, :, 2] > MODAL_V_MIN)
        & (hsv[:, :, 2] < MODAL_V_MAX)
    )
    return float(flat.mean()) >= MODAL_MIN_SHARE


def read_confirm(game_bgr: np.ndarray, bank: DigitBank) -> ConfirmDialog | None:
    """Find the Conferma button and read its price, or None if no dialog."""
    if not modal_is_open(game_bgr):
        return None

    hsv = cv2.cvtColor(game_bgr, cv2.COLOR_BGR2HSV)
    mask = (
        (hsv[:, :, 0] > GREEN_H_MIN)
        & (hsv[:, :, 0] < GREEN_H_MAX)
        & (hsv[:, :, 1] > GREEN_S_MIN)
        & (hsv[:, :, 2] > GREEN_V_MIN)
    ).astype(np.uint8) * 255

    count, _labels, stats, _cent = cv2.connectedComponentsWithStats(mask, 8)

    # Size and shape are not enough to pick the button out. The dialog also
    # shows the wall standing on a lawn, and a slice of that lawn passes every
    # geometric test there is. What the lawn does not have is a price written
    # on it, so each candidate is read and the one that yields a number wins.
    # If none does, the dialog is reported unreadable and nothing is pressed.
    best: ConfirmDialog | None = None
    fallback: ConfirmDialog | None = None
    for i in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[i])
        if not (BTN_MIN_W <= w <= BTN_MAX_W and BTN_MIN_H <= h <= BTN_MAX_H):
            continue
        # A filled button, not a ring of foliage.
        if area < w * h * 0.5:
            continue
        strip = game_bgr[y + h // 2 - 4:y + h - 6, x + 8:x + w - 48]
        cost, score = _read_cost(strip, bank)
        found = ConfirmDialog(
            cost=cost, confidence=score, x=x + w // 2, y=y + h // 2,
            width=w, height=h,
        )
        if cost is not None and (best is None or score > best.confidence):
            best = found
        elif best is None and (fallback is None or area > fallback.width * fallback.height):
            fallback = found
    return best or fallback
