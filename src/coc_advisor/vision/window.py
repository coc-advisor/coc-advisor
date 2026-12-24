"""The red X that closes one of the game's windows.

On 23/12 the bot was paused with the Alchemist's window open. On resuming
it took "Upgrade", and then "Confirm", for Return Home: both are green, at
the bottom and in the middle, and 500 gems went. Those windows, like the
Treasury and the Trader, carry a red X at the top right; the end of a
battle, the reward chest and the star bonus never do. So with an X on
screen no green button is a way home, and the X itself is.

Told by its shape and its white middle, not by its words, so it holds in
any language. Over 769 captures it was there on every such window and on no
battle result.
"""
from __future__ import annotations

import cv2
import numpy as np

# left, top, right, bottom at 1600x900. The Build panel's own X is further
# right, and has its own handling.
AREA = (1150, 20, 1500, 260)
SIDE = (45, 85)
MIN_FILL = 0.85         # a square, not a flag: real ones 0.91 to 0.95
MIN_WHITE = 0.80        # the middle of the cross: real ones 0.94 and up


def close_button(frame) -> tuple[int, int] | None:
    """Centre of the red X of an open window, or None."""
    if frame is None or frame.shape[:2] != (900, 1600):
        return None
    left, top, right, bottom = AREA
    box = frame[top:bottom, left:right]
    blue, green, red = (box[:, :, i].astype(np.int16) for i in range(3))
    mask = ((red > 150) & (red - green > 90) & (red - blue > 80))
    mask = cv2.morphologyEx(mask.astype(np.uint8) * 255, cv2.MORPH_CLOSE,
                            np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if not (SIDE[0] <= w <= SIDE[1] and SIDE[0] <= h <= SIDE[1]):
            continue
        if cv2.contourArea(cv2.convexHull(contour)) < MIN_FILL * w * h:
            continue
        cx, cy = x + w // 2, y + h // 2
        middle = box[cy - 6:cy + 6, cx - 6:cx + 6]
        if (middle.min(axis=2) > 200).mean() >= MIN_WHITE:
            return left + cx, top + cy
    return None
