"""Reading the popup that appears when a building is selected.

Selecting a wall puts a row of buttons along the bottom of the screen: Info,
"Selez. riga", "Migliora ancora", then one "Migliora" button per payment
method. For a wall there are three -- gold, elixir and a Wall Ring -- and
telling them apart matters more than anything else in this module: the ring is
a scarce magic item sitting 100 px from the gold button.

Finding the buttons
-------------------
Not by fixed coordinates: the row is centred on the screen and its width
depends on how many buttons the building offers.

The cost orb is the anchor, exactly as in `resources` and `panel`. But the
village behind the popup throws off dozens of false orbs -- foliage, torches,
loot carts -- so an orb alone is not enough. Two further constraints do the
work:

- the orb must sit on a **button face**: a wide patch of pale, desaturated
  pixels. Grass is saturated green and fails this; the beige button does not.
- gold and elixir buttons come as a **pair** at the same height, a button's
  width apart. A lone orb on a bright roof cannot fake that.

The face also gives the click target and the left edge to cut the cost text
against, which is what removes the magic strip width: read too wide and the
neighbouring button's frame is segmented as an extra digit, turning 500 000
into 5 500 000.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .digits import Binarize, DigitBank, last_run, segment
from .resources import UNKNOWN, find_orbs

# Pale button face: the beige "Migliora" buttons and the white glyphs on them.
# Grass sits at saturation 120+, so the bound does not have to be tight.
FACE_S_MAX = 100
FACE_V_MIN = 140
# A button is roughly square and about a tenth of the client wide.
FACE_MIN_SIDE = 55
FACE_MAX_SIDE = 170
# Left share of the screen kept by the village's Attack button: no popup there.
ATTACK_CORNER = 0.15
# Gold and elixir buttons sit side by side, within this much of each other.
PAIR_MAX_DY = 6
PAIR_MIN_DX = 70
PAIR_MAX_DX = 160
# No digit in this font is wider than it is tall -- the widest, '0', measures
# 11x12. The button's top highlight, on the other hand, segments as a single
# 70x11 bar, and at height 11 no height filter separates it from a digit.
# Aspect does, with room to spare.
MAX_GLYPH_ASPECT = 1.4

# Cost text on a button face needs its own binarisation, measured against two
# accounts whose villages are at different zooms:
#
# - no morphological opening. `WHITE_ON_SCENE` opens with a 2x2 kernel, which
#   is fine for the 12 px counters at the top of the screen but erases these,
#   which render at 7x9;
# - saturation capped tight. When a cost is more than you hold the game prints
#   it in *red*; a loose cap reads it and then misreads the neighbouring
#   digits, while a tight one skips it cleanly. A cost we cannot read is
#   reported as unknown, and unknown never gets spent.
POPUP_TEXT = Binarize(v_min=215, s_max=90, open_kernel=0)
# A '1' is three pixels wide here, so the default area floor of 25 drops it --
# turning 1 000 000 into 000 000, an order of magnitude cheaper. Measured.
GLYPH_MIN_AREA = 10
GLYPH_MIN_HEIGHT = 6


@dataclass(frozen=True)
class UpgradeButton:
    """One "Migliora" button: what it costs and where to click it."""

    resource: str
    cost: int | None
    confidence: float
    x: int            # face centre, client coordinates
    y: int
    width: int
    height: int
    # The exact rectangle the cost was read from, in client coordinates.
    # Kept so the labelling script can re-cut what the reader actually saw
    # instead of reconstructing it and quietly disagreeing.
    strip_box: tuple[int, int, int, int] = (0, 0, 0, 0)
    inferred: bool = False      # found as the twin of a button that did read

    @property
    def radius(self) -> int:
        """A jitter radius that cannot reach the neighbouring button.

        A quarter of the face keeps every sampled point well inside, with room
        to spare for a window that is a different size than the one measured.
        """
        return max(4, min(self.width, self.height) // 4)

    def describe(self) -> str:
        cost = f"{self.cost:,}".replace(",", " ") if self.cost is not None else "?"
        return (
            f"{self.resource:7} {cost:>11}  conf={self.confidence:.2f}  "
            f"click ({self.x},{self.y}) r={self.radius}"
        )


@dataclass(frozen=True)
class Popup:
    """The upgrade buttons found in a selection popup."""

    buttons: list[UpgradeButton]

    def by_resource(self, resource: str) -> UpgradeButton | None:
        for button in self.buttons:
            if button.resource == resource:
                return button
        return None

    @property
    def looks_like_wall(self) -> bool:
        """A wall offers gold and elixir side by side, and nothing else does.

        Every other building is paid in exactly one resource, so the *pair* is
        the identity check -- which matters because the building's name is not
        read yet.

        What this deliberately does not require is that both prices be
        legible. The game prints a cost you cannot afford in red, and red is
        skipped on purpose (see POPUP_TEXT), so demanding two readable prices
        would refuse a perfectly good gold upgrade merely because the elixir
        alternative is out of reach. One price, read confidently, is enough to
        act on; if both are read they have to agree.
        """
        gold, elixir = self.by_resource("gold"), self.by_resource("elixir")
        if gold is None or elixir is None:
            return False
        if gold.cost is not None and elixir.cost is not None:
            return gold.cost == elixir.cost
        return gold.cost is not None or elixir.cost is not None

    def describe(self) -> str:
        if not self.buttons:
            return "nessun pulsante Migliora trovato"
        return "\n".join("  " + b.describe() for b in self.buttons)


def _face_components(bgr: np.ndarray):
    """Label the pale patches that could be button faces."""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    mask = (
        (hsv[:, :, 1] < FACE_S_MAX) & (hsv[:, :, 2] > FACE_V_MIN)
    ).astype(np.uint8) * 255
    # Deliberately no morphological closing. The buttons are 14 px apart, so
    # any kernel wide enough to tidy the mask also welds the whole button row
    # into one 567x187 blob -- measured -- and then no face passes the size
    # test. Raw, the five faces come out as clean 91x90 rectangles.
    return cv2.connectedComponentsWithStats(mask, 8)


def read_popup(
    game_bgr: np.ndarray,
    bank: DigitBank,
    band_top: float = 0.68,
    band_bottom: float = 0.95,
) -> Popup:
    """Find and read the Migliora buttons of the popup, if one is open."""
    height, width = game_bgr.shape[:2]
    y0, y1 = int(height * band_top), int(height * band_bottom)
    band = game_bgr[y0:y1, :]

    count, labels, stats, _cent = _face_components(band)

    found: list[UpgradeButton] = []
    for orb in find_orbs(band, min_area=60):
        if orb.resource in (UNKNOWN, "gems", "dark_elixir"):
            continue
        ocx, ocy = orb.x + orb.w // 2, orb.y + orb.h // 2
        # The village's own Attack button sits in the bottom-left corner, and
        # its event skin (a sword in an orange flame) reads as a gold orb on
        # a button face. A building's bar is always centred, far from there.
        if ocx < width * ATTACK_CORNER:
            continue
        # Probe below the orb: that is the middle of the button, past the coin.
        probe_y = min(band.shape[0] - 1, ocy + orb.h + 8)
        label = int(labels[probe_y, ocx]) if 0 <= ocx < band.shape[1] else 0
        if label <= 0 or label >= count:
            continue
        fx, fy, fw, fh, _area = (int(v) for v in stats[label])
        if not (FACE_MIN_SIDE <= fw <= FACE_MAX_SIDE):
            continue
        if not (FACE_MIN_SIDE <= fh <= FACE_MAX_SIDE):
            continue

        # Cost text runs from the face's left edge to just before the orb.
        # Take the whole width -- a seven-digit cost needs it -- and throw the
        # button's own decoration away afterwards, by shape.
        left = fx + 4
        right = max(left + 1, orb.x - 2)
        top, bottom = max(0, ocy - 14), ocy + 14
        strip = band[top:bottom, left:right]
        cost, score = _read_cost(strip, bank)

        found.append(
            UpgradeButton(
                resource=orb.resource,
                cost=cost,
                confidence=score,
                x=fx + fw // 2,
                y=y0 + fy + fh // 2,
                width=fw,
                height=fh,
                strip_box=(left, y0 + top, right, y0 + bottom),
            )
        )

    buttons = _keep_pair(found)
    # When only one of the pair read, find the other by its face.
    #
    # On the emulator the purple elixir orb is the first thing a soft frame
    # loses, and without the orb there is no button -- though its face is as
    # plain as its gold twin's. The twin is found by shape and its price is
    # left unknown, which is the truth: the caller must get the figure from
    # somewhere else and check it against the game's own confirmation before
    # paying. Nothing here guesses a price.
    priced = [b for b in buttons if b.cost is not None]
    missing_twin = (len(priced) == 1
                    and not any(b.resource != priced[0].resource
                                for b in buttons))
    if missing_twin:
        known = priced[0]
        # Drop the unpriced look-alikes of the same resource: they are the
        # noise a soft frame leaves behind, and keeping them would let the
        # caller pick one of them as the button to press.
        buttons = [known]
        beside = pay_button_beside(game_bgr, known, band_top, band_bottom)
        if beside is not None:
            x, y = beside
            buttons.append(UpgradeButton(
                resource="elixir" if known.resource == "gold" else "gold",
                cost=None, confidence=0.0, x=x, y=y,
                width=known.width, height=known.height, inferred=True,
            ))
            buttons.sort(key=lambda b: b.x)
    return Popup(buttons=buttons)


def _read_cost(strip: np.ndarray, bank: DigitBank) -> tuple[int | None, float]:
    """Read a cost, ignoring the button furniture that segments alongside it."""
    if not strip.size:
        return None, 0.0
    glyphs = [
        g
        for g in segment(
            strip, POPUP_TEXT, min_area=GLYPH_MIN_AREA, min_height=GLYPH_MIN_HEIGHT
        )
        if g.aspect <= MAX_GLYPH_ASPECT
    ]
    glyphs = last_run(glyphs)
    if not glyphs:
        return None, 0.0
    digits, worst = [], 1.0
    for glyph in glyphs:
        label, score = bank.classify(glyph)
        digits.append(label)
        worst = min(worst, score)
    text = "".join(digits)
    return (int(text) if text.isdigit() else None), worst


def _keep_pair(buttons: list[UpgradeButton]) -> list[UpgradeButton]:
    """Keep the gold/elixir pair that sits side by side; drop stray hits.

    Without this a bright roof behind the popup can contribute a lone "gold"
    button with a nonsense cost, and the caller has no way to tell which of the
    two to trust.
    """
    golds = [b for b in buttons if b.resource == "gold"]
    elixirs = [b for b in buttons if b.resource == "elixir"]
    best: tuple[UpgradeButton, UpgradeButton] | None = None
    best_gap = None
    for gold in golds:
        for elixir in elixirs:
            dx, dy = elixir.x - gold.x, abs(elixir.y - gold.y)
            if dy > PAIR_MAX_DY or not (PAIR_MIN_DX <= dx <= PAIR_MAX_DX):
                continue
            if best_gap is None or dx < best_gap:
                best, best_gap = (gold, elixir), dx
    if best is None:
        # No pair: hand back whatever single buttons were found, so the caller
        # can report "popup unreadable" rather than "no popup".
        return sorted(buttons, key=lambda b: b.x)
    return list(best)


def pay_button_beside(game_bgr: np.ndarray, known: UpgradeButton,
                      band_top: float = 0.68, band_bottom: float = 0.95
                      ) -> tuple[int, int] | None:
    """The other pale Upgrade button in the same row as `known`.

    A wall offers three ways to pay, side by side: gold, elixir, and a wall
    ring. Only the first two sit on the popup's pale face -- the ring's button
    is blue -- so the row holds exactly two faces, and naming one names the
    other.

    This exists because the purple elixir orb is the weakest thing on the
    screen to detect. The frames come from a screen recording, and on a softer
    one the orb's colour washes into the button behind it and the reader finds
    no elixir button at all, though it is plainly there and its gold twin
    reads perfectly. The faces are large, pale and unmistakable on the same
    frames. So: find the pair by shape, tell them apart by the one orb that
    did read.

    The two costs are equal for a wall, which `Popup.wall_pair` already
    relies on, so the caller can still check the price it is about to pay --
    against the row it came from, and against the game's own confirmation.
    """
    height = game_bgr.shape[0]
    y0, y1 = int(height * band_top), int(height * band_bottom)
    band = game_bgr[y0:y1, :]
    count, _labels, stats, _cent = _face_components(band)

    faces = []
    for i in range(1, count):
        fx, fy, fw, fh, _area = (int(v) for v in stats[i])
        if not (FACE_MIN_SIDE <= fw <= FACE_MAX_SIDE):
            continue
        if not (FACE_MIN_SIDE <= fh <= FACE_MAX_SIDE):
            continue
        faces.append((fx + fw // 2, y0 + fy + fh // 2, fh))

    # Same row means the same row, to within a few pixels, and the same
    # height: the pan control sits a third of a button lower and is half as
    # tall, and a loose test lets it in as a second candidate.
    same_row = [f for f in faces
                if abs(f[1] - known.y) <= 20
                and abs(f[2] - known.height) <= known.height // 4]
    others = [f for f in same_row if abs(f[0] - known.x) > known.width // 2]
    if len(others) != 1:
        return None
    x, y, _h = others[0]
    return x, y


# Finding the pay buttons by face and colour, not by blob.
#
# `read_popup` looks for the cost orb first. That works on the crisp frames
# the desktop window gives, and badly on the emulator's, which come from an
# H.264 recording: there the purple orb is the first thing a soft frame loses,
# and the village showing through the popup throws up false orbs by the dozen
# -- one run read five buttons, all "gold", priced 2, 7 100 000 and
# 4 100 000.
#
# The faces do not wobble. The two pay buttons are the tallest pale patches in
# the band, side by side at the same height, and they came out as the same two
# rectangles on every frame tried, blurred ones included. Which is which is
# then one question with a wide answer: measured on five frames, the gold
# button holds *exactly zero* purple pixels and the elixir button 214 to 217.
# So it is a presence test, not a comparison, and there is nothing to tune.
PAY_FACE_MIN_HEIGHT_SHARE = 0.85
PAY_FACE_ASPECT_MIN, PAY_FACE_ASPECT_MAX = 0.8, 1.25
PAY_ROW_TOLERANCE = 20
ORB_FROM_RIGHT, ORB_TO_RIGHT = 55, 5
ORB_TOP, ORB_BOTTOM = 5, 45
ORB_S_MIN = 90
PURPLE_H_MIN, PURPLE_H_MAX = 125, 165
PURPLE_MIN_PIXELS = 60


PRICE_TOP, PRICE_BOTTOM = 3, 40      # strip across the top of a face
PRICE_INSET_LEFT, PRICE_INSET_RIGHT = 8, 50
PRICE_WHITE_MIN = 400
PRICE_DARK_MIN = 60


def _has_price(game_bgr: np.ndarray, face) -> bool:
    fx, fy, fw, _fh = face
    strip = game_bgr[fy + PRICE_TOP:fy + PRICE_BOTTOM,
                     fx + PRICE_INSET_LEFT:fx + fw - PRICE_INSET_RIGHT]
    if strip.size == 0:
        return False
    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    white = int(((hsv[:, :, 2] >= 215) & (hsv[:, :, 1] <= 60)).sum())
    dark = int((hsv[:, :, 2] <= 60).sum())
    return white >= PRICE_WHITE_MIN and dark >= PRICE_DARK_MIN


def find_pay_faces(game_bgr: np.ndarray, band_top: float = 0.55,
                   band_bottom: float = 0.95) -> dict[str, tuple[int, int]]:
    """Where to click to pay, by resource: {"gold": (x, y), "elixir": (x, y)}."""
    height = game_bgr.shape[0]
    y0, y1 = int(height * band_top), int(height * band_bottom)
    band = game_bgr[y0:y1, :]
    count, _labels, stats, _cent = _face_components(band)

    faces = []
    for i in range(1, count):
        fx, fy, fw, fh, _area = (int(v) for v in stats[i])
        if not (FACE_MIN_SIDE <= fw <= FACE_MAX_SIDE):
            continue
        if not (FACE_MIN_SIDE <= fh <= FACE_MAX_SIDE):
            continue
        faces.append((fx, y0 + fy, fw, fh))
    if not faces:
        return {}

    # The pay buttons are the tall ones: they carry a price banner above the
    # hammer, so they stand about half as tall again as Info or Select Row.
    #
    # They are not always on one row. A wall that is part of a row gets
    # Info, Select Row and Upgrade More on top and both pay buttons below.
    # A wall standing alone has no Select Row, and the gold button moves up
    # into the top row while elixir stays below -- so a search that kept
    # only the lowest row saw elixir alone and refused to pay in gold three
    # rounds running. Every tall face counts, wherever it sits; two faces
    # claiming the same resource still void the lot.
    #
    # Height does not tell them apart on the emulator: Info and Upgrade More
    # are as tall as the pay buttons. What only a pay button has is its
    # price, written in white with a black outline across its top. Measured
    # on five popups: pay buttons 669-801 white pixels and 155-176 dark in
    # that strip, every other face at most 198 white and 6 dark.
    row = [f for f in faces if _has_price(game_bgr, f)]

    # The pay buttons are also the same size as each other and squarish.
    # On a friend's village (17/12) a building behind the popup -- a pale
    # roof with a timer written on it, 115 x 70 -- passed the price test,
    # was read as a third "gold" button, and the clash voided both real
    # ones. So a priced face must be nearly as tall as the tallest priced
    # face, and about as wide as it is tall.
    if row:
        tallest = max(fh for _fx, _fy, _fw, fh in row)
        row = [f for f in row
               if f[3] >= tallest * PAY_FACE_MIN_HEIGHT_SHARE
               and PAY_FACE_ASPECT_MIN <= f[2] / f[3] <= PAY_FACE_ASPECT_MAX]

    found: dict[str, tuple[int, int]] = {}
    for fx, fy, fw, fh in row:
        box = game_bgr[fy + ORB_TOP:fy + ORB_BOTTOM,
                       fx + fw - ORB_FROM_RIGHT:fx + fw - ORB_TO_RIGHT]
        if box.size == 0:
            continue
        hsv = cv2.cvtColor(box, cv2.COLOR_BGR2HSV)
        saturated = hsv[:, :, 1] >= ORB_S_MIN
        hues = hsv[:, :, 0][saturated]
        if hues.size == 0:
            continue
        purple = int(((hues >= PURPLE_H_MIN) & (hues <= PURPLE_H_MAX)).sum())
        name = "elixir" if purple >= PURPLE_MIN_PIXELS else "gold"
        if name in found:          # two faces claiming the same resource
            return {}
        found[name] = (fx + fw // 2, fy + fh // 2)
    return found
