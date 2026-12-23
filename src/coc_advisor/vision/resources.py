"""Identifying resource orbs, and reading the counters at the top right.

Orb colours were sampled from real captures rather than guessed. Note that
elixir and dark elixir share a hue (~145): they are told apart by how dark and
how saturated they are, not by colour.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .digits import WHITE_ON_SCENE, DigitBank

GOLD = "gold"
ELIXIR = "elixir"
DARK_ELIXIR = "dark_elixir"
GEMS = "gems"
UNKNOWN = "unknown"


def classify_orb(bgr_patch: np.ndarray) -> str:
    """Name the resource an orb stands for, from a small patch around it."""
    hsv = cv2.cvtColor(bgr_patch, cv2.COLOR_BGR2HSV)
    h, s, v = (hsv[:, :, i].ravel() for i in range(3))
    strong = s > 60
    if not strong.any():
        return UNKNOWN
    hue = float(np.median(h[strong]))
    sat = float(np.median(s[strong]))
    val = float(np.median(v[strong]))

    if 130 <= hue <= 165:
        # Same magenta family: elixir is bright, dark elixir is nearly black.
        return ELIXIR if val > 140 and sat > 120 else DARK_ELIXIR
    if 15 <= hue <= 32 and sat > 110 and val > 140:
        return GOLD
    if 33 <= hue <= 50 and sat > 80 and val > 140:
        return GEMS
    return UNKNOWN


@dataclass
class OrbHit:
    x: int
    y: int
    w: int
    h: int
    resource: str


def find_orbs(
    bgr: np.ndarray,
    min_area: int = 60,
    max_aspect_skew: float = 0.45,
    max_side: int = 56,
    min_value: int = 0,
) -> list[OrbHit]:
    """Find round, saturated resource orbs anywhere in an image.

    Used two ways: on the panel it gives one hit per row, which is how rows are
    located at all; on the village it finds the four counter orbs.
    """
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    magenta = (h > 130) & (h < 170) & (s > 60) & (v >= min_value)
    yellow = (h > 14) & (h < 50) & (s > 80) & (v > 140)
    mask = ((magenta | yellow).astype(np.uint8)) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

    count, _labels, stats, _cent = cv2.connectedComponentsWithStats(mask, 8)
    hits: list[OrbHit] = []
    for i in range(1, count):
        x, y, w, hgt, area = (int(val_) for val_ in stats[i])
        if area < min_area or w < 8 or hgt < 8:
            continue
        # An orb is a small icon. Without an upper bound the village's own
        # foliage comes through as 200-pixel blobs that pass every other test.
        if w > max_side or hgt > max_side:
            continue
        if abs(w - hgt) > max(w, hgt) * max_aspect_skew:
            continue
        patch = bgr[y:y + hgt, x:x + w]
        hits.append(OrbHit(x=x, y=y, w=w, h=hgt, resource=classify_orb(patch)))
    hits.sort(key=lambda hit: (hit.y, hit.x))
    return hits


def dominant_column(
    hits: list[OrbHit],
    tolerance: int = 8,
    min_size: int = 2,
    prefer_fullest: bool = False,
) -> list[OrbHit]:
    """Keep only the orbs that line up in a vertical column.

    Both places we look for orbs have them stacked at one x: the counters at
    the top right, and one per row down the panel. The village behind them is
    full of green and gold scenery that also passes a colour test, but it does
    not line up, so this throws it out without needing tighter colour rules.
    """
    if not hits:
        return []

    def merge_close(column: list[OrbHit]) -> list[OrbHit]:
        """Two blobs from one orb land at nearly the same y; keep the larger."""
        column = sorted(column, key=lambda h: h.y)
        out: list[OrbHit] = []
        for hit in column:
            if out and hit.y - out[-1].y < 12:
                if hit.w * hit.h > out[-1].w * out[-1].h:
                    out[-1] = hit
                continue
            out.append(hit)
        return out

    def regularity(column: list[OrbHit]) -> float:
        """0..1, how evenly spaced the column is. Scenery scores badly.

        Counting members is not enough on its own: the village has plenty of
        green and gold that lines up by accident. What it does not do is line
        up at a constant pitch, which a stack of UI rows always does.
        """
        if len(column) < 3:
            return 0.0
        gaps = np.diff([h.y for h in column]).astype(float)
        if gaps.min() <= 0:
            return 0.0
        return float(max(0.0, 1.0 - gaps.std() / gaps.mean()))

    best: list[OrbHit] = []
    best_key = (-1, -1.0, -1)
    seen: set[int] = set()
    for anchor in hits:
        if anchor.x in seen:
            continue
        seen.add(anchor.x)
        column = merge_close([h for h in hits if abs(h.x - anchor.x) <= tolerance])
        if len(column) < min_size:
            continue
        # Prefer an evenly spaced stack over a bigger ragged one: scenery can
        # out-number the UI, but it never keeps a constant pitch.
        if prefer_fullest:
            key = (len(column), anchor.x, round(regularity(column), 2))
        else:
            key = (round(regularity(column), 2), len(column), anchor.x)
        if key > best_key:
            best, best_key = column, key
    return best


@dataclass
class ResourceReading:
    resource: str
    amount: int | None
    confidence: float


# The HUD counters sit flush against the right edge, each orb capping its bar.
# Everything here is a fraction of the frame, because the desktop window runs
# at 1297x729 and the emulator at 1600x900.
COUNTER_ORDER = ("gold", "elixir", "dark_elixir", "gems")
COUNTER_STRIP = 0.085        # how far in from the right edge to look
COUNTER_TOP = 0.45           # and how far down
COUNTER_MIN_H, COUNTER_MAX_H = 0.020, 0.075     # orb height, as a fraction
# The number is this much of the width, left of the orb. 0.100 held seven
# digits and no more: a full 10 000 000 gold storage read as 0, the leading 1
# cut off. 0.125 takes eight.
COUNTER_TEXT_WIDTH = 0.125
# No storage of this account holds more. A bigger number is something drawn
# over the counter (a storage's tooltip once read as 50 000 000), and a wrong
# number is worse than none: it would be spent against.
COUNTER_CEILING = {"gold": 20_000_000, "elixir": 20_000_000}
COUNTER_RIGHT_TOLERANCE = 0.015   # how far an orb may fall short of the right margin
COUNTER_HALF_HEIGHT = 0.022


def find_counter_orbs(game_bgr: np.ndarray) -> list[OrbHit]:
    """The HUD's resource orbs, found without tripping over a full bar.

    `find_orbs` cannot be used here. An orb is the round cap at the right end
    of its bar, in the same colour as the bar's fill -- so when a resource is
    nearly full, orb and bar are one connected blob far wider than any orb,
    and the size filter throws the row away. That is not a resolution
    problem: it happens whenever a storage is close to full, which for a
    farming account is most of the time.

    The geometry says what to do. Whatever the blob's width, the orb is its
    right-most square, so the patch is taken from there and the bar is simply
    not part of it.
    """
    height, width = game_bgr.shape[:2]
    x0 = int(width * (1 - COUNTER_STRIP))
    strip = game_bgr[0:int(height * COUNTER_TOP), x0:width]
    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    magenta = (h > 130) & (h < 170) & (s > 60)
    yellow = (h > 14) & (h < 50) & (s > 80) & (v > 140)
    mask = ((magenta | yellow).astype(np.uint8)) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))

    low, high = height * COUNTER_MIN_H, height * COUNTER_MAX_H
    count, _labels, stats, _cent = cv2.connectedComponentsWithStats(mask, 8)
    hits: list[OrbHit] = []
    for i in range(1, count):
        x, y, w, hgt, _area = (int(val_) for val_ in stats[i])
        if not (low <= hgt <= high):
            continue
        side = min(w, hgt)
        orb_x = x + w - side                      # the right-most square
        patch = strip[y:y + hgt, orb_x:x + w]
        if patch.size == 0:
            continue
        hits.append(OrbHit(x=x0 + orb_x, y=y, w=side, h=hgt,
                           resource=classify_orb(patch)))
    hits.sort(key=lambda hit: hit.y)
    return hits


def read_counters(
    game_bgr: np.ndarray,
    bank: DigitBank,
    text_width: int | None = None,
    right_limit: int | None = None,
) -> list[ResourceReading]:
    """Read the gold / elixir / dark elixir / gem counters at the top right.

    The counters are found by their orbs rather than by fixed coordinates, so
    this survives a different window size without a table of magic numbers.

    `right_limit` is where the usable area ends. Pass the upgrade panel's left
    edge when it is open: the counters slide left to stay clear of it, and the
    panel's own row orbs would otherwise be mistaken for them.
    """
    h, w = game_bgr.shape[:2]
    view = game_bgr if right_limit is None else game_bgr[:, :max(1, min(right_limit, w))]
    if text_width is None:
        text_width = int(view.shape[1] * COUNTER_TEXT_WIDTH)
    half = max(10, int(h * COUNTER_HALF_HEIGHT))

    # The counters are flush against the right edge of the screen and share a
    # right margin to the pixel; nothing in the game is drawn further right.
    # So the right-most hit is always one of them, and anything whose right
    # edge falls short of it by more than a tolerance is something else -- a
    # bar end, a stray highlight, the shield-timer icon under the gems whose
    # "1H 38M" would otherwise read as a number.
    #
    # Measured over five captures at both resolutions: the four counters sit
    # within 13 px of each other, the nearest impostor 28 px away.
    hits = [o for o in find_counter_orbs(view) if o.resource != UNKNOWN]
    if not hits:
        return []
    margin = max(o.x + o.w for o in hits)
    tolerance = max(8, int(view.shape[1] * COUNTER_RIGHT_TOLERANCE))

    best: dict[str, OrbHit] = {}
    for orb in hits:
        if margin - (orb.x + orb.w) > tolerance:
            continue
        current = best.get(orb.resource)
        if current is None or orb.w * orb.h > current.w * current.h:
            best[orb.resource] = orb

    # The counters come in a fixed order down the screen, and a row that
    # breaks it is not a counter.
    #
    # The shield timer sits just under the gems, flush with the same right
    # edge, so the margin rule above lets it through whenever its icon lands
    # inside the tolerance. Once it read as a gold counter worth 8 -- its
    # "1H 11M" through a digit classifier -- while the real gold counter went
    # missing, and the giveaway was the order: gold came out *last*, below the
    # gems. Gold is never below anything.
    #
    # So each row is checked against the order gold, elixir, dark elixir,
    # gems. Anything out of place is dropped rather than reported, because a
    # wrong number is worse than a missing one: a missing one stops the run,
    # a wrong one gets spent against.
    ordered = sorted(best.values(), key=lambda o: o.y)
    ranks = {name: i for i, name in enumerate(COUNTER_ORDER)}
    kept, highest = [], -1
    for orb in ordered:
        rank = ranks.get(orb.resource)
        if rank is None or rank <= highest:
            continue
        kept.append(orb)
        highest = rank

    readings: list[ResourceReading] = []
    for orb in kept:
        cy = orb.y + orb.h // 2
        right = max(0, orb.x - 4)
        left = max(0, right - text_width)
        strip = view[max(0, cy - half):cy + half, left:right]
        if strip.size == 0:
            continue
        amount, score = bank.read_int(strip, WHITE_ON_SCENE, min_score=0.0)
        ceiling = COUNTER_CEILING.get(orb.resource)
        if amount is not None and ceiling is not None and amount > ceiling:
            amount, score = None, 0.0
        readings.append(ResourceReading(orb.resource, amount, score))
    return readings
