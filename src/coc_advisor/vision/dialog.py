"""The game's grey system dialogs: "Connection lost" and "Anyone there?".

Both are the same Android-style box -- flat grey, white title, one cyan
button -- in the same place on a 1600 x 900 screen. Only the button's word
tells them apart, and its width is enough: "RELOAD" is about 90 pixels,
"RELOAD GAME" about 170.

    Connection lost / Another device is connecting to this Village / RELOAD
    Anyone there? / You have been disconnected due to inactivity / RELOAD GAME
"""
from __future__ import annotations

import cv2
import numpy as np

OTHER_DEVICE = "altro dispositivo"
INACTIVITY = "inattivita'"

BOX = (320, 315, 1280, 590)          # x0, y0, x1, y1, inside the grey box
GREY_MIN, GREY_MAX, GREY_SPREAD = 55, 85, 6
GREY_SHARE_MIN = 0.70                # measured 0.8 and more on the dialog
BUTTON_BAND = (330, 525, 800, 570)   # where the cyan word sits
CYAN_H = (80, 100)
CYAN_MIN_PIXELS = 300
SHORT_WORD_MAX = 130                 # RELOAD ~ 92 px, RELOAD GAME ~ 172 px


def system_dialog(frame) -> str | None:
    """OTHER_DEVICE, INACTIVITY, or None when no such dialog is up."""
    height, width = frame.shape[:2]
    if (width, height) != (1600, 900):
        return None
    x0, y0, x1, y1 = BOX
    box = frame[y0:y1, x0:x1].astype(np.int16)
    spread = box.max(axis=2) - box.min(axis=2)
    level = box.mean(axis=2)
    grey = (spread <= GREY_SPREAD) & (level >= GREY_MIN) & (level <= GREY_MAX)
    if grey.mean() < GREY_SHARE_MIN:
        return None

    bx0, by0, bx1, by1 = BUTTON_BAND
    hsv = cv2.cvtColor(frame[by0:by1, bx0:bx1], cv2.COLOR_BGR2HSV)
    cyan = ((hsv[:, :, 0] >= CYAN_H[0]) & (hsv[:, :, 0] <= CYAN_H[1])
            & (hsv[:, :, 1] >= 60) & (hsv[:, :, 2] >= 150))
    if int(cyan.sum()) < CYAN_MIN_PIXELS:
        return None
    columns = np.where(cyan.any(axis=0))[0]
    span = int(columns.max() - columns.min())
    return OTHER_DEVICE if span <= SHORT_WORD_MAX else INACTIVITY
