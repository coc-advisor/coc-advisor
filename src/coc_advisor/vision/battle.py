"""Reading the attack screen: the loot on offer and the troops to spend.

Two things have to be read before an attack is worth starting.

**The loot**, top left, under "Available Loot". Note which way round it is:
here the orb is on the left and the number to its right, the mirror of the
HUD counters, so `read_counters` cannot be pointed at it.

**The troop bar**, along the bottom. What matters is how many slots are
filled, not what is in them: the plan is to drop everything in a corner, and
sorting dragons from heroes from spells would be work spent on a distinction
the plan does not make.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .digits import GOLD_ON_SCENE, LOOT_WHITES, DigitBank
from .resources import UNKNOWN, find_orbs
from .window import close_button

# The loot panel, as fractions of the frame: it sits under the enemy's name.
LOOT_BOX = (0.0, 0.085, 0.19, 0.30)        # left, top, right, bottom
LOOT_ORB_MIN_AREA = 200
LOOT_BRIGHT = 150              # for the second look, on purple scenery
LOOT_TEXT_WIDTH = 0.12
LOOT_HALF_HEIGHT = 0.021
# The three orbs hang off the same left margin -- measured at x = 40, 40 and
# 42 -- while the stray blob that the gold digits throw sits at 92. Anchoring
# on the left edge here is the mirror of anchoring on the right edge for the
# HUD, and it works for the same reason: the game lines them up and nothing
# else in the box does.
LOOT_LEFT_TOLERANCE = 0.012
LOOT_ORDER = ("gold", "elixir", "dark_elixir")
# Below this, say nothing rather than say something wrong. On one frame the
# reader turned 872 832 into 3 and 451 932 into 4 519 327, and reading three
# times did not help because the mistake was in the frame, not in the luck.
# What did separate them was the score: those two came back at 0.55 and 0.35
# while every correct reading measured sat between 0.77 and 0.83.
LOOT_MIN_SCORE = 0.70

# The 2x Loot Bonus (the "Battle Bake" cupcake) rewrites this panel: a
# "Loot Available 2x:" heading pushes the orbs down, the figures turn from
# white to yellow, and each line ends with a cupcake and a yellow "2x".
# That "2x" is the dangerous part. It is the same yellow as the digits, it
# sits at the end of the line, and read_int keeps the LAST run of glyphs --
# so a wider strip reads "2" with a high score instead of the loot, which
# is worse than reading nothing. The cupcake stands between the number and
# the "2x", and it follows the number rather than sitting at a fixed x, so
# it is found by its picture and the strip is cut where it begins.
# The cupcake is read in two steps, because its background is the enemy's
# village and that changes every search. Measured over four villages, the
# best of the three lines scored 0.80 to 1.00 while single lines fell to
# 0.55 -- one village was decorated in yellow eggs. So the screen is judged
# on its best line, and once the bonus is known to be up the lines are cut
# at a far lower bar. Deciding per line would have missed the cut and read
# the "2x"; deciding per screen cannot.
CAKE_MARK = Path(__file__).resolve().parent / "marks" / "bonus-2x.png"
CAKE_SCREEN_SCORE = 0.75     # the best line says whether the bonus is up
CAKE_LINE_SCORE = 0.50       # then each line is cut at this
CAKE_GAP = 4                 # px of air left between the digits and the cake
_cake_template: np.ndarray | None = None


def _cake() -> np.ndarray | None:
    global _cake_template
    if _cake_template is None:
        img = cv2.imread(str(CAKE_MARK), cv2.IMREAD_GRAYSCALE)
        _cake_template = img if img is not None else np.zeros((0, 0), np.uint8)
    return _cake_template if _cake_template.size else None


def _cake_match(strip: np.ndarray) -> tuple[float, int]:
    """Best score for the cupcake in this strip, and where it sits."""
    cake = _cake()
    if cake is None or strip.size == 0:
        return (-1.0, 0)
    if strip.shape[0] < cake.shape[0] or strip.shape[1] < cake.shape[1]:
        return (-1.0, 0)
    grey = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY)
    score = cv2.matchTemplate(grey, cake, cv2.TM_CCOEFF_NORMED)
    _mn, mx, _ml, loc = cv2.minMaxLoc(score)
    return (float(mx), int(loc[0]))

# The troop bar.
BAR_TOP = 0.80
CARD_S_MIN, CARD_V_MIN = 70, 110
CARD_MIN_SIDE, CARD_MAX_SIDE = 60, 200
# Every real card measured 144 to 151 px tall, on every capture. A gaudy
# village -- one decorated in rainbow stripes -- threw an extra 92x86 blob
# into the bar at x=69, ahead of the first real slot, and only the height
# told them apart.
CARD_MIN_HEIGHT = 120
CARD_MIN_AREA = 4000


@dataclass(frozen=True)
class Loot:
    gold: int | None
    elixir: int | None
    dark_elixir: int | None
    # True when the 2x Loot Bonus cupcake is on the lines: the figures are
    # what the village holds, and the battle pays twice that.
    doubled: bool = False

    def worth_attacking(self, min_gold: int, min_elixir: int) -> bool:
        """Either pile on its own is reason enough."""
        return ((self.gold is not None and self.gold >= min_gold)
                or (self.elixir is not None and self.elixir >= min_elixir))

    def describe(self) -> str:
        def one(name: str, value: int | None) -> str:
            return f"{name}={value:,}".replace(",", " ") if value is not None else f"{name}=?"
        line = "  ".join((one("oro", self.gold), one("elisir", self.elixir),
                          one("nero", self.dark_elixir)))
        return line + "   (bonus 2x attivo)" if self.doubled else line


def _loot_column(hits, tolerance: int):
    """The orbs that share a left edge with most of the others.

    Anchoring on the left-most orb was enough until a village decorated in
    rainbow stripes put a false gold orb at x=0. The margin moved to 0, the
    three real orbs at 40, 40 and 42 all fell outside the tolerance, and the
    script decided it was not on the attack screen at all -- with a full
    army and a village holding 665 283 gold in front of it. The real orbs
    are a column of three; an impostor stands alone.
    """
    best: list = []
    best_kinds = 0
    for anchor in hits:
        group = [o for o in hits if abs(o.x - anchor.x) <= tolerance]
        kinds = len({o.resource for o in group})
        if kinds > best_kinds or (kinds == best_kinds and len(group) > len(best)):
            best, best_kinds = group, kinds
    return best


def _loot_hits(box: np.ndarray, width: int):
    """The column of loot orbs in the panel, whatever the scenery behind it.

    On 22/12 a village stood on purple rock: two thirds of the panel passed
    for elixir, the orbs melted into it and the attack screen was "not
    there". The rock is dark (50 to 105) and the gold and elixir orbs are
    not (254), so when fewer than two kinds turn up it is worth a second
    look at the bright parts only. Never the first look: the dark elixir
    orb is dark too, and would be lost on every ordinary village.
    """
    tolerance = max(6, int(width * LOOT_LEFT_TOLERANCE))
    column: list = []
    for min_value in (0, LOOT_BRIGHT):
        hits = [o for o in find_orbs(box, min_area=LOOT_ORB_MIN_AREA,
                                     min_value=min_value)
                if o.resource != UNKNOWN]
        found = _loot_column(hits, tolerance)
        if len({o.resource for o in found}) >= 2:
            return found
        column = column or found
    return column


def loot_orbs(frame: np.ndarray) -> int:
    """How many loot orbs are on the left, whatever their digits say.

    Which screen we are on is a question about furniture, not about numbers.
    Tying it to a readable gold figure broke a run the moment the reader
    gained the right to answer "I don't know": the attack screen was right
    there, orbs and troop bar and all, and the script declared it had not
    appeared.
    """
    height, width = frame.shape[:2]
    left, top = int(width * LOOT_BOX[0]), int(height * LOOT_BOX[1])
    right, bottom = int(width * LOOT_BOX[2]), int(height * LOOT_BOX[3])
    box = frame[top:bottom, left:right]
    if box.size == 0:
        return 0
    return len({o.resource for o in _loot_hits(box, width)})


def _vote(strip: np.ndarray, bank: DigitBank, rules,
          from_left: bool = True) -> int | None:
    """What most of the rules read. A tie says nothing rather than guess."""
    seen: list[int] = []
    for how in rules:
        amount, score = bank.read_int(strip, how, min_score=0.0,
                                      from_left=from_left)
        if amount is not None and score >= LOOT_MIN_SCORE:
            seen.append(amount)
    if not seen:
        return None
    ranked = sorted(set(seen), key=seen.count, reverse=True)
    if len(ranked) > 1 and seen.count(ranked[0]) == seen.count(ranked[1]):
        return None
    return ranked[0]


def read_loot(frame: np.ndarray, bank: DigitBank) -> Loot:
    """What this village is holding, read beside its orbs."""
    height, width = frame.shape[:2]
    left, top = int(width * LOOT_BOX[0]), int(height * LOOT_BOX[1])
    right, bottom = int(width * LOOT_BOX[2]), int(height * LOOT_BOX[3])
    box = frame[top:bottom, left:right]
    if box.size == 0:
        return Loot(None, None, None)

    column = _loot_hits(box, width)
    if not column:
        return Loot(None, None, None)

    best: dict[str, object] = {}
    for orb in sorted(column, key=lambda o: o.y):
        best.setdefault(orb.resource, orb)

    # Same order rule as the HUD: gold, elixir, dark elixir, top to bottom.
    ranks = {name: i for i, name in enumerate(LOOT_ORDER)}
    found: dict[str, int | None] = {}
    strips: dict[str, np.ndarray] = {}
    highest = -1
    half = max(10, int(height * LOOT_HALF_HEIGHT))
    text_width = int(width * LOOT_TEXT_WIDTH)
    for orb in sorted(best.values(), key=lambda o: o.y):
        rank = ranks.get(orb.resource)
        if rank is None or rank <= highest:
            continue
        highest = rank
        cy = top + orb.y + orb.h // 2
        x0 = left + orb.x + orb.w + 6
        strip = frame[max(0, cy - half):cy + half, x0:x0 + text_width]
        if strip.size == 0:
            continue
        strips[orb.resource] = strip

    # One verdict for the whole screen, then one cut per line.
    doubled = (max((_cake_match(st)[0] for st in strips.values()),
                   default=-1.0) >= CAKE_SCREEN_SCORE)
    for name, strip in strips.items():
        if doubled:
            score, at = _cake_match(strip)
            if score < CAKE_LINE_SCORE:
                # The cupcake hides in this line's scenery. Reading on would
                # risk taking the yellow "2x" past it for the loot, and a
                # confident wrong number is worse than none.
                found[name] = None
                continue
            strip = strip[:, :max(1, at - CAKE_GAP)]
        # With the bonus up the line already ends at the cupcake, so there is
        # no scenery on the right to mistake for a number.
        found[name] = (_vote(strip, bank, (GOLD_ON_SCENE,), from_left=False)
                       if doubled else _vote(strip, bank, LOOT_WHITES))
    return Loot(found.get("gold"), found.get("elixir"),
                found.get("dark_elixir"), doubled=doubled)


# The orange "Next" button. It is there only while the search countdown
# runs: once the battle has begun it is gone, while the loot and the troop
# bar stay. Measured: 1.00 on six search screens, 0.28 at most elsewhere.
NEXT_MARK = Path(__file__).resolve().parent / "marks" / "next.png"
NEXT_AREA = (1320, 575, 1600, 705)          # left, top, right, bottom
NEXT_MIN_SCORE = 0.60


def next_visible(frame: np.ndarray) -> bool:
    """True while another opponent can still be asked for."""
    mark = cv2.imread(str(NEXT_MARK))
    if mark is None:
        return True                 # no template: behave as before it existed
    left, top, right, bottom = NEXT_AREA
    area = frame[top:bottom, left:right]
    if area.shape[0] < mark.shape[0] or area.shape[1] < mark.shape[1]:
        return False
    score = cv2.matchTemplate(area, mark, cv2.TM_CCOEFF_NORMED)
    return float(score.max()) >= NEXT_MIN_SCORE


def troop_slots(frame: np.ndarray) -> list[tuple[int, int]]:
    """Centres of the filled slots in the troop bar, left to right.

    No morphology. The cards sit about 19 px apart and any closing kernel
    wide enough to tidy their edges welds the row into one 996-px blob --
    measured -- after which nothing passes the size test. Raw, the eight
    filled slots come out as eight clean cards and the empty ones, which are
    dark and dashed, do not come out at all.
    """
    height, width = frame.shape[:2]
    y0 = int(height * BAR_TOP)
    band = frame[y0:height, :]
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    mask = ((hsv[:, :, 1] >= CARD_S_MIN)
            & (hsv[:, :, 2] >= CARD_V_MIN)).astype(np.uint8) * 255

    count, _labels, stats, _cent = cv2.connectedComponentsWithStats(mask, 8)
    cards = []
    for i in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[i])
        if not (CARD_MIN_SIDE <= w <= CARD_MAX_SIDE):
            continue
        if h < CARD_MIN_HEIGHT or area < CARD_MIN_AREA:
            continue
        cards.append((x + w // 2, y0 + y + h // 2))
    cards.sort()
    return cards


# The end-of-battle screen, found by its one green button.
#
# Pressing a remembered position instead cost a run: the test for "the battle
# is over" was the absence of loot and of troop cards, and that is also true
# for a moment during the closing animation, before the button exists. The
# tap went into the animation and the script then waited ninety seconds for a
# village that was never coming. Finding the button is the difference between
# knowing the screen is ready and hoping it is.
# Dead centre only. Widened to a third of the screen this also found
# something green at x=629 on the village -- harmless where it is called, but
# a detector that fires on the wrong screen is one wrong call away from a
# blind tap. The button sits at 801 of 1600; nothing else does.
HOME_BAND = (0.40, 0.75, 0.60, 0.95)        # left, top, right, bottom
HOME_H_MIN, HOME_H_MAX = 35, 85
HOME_S_MIN, HOME_V_MIN = 90, 120
HOME_MIN_AREA = 3000
# A button is a solid rectangle; foliage is not. Measured: the real button
# fills 0.77 of its box, the two green patches on the village 0.37 and 0.44.
# Position alone did not separate them -- one of the patches sits dead centre
# where the button does.
HOME_MIN_FILL = 0.60
HOME_MIN_ASPECT = 1.6


def find_return_home(frame: np.ndarray) -> tuple[int, int] | None:
    """Centre of the green "Return Home" button, if the screen is showing it.

    Never on a window with a red X: green there can be a purchase.
    """
    if close_button(frame) is not None:
        return None
    height, width = frame.shape[:2]
    left, top = int(width * HOME_BAND[0]), int(height * HOME_BAND[1])
    right, bottom = int(width * HOME_BAND[2]), int(height * HOME_BAND[3])
    band = frame[top:bottom, left:right]
    if band.size == 0:
        return None
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    mask = ((hsv[:, :, 0] >= HOME_H_MIN) & (hsv[:, :, 0] <= HOME_H_MAX)
            & (hsv[:, :, 1] >= HOME_S_MIN)
            & (hsv[:, :, 2] >= HOME_V_MIN)).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))

    count, _labels, stats, _cent = cv2.connectedComponentsWithStats(mask, 8)
    best = None
    for i in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[i])
        if area < HOME_MIN_AREA or w < h * HOME_MIN_ASPECT:
            continue
        if area / float(w * h) < HOME_MIN_FILL:
            continue
        if best is None or area > best[0]:
            best = (area, left + x + w // 2, top + y + h // 2)
    return (best[1], best[2]) if best else None


# The event menu: "Pick a Reward!", three cards, during the battle.
#
# At certain times of year the game interrupts an attack at damage
# milestones and asks which of three rewards to take. The battle carries on
# behind it, dimmed, which is why neither `read_loot` nor `troop_slots` sees
# anything while it is up: both read the dimmed furniture and find nothing.
# That absence is a hint, not a test, because the end-of-battle screen looks
# the same to both.
#
# What is unmistakable is the banner: a red bar 748 px wide, nearly half the
# screen, across the top. The only other red of that kind is the End Battle
# button, 182 px wide, and nothing else comes close. The three cards are then
# found underneath and inside the banner's span -- which matters, because a
# fourth bright column at x=1470 turns up out in the scenery and would
# otherwise pass for a card.
BANNER_H_LOW, BANNER_H_HIGH = 8, 172        # red wraps around the hue circle
BANNER_S_MIN, BANNER_V_MIN = 140, 90
BANNER_MIN_WIDTH = 0.35                     # of the frame
BANNER_MIN_ASPECT = 4.0
BANNER_MAX_BOTTOM = 0.35                    # of the frame
CARD_BAND = (0.30, 0.73)                    # top and bottom, of the frame
CARD_COLUMN_BRIGHT = 150
CARD_MIN_COLUMN_HITS = 8
CARD_GROUP_GAP = 40
CARD_MIN_GROUP_WIDTH = 40
CARD_EXPECTED = 3


# Which of the three cards to take. The first is the event's own currency,
# and on 16/12 it read "Full!" (1000/1000) -- worth nothing -- while the
# middle one held the loot: 329 864 gold in one battle, 152 775 elixir in
# the next. The bot is there for resources, so it takes the middle one.
REWARD_PICK = 1


def find_event_menu(frame: np.ndarray, pick: int = REWARD_PICK
                    ) -> tuple[int, int] | None:
    """Centre of the reward card to take, when the event menu is up.

    Returns None whenever the banner is missing or the three cards are not
    under it, so the caller can poll with it and act only on a hit.
    """
    height, width = frame.shape[:2]
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    hue = hsv[:, :, 0]
    red = (((hue <= BANNER_H_LOW) | (hue >= BANNER_H_HIGH))
           & (hsv[:, :, 1] >= BANNER_S_MIN)
           & (hsv[:, :, 2] >= BANNER_V_MIN)).astype(np.uint8) * 255
    red = cv2.morphologyEx(red, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))

    count, _labels, stats, _cent = cv2.connectedComponentsWithStats(red, 8)
    banner = None
    for i in range(1, count):
        x, y, w, h, _area = (int(v) for v in stats[i])
        if w < width * BANNER_MIN_WIDTH or w < h * BANNER_MIN_ASPECT:
            continue
        if y + h > height * BANNER_MAX_BOTTOM:
            continue
        if banner is None or w > banner[2]:
            banner = (x, y, w, h)
    if banner is None:
        return None

    top = int(height * CARD_BAND[0])
    bottom = int(height * CARD_BAND[1])
    grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)[top:bottom, :]
    hits = (grey > CARD_COLUMN_BRIGHT).sum(axis=0)
    columns = np.where(hits >= CARD_MIN_COLUMN_HITS)[0]
    if columns.size == 0:
        return None

    groups: list[tuple[int, int]] = []
    start = previous = int(columns[0])
    for x in columns[1:]:
        x = int(x)
        if x - previous > CARD_GROUP_GAP:
            groups.append((start, previous))
            start = x
        previous = x
    groups.append((start, previous))

    # Keep a group when its centre falls under the banner, not its edges:
    # the cards are wider than the banner and overhang it at both ends, so
    # testing the edges threw away the outer two and kept only the middle.
    # The scenery's column at x=1470 is well outside either way.
    bx, _by, bw, _bh = banner
    inside = [(a, b) for a, b in groups
              if b - a >= CARD_MIN_GROUP_WIDTH and bx <= (a + b) // 2 <= bx + bw]
    if len(inside) != CARD_EXPECTED:
        return None

    first_left, first_right = inside[pick]
    rows = np.where((grey[:, first_left:first_right] > CARD_COLUMN_BRIGHT)
                    .sum(axis=1) > 0)[0]
    if rows.size == 0:
        return None
    centre_y = top + int((rows[0] + rows[-1]) // 2)
    return ((first_left + first_right) // 2, centre_y)


# In the last minute a green "1x" button comes up at the right, always in the
# same place. A tap turns it into "4x" and the battle runs out four times as
# fast (seen on 22/12: 27 s left, over in six). A second tap would slow it
# down again, so the figure on it is read, not just the green.
SPEED_MARK = Path(__file__).resolve().parent / "marks" / "velocita-1x.png"
SPEED_BUTTON = (1535, 513)
SPEED_BOX = (1488, 466, 1584, 556)          # x0, y0, x1, y1
SPEED_SCORE = 0.80          # only the figure: 0.99 on "1x", 0.60 on "4x"
_speed_template: np.ndarray | None = None


def speed_score(frame: np.ndarray) -> float:
    """How much the button's place looks like "1x"."""
    global _speed_template
    if _speed_template is None:
        _speed_template = cv2.imread(str(SPEED_MARK))
    height, width = frame.shape[:2]
    if _speed_template is None or (width, height) != (1600, 900):
        return -1.0
    x0, y0, x1, y1 = SPEED_BOX
    match = cv2.matchTemplate(frame[y0:y1, x0:x1], _speed_template,
                              cv2.TM_CCOEFF_NORMED)
    return float(match.max())


def find_speed_1x(frame: np.ndarray) -> tuple[int, int] | None:
    """Where to tap to speed the battle up, or None: absent, or already 4x."""
    return SPEED_BUTTON if speed_score(frame) >= SPEED_SCORE else None
