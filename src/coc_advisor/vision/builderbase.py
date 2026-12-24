"""Reading the Builder Base: which village we are in, and its troop bar.

The home village and the Builder Base look alike enough that a run started
in the wrong one went ahead and tried to upgrade walls there. Two things
tell them apart without ambiguity, both in the HUD, which does not move:
the Builder Base has no dark elixir, and so its gem counter sits one row
higher. Measured on real captures: gems at y=146 in the Builder Base, at
y=208 in the home village.

The attack bar is laid out on a fixed grid, so it is read by geometry
rather than by matching pictures -- there are only three cards in this
village (the Battle Machine, the Battle Copter and the Night Witch) and
what the strategy needs to know is not which card is which, but whether
the first slot holds a hero at all. Measured over four battles: the hero
slot is 110x145 px at x=109, every troop card is 110x115 at x=252 plus
126.5 px per slot. The hero's slot is 30 px taller than a troop's, and
that is the whole test.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from .resources import find_counter_orbs
from .window import close_button

# -- which village -------------------------------------------------------

HOME, BUILDER = "principale", "costruttore"
# The gem orb's row. 146 in the Builder Base, 208 at home; the gap is wide
# enough that nothing needs tuning.
GEM_Y_SPLIT = 180


def which_village(frame: np.ndarray) -> str | None:
    """Which village the HUD belongs to, or None when it cannot be told.

    None is a real answer and the common one: any dialog over the HUD --
    Start Attack, the star bonus, the shop -- hides the counters, and a
    half-read HUD is where this went wrong first. With the Star Bonus
    window open the only orb left read as dark elixir, and the Builder
    Base passed for home. So all three of gold, elixir and gems have to be
    there before an answer is given at all.
    """
    orbs = find_counter_orbs(frame)
    seen = {o.resource for o in orbs}
    if not {"gold", "elixir", "gems"} <= seen:
        return None
    if "dark_elixir" in seen:
        return HOME
    gems = [o for o in orbs if o.resource == "gems"]
    return BUILDER if min(o.y for o in gems) < GEM_Y_SPLIT else HOME


# -- the troop bar -------------------------------------------------------

BAR_BAND = (725, 900)         # where the bar lives in a 1600x900 frame
HERO_X, HERO_W, HERO_H = 109, 110, 145
TROOP_X0, TROOP_PITCH, TROOP_W, TROOP_H = 252, 126.5, 110, 115
TROOP_SLOTS = 10
# A slot is 115 px tall for a troop and 145 for a hero; the hero's own card
# grows to 162 once it is on the field. Halfway between is not a number
# that needs tuning.
HERO_MIN_H = 130
# Colour inside a card: in hand or on the field it is 79-127 of saturation,
# dead and grey it is 1-7.
ALIVE_MIN_SAT = 30
BOX_MIN_SIDE = 70
# A card is only a card where a card can be. The village's own buttons live
# in the same band -- Battle, Build, the book and the bag -- and four of
# them passed for cards until the grid was checked: measured at x=105, 267,
# 820, 1206, 1331 and 1495, while a real bar sits at 164, 307, 433, 560,
# 686 and 813. None of the buttons is within 40 px of a slot.
SLOT_TOLERANCE = 12


def slot_centres() -> list[int]:
    """Where a card's centre can be: the hero's, then each troop slot."""
    return [HERO_X + HERO_W // 2] + [
        int(TROOP_X0 + TROOP_PITCH * k) + TROOP_W // 2
        for k in range(TROOP_SLOTS)]


@dataclass(frozen=True)
class Slot:
    """One card in the bar."""

    name: str                 # hero_in_mano, troop_nightwitch
    x: int                    # centre, frame pixels
    y: int
    state: str                # IN_HAND, ON_FIELD or DEAD
    score: float
    selected: bool = False    # a hero the game has already picked up

    @property
    def hero(self) -> bool:
        return self.name.startswith("hero_")

    @property
    def alive(self) -> bool:
        """Still in the game, in hand or out on the field."""
        return self.state != DEAD


IN_HAND, ON_FIELD, DEAD = "in_mano", "sul_campo", "morta"
# A troop card wears its state as a stripe along the top: cyan while it is
# still yours to place, green once the troop is out fighting, nothing at
# all when it has died. Measured over five battle frames: in hand 105 of
# hue every time, on the field 63-70, and a card in mid-selection 96. The
# split below sits in the gap and is not a number that needs tuning.
STRIPE_ABOVE, STRIPE_BELOW = 2, 20
STRIPE_S_MIN = 70
STRIPE_MIN_PIXELS = 150
IN_HAND_MIN_HUE = 85


CARD_DIR = Path(__file__).resolve().parent / "cards_bb"
# Matching is done on grey, not colour: a card turns green while its troop
# is alive and grey when it dies, and the picture underneath does not
# change. Measured with the templates below: 1.00 on the right card in
# every battle frame, 0.42 at best on anything in a village.
CARD_MIN_SCORE = 0.75
# With both heroes ready, the card carries a green swap button until the half
# begins, over the lower part of the picture: the Copter fell to 0.74 and the
# second half was played without it (24/12). The level is down there too. So
# a hero is known by the top of its card: 0.99-1.00 in hand, button or not,
# and at most 0.87 once it is out on the field and the card has grown.
HERO_ROWS = 60
HERO_MIN_SCORE = 0.93
# When the first hero dies, the second half opens with the other one already
# picked up: white frame, card 8% bigger, and 0.72 against the plain picture.
SELECTED_SCALE = 1.08
SAME_CARD_PX = 60


@lru_cache(maxsize=1)
def _templates() -> tuple[tuple[str, np.ndarray, bool], ...]:
    """Name, picture to look for, and whether it is the picked-up version."""
    found = []
    for path in sorted(CARD_DIR.glob("*.png")):
        image = cv2.imread(str(path))
        if image is not None:
            if path.stem.startswith("hero_"):
                image = image[:HERO_ROWS]
                found.append((path.stem, cv2.resize(
                    image, None, fx=SELECTED_SCALE, fy=SELECTED_SCALE,
                    interpolation=cv2.INTER_LINEAR), True))
            found.append((path.stem, image, False))
    return tuple(found)


def read_bar(frame: np.ndarray) -> list[Slot]:
    """Every card the bar shows, left to right. Empty when there is no bar.

    Cards are matched by their picture, not cut out of the band by
    threshold: a selected card lifts out of the bar and merges with the
    grass behind it, and one frame out of four then lost half the bar.
    The grid still has the last word -- a match that is not where a slot
    is cannot be a card.
    """
    top, bottom = BAR_BAND
    band = frame[top:bottom]
    if band.size == 0:
        return []
    found: list[Slot] = []
    for name, template, selected in _templates():
        th, tw = template.shape[:2]
        if band.shape[0] < th or band.shape[1] < tw:
            continue
        hero = name.startswith("hero_")
        scores = cv2.matchTemplate(
            cv2.cvtColor(band, cv2.COLOR_BGR2GRAY),
            cv2.cvtColor(template, cv2.COLOR_BGR2GRAY), cv2.TM_CCOEFF_NORMED)
        ys, xs = np.nonzero(
            scores >= (HERO_MIN_SCORE if hero else CARD_MIN_SCORE))
        for y, x in zip(ys, xs):
            centre = int(x) + tw // 2
            if not any(abs(centre - where) <= SLOT_TOLERANCE
                       for where in slot_centres()):
                continue
            found.append(Slot(name=name, x=centre,
                              y=top + int(y) + th // 2,
                              state=IN_HAND, score=float(scores[y, x]),
                              selected=selected))
    # One card wins its slot once: keep the best match per place.
    best: dict[int, Slot] = {}
    for slot in found:
        key = min(slot_centres(), key=lambda c: abs(c - slot.x))
        if key not in best or slot.score > best[key].score:
            best[key] = slot
    out = []
    for key, slot in best.items():
        # Colour is read inside the card's own frame, never around it: a
        # quadrant centred on the match reaches out onto the grass, and a
        # dead hero's grey card came back "in hand" because of it.
        half_w, half_h = TROOP_W // 2 - 14, TROOP_H // 2 - 14
        card = frame[slot.y - half_h:slot.y + half_h,
                     key - half_w:key + half_w]
        saturation = (float(cv2.cvtColor(card, cv2.COLOR_BGR2HSV)[:, :, 1].mean())
                      if card.size else 0.0)
        if saturation < ALIVE_MIN_SAT:
            state = DEAD
        elif slot.name.startswith("hero_"):
            # The hero's card carries no stripe; it is only ever matched at
            # all while it is in hand, so colour alone settles it.
            state = IN_HAND
        else:
            state = _stripe_state(frame, key, slot.y)
        out.append(Slot(name=slot.name, x=key, y=slot.y,
                        state=state, score=slot.score,
                        selected=slot.selected))
    return sorted(out, key=lambda s: s.x)


def _stripe_state(frame: np.ndarray, x: int, y: int) -> str:
    """Read a troop card's stripe: cyan in hand, green on the field."""
    top = y - TROOP_H // 2 + STRIPE_ABOVE
    strip = frame[top:top + STRIPE_BELOW, x - 45:x + 45]
    if strip.size == 0:
        return DEAD
    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    lit = hsv[:, :, 1] > STRIPE_S_MIN
    if int(lit.sum()) < STRIPE_MIN_PIXELS:
        return DEAD
    hue = float(hsv[:, :, 0][lit].mean())
    return IN_HAND if hue >= IN_HAND_MIN_HUE else ON_FIELD


def bar_is_up(frame: np.ndarray) -> bool:
    """True when a battle bar is on screen at all.

    Counting cards anywhere on the grid is not enough: a village shows the
    book and the bag at slots six and nine, which is two cards by that
    measure. A bar always fills from the left, so the test is the left end
    -- two of the first three places taken. Measured: every battle frame
    has two, every village frame none.
    """
    first_three = set(slot_centres()[:3])
    taken = sum(1 for s in read_bar(frame)
                if any(abs(s.x - c) <= SLOT_TOLERANCE for c in first_three))
    return taken >= 2


def cards_in_hand(frame: np.ndarray) -> int:
    """How many cards are still yours to place.

    Not the same as how many are coloured: a card stays bright green for as
    long as its troop is alive out on the field, and counting those made
    the run think its long press had placed nothing, and then that the bar
    had refilled for a second half that had not started.
    """
    return sum(1 for s in read_bar(frame) if s.state == IN_HAND)


def hero_in_hand(frame: np.ndarray) -> Slot | None:
    """The hero's card, when the bar has one and it is not spent.

    Both heroes can be upgrading at once, and then the bar opens with the
    witches instead. The run must not tap an empty corner of the screen
    looking for a hero that is not there.
    """
    for slot in read_bar(frame):
        if slot.hero:
            return slot if slot.state == IN_HAND else None
    return None


# -- the end of a battle -------------------------------------------------

# The result screen's Return Home button: green, wide, and alone -- the
# troop bar is gone by then, which is what keeps the green of a live card
# from passing for it.
RESULT_BAND = (690, 830)
RESULT_X = (600, 1000)
GREEN_H = (35, 85)
GREEN_S_MIN, GREEN_V_MIN = 90, 90
# The button, not the lawn. Measured on the result screen: 200x70 of solid
# green. The village's grass fills the same band with one blob hundreds of
# pixels wide, so it fails the width test rather than the colour one.
BUTTON_W = (150, 290)
BUTTON_H = (45, 105)


def result_screen(frame: np.ndarray) -> tuple[int, int] | None:
    """Where Return Home is, when the battle is over. None while it runs.

    Two things have to hold: a button-shaped patch of green where the
    button goes, and no troop bar -- the cards turn green themselves while
    their troops are alive, and the grass of a village is green all over.
    """
    top, bottom = RESULT_BAND
    left, right = RESULT_X
    box = frame[top:bottom, left:right]
    if box.size == 0 or bar_is_up(frame):
        return None
    if close_button(frame) is not None:     # a window: green may cost gems
        return None
    hsv = cv2.cvtColor(box, cv2.COLOR_BGR2HSV)
    green = (((hsv[:, :, 0] >= GREEN_H[0]) & (hsv[:, :, 0] <= GREEN_H[1])
              & (hsv[:, :, 1] >= GREEN_S_MIN)
              & (hsv[:, :, 2] >= GREEN_V_MIN)).astype(np.uint8) * 255)
    contours, _ = cv2.findContours(green, cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if (BUTTON_W[0] <= w <= BUTTON_W[1]
                and BUTTON_H[0] <= h <= BUTTON_H[1]):
            return left + x + w // 2, top + y + h // 2
    return None


# The boat that carries you between the two villages. In the main village
# it sits at the bottom left; the ride takes a few seconds and ends in the
# Builder Base, which is what this waits for rather than a fixed delay.
# The boat does not sit at a fixed place on screen: it stands on the shore
# at the edge of the village, so where it appears depends on where the
# camera is. A run that tapped a remembered spot hit grass three times
# over. It is found by its picture instead, and when it cannot be found
# nothing is tapped.
BOAT_WAIT = 40.0
BOAT_MARK = Path(__file__).resolve().parent / "marks" / "barca.png"
BOAT_MIN_SCORE = 0.70


@lru_cache(maxsize=1)
def _boat_mark() -> np.ndarray | None:
    """Only the badge over the boat. The picture has some shore around it, and
    another scenery has another shore: 0.67 on 24/12, and no boat ride. The
    badge alone is 0.80 or more where there is one, under 0.60 elsewhere."""
    mark = cv2.imread(str(BOAT_MARK))
    return None if mark is None else mark[18:60, 26:65]


BOAT_BACK_MARK = Path(__file__).resolve().parent / "marks" / "barca-ritorno.png"


@lru_cache(maxsize=1)
def _boat_back_mark() -> np.ndarray | None:
    return cv2.imread(str(BOAT_BACK_MARK))


def find_boat_back(frame: np.ndarray) -> tuple[int, int] | None:
    """Where the boat home is in the Builder Base, or None.

    None is the ordinary answer: the boat moors in a corner of the map and
    most views do not reach it. Measured at full zoom over nine views, it
    was on screen in two of them. The caller is meant to scroll and ask
    again rather than tap at a guess.
    """
    return _find_mark(frame, _boat_back_mark())


def find_boat(frame: np.ndarray) -> tuple[int, int] | None:
    """Where the boat to the Builder Base is, or None if it is off screen."""
    return _find_mark(frame, _boat_mark())


# The Elixir Cart: the pay for the attacks lands there, 800 000 at most, and
# stays until it is collected. Its badge changes (crossed axes, or a drop of
# elixir) and so does its size with the zoom, so the picture is the body only,
# tried at several sizes; the purple inside says there is something to take.
CART_MARK = Path(__file__).resolve().parent / "marks" / "carretto.png"
CART_SCALES = tuple(s / 100 for s in range(68, 105, 4))
CART_MIN_SCORE = 0.65           # 0.78 or more when there, under 0.60 when not
CART_MIN_PURPLE = 0.04
COLLECT_BOX = (1085, 730, 1268, 790)    # left, top, right, bottom


@lru_cache(maxsize=1)
def _cart_mark() -> np.ndarray | None:
    return cv2.imread(str(CART_MARK))


def find_cart(frame: np.ndarray) -> tuple[int, int] | None:
    """Where the cart is, if it is on screen with something to collect."""
    mark = _cart_mark()
    if mark is None or frame is None:
        return None
    grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    small = cv2.cvtColor(mark, cv2.COLOR_BGR2GRAY)
    best, box = 0.0, None
    for scale in CART_SCALES:
        t = cv2.resize(small, None, fx=scale, fy=scale,
                       interpolation=cv2.INTER_AREA)
        _mn, score, _ml, (x, y) = cv2.minMaxLoc(
            cv2.matchTemplate(grey, t, cv2.TM_CCOEFF_NORMED))
        if score > best:
            best, box = score, (x, y, t.shape[1], t.shape[0])
    if best < CART_MIN_SCORE:
        return None
    x, y, w, h = box
    if _purple_share(frame[y:y + h, x:x + w]) < CART_MIN_PURPLE:
        return None
    return x + w // 2, y + h // 2


def _purple_share(crop: np.ndarray) -> float:
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    purple = ((hsv[..., 0] >= 125) & (hsv[..., 0] <= 145)
              & (hsv[..., 1] >= 110) & (hsv[..., 2] >= 120))
    return float(purple.mean())


def collect_ready(frame: np.ndarray) -> bool:
    """The cart's window is open and its Collect button is green, not grey."""
    left, top, right, bottom = COLLECT_BOX
    hsv = cv2.cvtColor(frame[top:bottom, left:right], cv2.COLOR_BGR2HSV)
    green = ((hsv[..., 0] >= GREEN_H[0]) & (hsv[..., 0] <= GREEN_H[1])
             & (hsv[..., 1] >= 110) & (hsv[..., 2] >= 110))
    return float(green.mean()) >= 0.5


def _find_mark(frame, mark) -> tuple[int, int] | None:
    if mark is None or frame is None:
        return None
    th, tw = mark.shape[:2]
    if frame.shape[0] < th or frame.shape[1] < tw:
        return None
    scores = cv2.matchTemplate(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY),
                               cv2.cvtColor(mark, cv2.COLOR_BGR2GRAY),
                               cv2.TM_CCOEFF_NORMED)
    _mn, best, _ml, where = cv2.minMaxLoc(scores)
    if best < BOAT_MIN_SCORE:
        return None
    return where[0] + tw // 2, where[1] + th // 2


# -- the hero's ability --------------------------------------------------
#
# A hero out on the field carries two bars over its card: the health bar,
# and above it a purple one that fills with time. Full, the ability is
# ready and a tap on the card sets it off.
#
# Measured over a whole attack on 20/12, from the Battle Copter: the purple
# always starts at x=118 and, charged, reaches x=205 -- a run of 87 px. It
# climbed 50 -> 85 -> 86 and then sat at 86 for twenty seconds, which is
# the ability standing ready and unused. The Battle Machine uses the same
# strip (26 px of 87, a third charged, in a capture that morning), so this
# does not care which hero is down there.
#
# The bar is also the proof that the hero IS on the field: it is not drawn
# while the card is still in hand. That matters, because tapping the card
# in hand would only select it.
ABILITY_BAND = (692, 712)
ABILITY_LEFT = 118
ABILITY_FULL = 203        # 205 measured, two px of slack
ABILITY_X = (100, 240)
PURPLE_H = (125, 160)
PURPLE_S_MIN, PURPLE_V_MIN = 100, 100
ABILITY_MIN_PX = 8        # less than this is noise, not a bar
HERO_CARD = (164, 815)    # where to tap to set it off


def ability_bar(frame: np.ndarray) -> tuple[int, int] | None:
    """The purple bar's ends, or None when the hero is not on the field."""
    top, bottom = ABILITY_BAND
    left, right = ABILITY_X
    band = frame[top:bottom, left:right]
    if band.size == 0:
        return None
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    purple = ((hsv[:, :, 0] >= PURPLE_H[0]) & (hsv[:, :, 0] <= PURPLE_H[1])
              & (hsv[:, :, 1] > PURPLE_S_MIN) & (hsv[:, :, 2] > PURPLE_V_MIN))
    best = None
    for row in range(purple.shape[0]):
        lit = np.nonzero(purple[row])[0]
        if len(lit) < ABILITY_MIN_PX:
            continue
        if best is None or len(lit) > best[2]:
            best = (left + int(lit[0]), left + int(lit[-1]), len(lit))
    if best is None:
        return None
    return best[0], best[1]


def ability_ready(frame: np.ndarray) -> bool:
    """True when the hero is out there and its ability is charged."""
    bar = ability_bar(frame)
    return bar is not None and bar[1] >= ABILITY_FULL
