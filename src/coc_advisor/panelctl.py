"""Driving the "Edifici ed eroi" panel: open it, scroll it, close it.

`vision/panel.py` reads the panel; this moves it. The two are kept apart
because reading is pure and testable on a saved PNG, while this half can only
be exercised against a running game.

The panel is worth driving because of a shortcut the game gives us: clicking a
wall row makes the game pick an upgradeable wall and jump the camera to it.
That removes the one genuinely hard problem in the village view -- finding a
wall among isometric sprites, where the clickable tile sits well below the
sprite's roof and the offset grows with zoom. A panel row is a flat rectangle
in a list, and `read_rows` already finds rows exactly, by their resource orb.
"""

from __future__ import annotations

from collections import Counter
import random
from dataclasses import dataclass

import cv2
import numpy as np

from . import actions, humanize
from .device import input as input_mod
from .device.game import WindowDevice
from .humanize import Target
from .safety import KillSwitch, NullSwitch
from .vision.builders import find_build_button
from .vision.confirm import modal_is_open
from .vision.digits import DigitBank
from .vision.panel import PanelRow, find_panel, read_rows
from .vision.popup import read_popup

# Where things were measured. Offsets below are relative to this, so they
# carry over to the emulator, which runs at 1600x900.
REF_WIDTH, REF_HEIGHT = 1297, 729

# The "Costruisci" button, from the bottom-right corner of the client area.
BUILD_FROM_RIGHT = 71
BUILD_FROM_BOTTOM = 66
BUILD_RADIUS = 18

# Where to put the pointer to scroll the list: inside the panel, vertically
# centred. Far enough from the left edge to be over rows, not the border.
SCROLL_INSET = 150
SCROLL_CLICKS = -3
# A downward scroll drags from low on the list to high up it.
DRAG_START, DRAG_END = 0.76, 0.30


def build_button(device, frame: np.ndarray | None = None) -> Target:
    """The Costruisci button.

    Found in the frame when one is given, because the button is a large block
    of saturated yellow and nothing else in that corner is. That beats any
    offset: the Android HUD is not the Windows HUD scaled, and the estimate
    below lands about 18 px off on the emulator.

    Without a frame the proportional guess is returned, which is close enough
    to be worth having but should not be relied on where a frame is at hand.
    """
    if frame is not None:
        found = find_build_button(frame)
        if found is not None:
            bx, by, bw, bh = found
            return Target(bx + bw // 2, by + bh // 2, max(10, min(bw, bh) // 4))
    width, height = device.size
    return Target(
        round(width * (1 - BUILD_FROM_RIGHT / REF_WIDTH)),
        round(height * (1 - BUILD_FROM_BOTTOM / REF_HEIGHT)),
        max(BUILD_RADIUS, round(BUILD_RADIUS * width / REF_WIDTH)),
    )


# The "Costruisci" button is the plainest evidence that we are looking at the
# ordinary village HUD. Measured over its box: 0.64 in the village and with a
# building popup open, 0.07 behind the build panel, 0.00 behind a modal.
HUD_BOX = (122, 110, 20, 22)     # left, top, right, bottom -- from the corner
HUD_H_MIN, HUD_H_MAX = 12, 35
HUD_S_MIN, HUD_V_MIN = 110, 140
HUD_MIN_SHARE = 0.35


def hud_visible(frame: np.ndarray) -> bool:
    """True when the Costruisci button is on screen, uncovered."""
    h, w = frame.shape[:2]
    left, top, right, bottom = HUD_BOX
    box = frame[h - top:h - bottom, w - left:w - right]
    if box.size == 0:
        return False
    hsv = cv2.cvtColor(box, cv2.COLOR_BGR2HSV)
    gold = (
        (hsv[:, :, 0] > HUD_H_MIN)
        & (hsv[:, :, 0] < HUD_H_MAX)
        & (hsv[:, :, 1] > HUD_S_MIN)
        & (hsv[:, :, 2] > HUD_V_MIN)
    )
    return float(gold.mean()) >= HUD_MIN_SHARE


@dataclass(frozen=True)
class Screen:
    """What is on screen right now, as far as this code can tell.

    These are four independent observations, not four exclusive states: the
    panel and a building popup are routinely open together, which is exactly
    what clicking a row produces.

    What matters to the search is `known`. Anything that shows none of these
    four signs stops the run, because the alternative is clicking blind in a
    state we have never seen -- and placing a new building, one such state,
    can spend resources.
    """

    panel_x: int | None
    popup_buttons: int
    modal: bool
    hud: bool

    @property
    def name(self) -> str:
        parts = []
        if self.modal:
            parts.append("finestra di conferma")
        if self.panel_x is not None:
            parts.append("pannello")
        if self.popup_buttons:
            parts.append("popup di edificio")
        if not parts:
            parts.append("villaggio" if self.hud else "sconosciuto")
        return " + ".join(parts)

    @property
    def known(self) -> bool:
        return (
            self.modal
            or self.popup_buttons > 0
            or self.panel_x is not None
            or self.hud
        )


def look(frame: np.ndarray, bank: DigitBank) -> Screen:
    """Observe the current screen."""
    return Screen(
        panel_x=find_panel(frame),
        popup_buttons=len(read_popup(frame, bank).buttons),
        modal=modal_is_open(frame),
        hud=hud_visible(frame),
    )


def open_panel(
    device: WindowDevice,
    bank: DigitBank,
    *,
    kill: KillSwitch | NullSwitch | None = None,
    settle: float = 1.4,
) -> tuple[int | None, np.ndarray]:
    """Press "Costruisci" and return the panel's left edge, with the frame."""
    kill = kill or NullSwitch()
    before = device.screenshot()
    actions.tap(device, build_button(device, before), kill=kill)
    kill.sleep(humanize.delay(settle))
    frame = device.screenshot()
    return find_panel(frame), frame


def scroll_panel(
    device: WindowDevice,
    panel_x: int,
    *,
    steps: int = 1,
    kill: KillSwitch | NullSwitch | None = None,
    settle: float = 0.8,
) -> np.ndarray:
    """Wheel the list down by `steps` notches and return the new frame."""
    kill = kill or NullSwitch()
    width, height = device.size
    inset = round(SCROLL_INSET * width / REF_WIDTH)
    x = panel_x + inset
    drag = getattr(device, "drag", None)

    if drag is None:
        # A mouse wheel. The game is a touch application and may ignore it
        # entirely -- which is one reason the emulator transport exists.
        actions.ensure_focus(device, kill)
        sx, sy = device.to_screen(x, height // 2)
        for _ in range(max(1, steps)):
            kill.check("scroll")
            input_mod.scroll(sx, sy, SCROLL_CLICKS)
            kill.sleep(humanize.delay(0.25))
    else:
        # A drag, which is the gesture the list actually listens for. Start
        # low and finish high to move the list downwards.
        start_y = round(height * DRAG_START)
        end_y = round(height * DRAG_END)
        for _ in range(max(1, steps)):
            kill.check("scroll")
            drag(x, start_y, x + random.randint(-4, 4), end_y)
            kill.sleep(humanize.delay(0.45))

    kill.sleep(humanize.delay(settle))
    return device.screenshot()


def panel_is_open(frame: np.ndarray, bank: DigitBank, min_rows: int = 2) -> int | None:
    """The panel's left edge, but only if it really is the panel.

    `find_panel` looks for a bright vertical edge, and the Google Play Games
    window chrome can produce one. Requiring the band to actually contain
    rows makes the test mean what its name says. Used before anything is
    clicked on the strength of "the panel is open".
    """
    panel_x = find_panel(frame)
    if panel_x is None:
        return None
    if close_cross_shows(frame):
        return panel_x
    _panel_x, rows = read_rows(frame, bank, panel_x=panel_x)
    return panel_x if len(rows) >= min_rows else None


# The panel's red close cross, top right. Rows alone are not enough proof:
# filtered to dark elixir the panel held two heroes, fewer than the row
# reader needs, and the panel was taken for shut -- at start-up and then on
# every round, while the watchdog tapped at the village. Measured: 259-269
# red pixels on every open panel, 0-6 on every other screen.
CROSS_HALF = 14
CROSS_MIN_RED = 200


def close_cross_shows(frame: np.ndarray) -> bool:
    x, y = PANEL_CLOSE
    patch = frame[max(0, y - CROSS_HALF):y + CROSS_HALF,
                  max(0, x - CROSS_HALF):x + CROSS_HALF]
    if patch.size == 0:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    red = (((hsv[:, :, 0] <= 8) | (hsv[:, :, 0] >= 172))
           & (hsv[:, :, 1] >= 130) & (hsv[:, :, 2] >= 120))
    return int(red.sum()) >= CROSS_MIN_RED


def row_key(row: PanelRow) -> tuple[str, int | None]:
    """Identify a row across scrolling.

    `y` moves as the list scrolls, so it cannot be the identity; resource and
    cost together are stable. They are not unique, though -- a panel really
    does list two different buildings at "elixir 1 000 000" -- so callers
    count occurrences rather than treating the key as one row. See
    `untried_rows`.
    """
    return (row.resource, row.cost)


def untried_rows(
    rows: list[PanelRow], tried: Counter, pay: str
) -> list[PanelRow]:
    """Rows not yet tried, the ones paid in our resource first.

    Two rows can share a key, so a key tried once does not rule out its
    duplicate: the nth row with a key is offered once the key has been tried
    fewer than n times. Getting this wrong would silently skip a wall that
    happened to cost the same as something already tried.

    A wall can be paid either way once its popup is open, so an elixir row is
    still worth trying -- just after the gold ones, since the panel lists a
    wall under the resource you would normally use for it.
    """
    seen: Counter = Counter()
    fresh = []
    for row in rows:
        if row.cost is None:
            continue
        key = row_key(row)
        seen[key] += 1
        if seen[key] > tried[key]:
            fresh.append(row)
    fresh.sort(key=lambda r: (r.resource != pay, -(r.cost or 0)))
    return fresh


def rows_fingerprint(rows: list[PanelRow]) -> tuple[tuple[str, int | None], ...]:
    """What the visible window of the list looks like, to detect the bottom."""
    return tuple(row_key(r) for r in rows)


def row_target(panel_x: int, row: PanelRow) -> Target:
    """Where to click a row: on its cost text, well inside the row's band."""
    x = panel_x + max(row.cost_left, row.cost_right - 90)
    return Target(x, row.y, 12)


def close_panel(
    device: WindowDevice,
    *,
    kill: KillSwitch | NullSwitch | None = None,
    settle: float = 1.2,
) -> np.ndarray:
    """Close the panel by pressing "Costruisci" again.

    An earlier version aimed at the panel's X, at a fixed offset from the
    top-right corner of the client area. That is a bad place to click blind:
    if what `find_panel` saw was not the game's panel but the Google Play
    Games chrome, the same point is the button that closes the game window --
    which is very probably what happened the first time this ran.

    "Costruisci" is the one button whose position has been verified against
    the running game, and pressing it again toggles the panel shut. Nothing
    here clicks anywhere else on faith.
    """
    kill = kill or NullSwitch()
    actions.tap(device, build_button(device, device.screenshot()), kill=kill)
    kill.sleep(humanize.delay(settle))
    return device.screenshot()


def goto_scroll(
    device: WindowDevice,
    bank: DigitBank,
    step: int,
    *,
    kill: KillSwitch | NullSwitch | None = None,
) -> tuple[int | None, list[PanelRow], np.ndarray]:
    """Put the list at scroll position `step`, from a known starting point.

    Clicking a row disturbs the panel -- it may close, and reopening it starts
    the list at the top again -- so the position is rebuilt from scratch each
    time rather than tracked. Closing first makes the starting point the same
    whatever state the panel was left in.
    """
    kill = kill or NullSwitch()
    frame = device.screenshot()
    if find_panel(frame) is not None:
        frame = close_panel(device, kill=kill)
        if find_panel(frame) is not None:
            # Toggling did not shut it. Rather than hunt for another way out,
            # work from where we are: reopening would only compound a state we
            # have already misread.
            panel_x, rows = read_rows(frame, bank)
            return panel_x, rows, frame
    panel_x, frame = open_panel(device, bank, kill=kill)
    if panel_x is None:
        return None, [], frame
    if step:
        frame = scroll_panel(device, panel_x, steps=step, kill=kill)
        panel_x = find_panel(frame)
        if panel_x is None:
            return None, [], frame
    panel_x, rows = read_rows(frame, bank, panel_x=panel_x)
    return panel_x, rows, frame


# A wall row carries no build time, and that is how we know it.
#
# Every other upgrade in the list shows a duration above its price -- "1H 30M",
# "4H", "12H". Walls finish the instant they are paid for, so the game prints
# nothing there. The gap is the signal, and unlike a word on a button it reads
# the same in every language: REKTBOT matches a picture of the English word
# "Wall" and its README has to tell people to switch the game to English.
#
# The box sits above the price and inside the panel's right edge, where the
# duration would be. Light text on the row's brown means a duration; an empty
# box means the row is instant, which in this list means a wall.
# The test is on white text, not on brightness: the row's own background is a
# light brown that any "is it bright here" rule counts as writing. Measured on
# a list of eight rows, three of them walls: the walls score exactly zero white
# pixels and every other row at least 132. The threshold below sits in that
# gap and is not a number that needs tuning.
DURATION_ABOVE, DURATION_BELOW = 34, 12
DURATION_FROM_RIGHT, DURATION_TO_RIGHT = 170, 34
DURATION_V_MIN, DURATION_S_MAX = 200, 60
DURATION_MIN_PIXELS = 40


def row_is_instant(frame: np.ndarray, panel_x: int, row: "PanelRow") -> bool:
    """True when the row shows no build time, which marks a wall."""
    height, width = frame.shape[:2]
    right = width
    top = max(0, row.y - DURATION_ABOVE)
    bottom = min(height, row.y - DURATION_BELOW)
    left = max(panel_x, right - DURATION_FROM_RIGHT)
    box = frame[top:bottom, left:max(left, right - DURATION_TO_RIGHT)]
    if box.size == 0:
        return False
    hsv = cv2.cvtColor(box, cv2.COLOR_BGR2HSV)
    light = (hsv[:, :, 2] >= DURATION_V_MIN) & (hsv[:, :, 1] <= DURATION_S_MAX)
    return int(light.sum()) < DURATION_MIN_PIXELS


# A row whose name is printed in green is something NEW to put down, not
# something to upgrade -- the game writes "New" under it. Those rows carry no
# build time either, so "no duration" on its own is not the mark of a wall:
# filtered to gold, the panel offered Spring Trap, Air Bomb, Seeking Air Mine
# and Giant Bomb at 2 000 to 12 500, and the run pressed one and found itself
# holding a trap, in placement mode, over the user's own base. Nothing was
# spent, but only because the pay button it then looked for was not there.
#
# Measured on that panel: the four new rows score 799 to 1 260 green pixels
# across the name, the four upgrade rows score 0 to 7.
NEW_H_MIN, NEW_H_MAX = 38, 80
NEW_S_MIN, NEW_V_MIN = 110, 110
NEW_ABOVE, NEW_BELOW = 34, 14
NEW_FROM_LEFT, NEW_TO_LEFT = 60, 420
NEW_MIN_PIXELS = 200


def row_is_new(frame: np.ndarray, panel_x: int, row: "PanelRow") -> bool:
    """True when the row offers a new thing to place rather than an upgrade."""
    box = frame[row.y - NEW_ABOVE:row.y + NEW_BELOW,
                panel_x + NEW_FROM_LEFT:panel_x + NEW_TO_LEFT]
    if box.size == 0:
        return False
    hsv = cv2.cvtColor(box, cv2.COLOR_BGR2HSV)
    green = int((((hsv[:, :, 0] >= NEW_H_MIN) & (hsv[:, :, 0] <= NEW_H_MAX))
                 & (hsv[:, :, 1] >= NEW_S_MIN)
                 & (hsv[:, :, 2] >= NEW_V_MIN)).sum())
    return green >= NEW_MIN_PIXELS


def wall_rows(frame: np.ndarray, bank: DigitBank) -> tuple[int | None, list["PanelRow"]]:
    """The rows of the open panel that are walls, cheapest first.

    Two tests, not one: no build time, and not printed in green. The first
    alone lets every new trap through.
    """
    panel_x, rows = read_rows(frame, bank)
    if panel_x is None:
        return None, []
    return panel_x, [r for r in rows
                     if row_is_instant(frame, panel_x, r)
                     and not row_is_new(frame, panel_x, r)]


# Red price means you cannot pay for it; white means you can.
#
# The game says this plainly and we take it at its word -- but we test for both
# colours, not just one. Measured over sixteen rows, eight of each: a red price
# scores 700-790 red pixels and exactly 0 white, a white price 0 red and
# 600-767 white. There is no overlap in either direction, so a row that scores
# low on both is not a price we have understood, and we say so rather than
# guess. REKTBOT asks only "is it red?", and so reads anything it fails to see
# -- a price scrolled half out of view, a row still animating in -- as money it
# can spend.
RED_R_MIN, RED_OVER_GREEN, RED_OVER_BLUE = 190, 70, 70
WHITE_R_MIN, WHITE_SPREAD = 200, 40
PRICE_MIN_PIXELS = 150


def row_affordable(frame: np.ndarray, panel_x: int, row: "PanelRow") -> bool | None:
    """True when the row's price is white, False when red, None when unclear."""
    box = frame[row.y - 16:row.y + 16,
                panel_x + row.cost_left:panel_x + row.cost_right].astype(int)
    if box.size == 0:
        return None
    blue, green, red = box[:, :, 0], box[:, :, 1], box[:, :, 2]
    is_red = int(((red > RED_R_MIN) & (red - green > RED_OVER_GREEN)
                  & (red - blue > RED_OVER_BLUE)).sum())
    is_white = int(((red > WHITE_R_MIN) & (abs(red - green) < WHITE_SPREAD)
                    & (abs(red - blue) < WHITE_SPREAD)).sum())
    if is_white >= PRICE_MIN_PIXELS and is_red < PRICE_MIN_PIXELS:
        return True
    if is_red >= PRICE_MIN_PIXELS and is_white < PRICE_MIN_PIXELS:
        return False
    return None


# The panel's own filter, which is the fastest way to a wall.
#
# The filter narrows the list to one resource and sorts by price, so asking
# for "elixir, cheapest first" puts the walls near the top of a list that is
# all affordable. That beats scrolling blindly for a row that might be a wall:
# REKTBOT swipes through the whole list looking for a picture of the word
# "Wall", and has to be told the game is in English.
#
# The buttons are read before they are pressed. A selected one is the same
# saturated yellow as the Build button, and both groups behave as radios: the
# resource row and the sorting row each keep exactly one choice. Pressing the
# one already chosen would turn it off, so we press only what needs changing.
# Read the button's background, never its icon: the gold coin is yellow
# whether or not its button is the chosen one, so a test that looks at the
# middle of the button calls gold selected every time. A strip down the inside
# of the left edge is background only, and there the answer is not close --
# the chosen button scores 1.00 and the others at most 0.04.
FILTER_BUTTON = (1217, 29)
FILTER_RESOURCE = {
    "gold": (567, 180, 210, 73),
    "elixir": (795, 180, 212, 73),
    "dark_elixir": (1024, 180, 212, 73),
}
# In the laboratory's tab there is no gold, and the others move up one.
FILTER_LAB = {"elixir": FILTER_RESOURCE["gold"],
              "dark_elixir": FILTER_RESOURCE["elixir"]}
FILTER_SORT = {False: (567, 548, 210, 74), True: (795, 548, 212, 74)}
# The six "Type" buttons. Any of them lit hides the walls from the list, so
# the bot wants them all off.
FILTER_TYPES = tuple((x, y, w, 74) for y in (320, 408)
                     for x, w in ((567, 210), (795, 212), (1024, 212)))
FILTER_LIT_SHARE = 0.5
# Bare dialog between its buttons: one flat brown, (59-62, 91, 128) in BGR
# with a spread under 2, where the village behind spreads 38 to 69.
FILTER_FACE = ((781, 190, 10, 55), (1010, 190, 10, 55), (781, 330, 10, 55),
               (1010, 420, 10, 55), (1050, 555, 180, 60))
FILTER_BROWN = (60, 91, 128)
PANEL_CLOSE = (1573, 29)


def _is_lit(frame: np.ndarray, rect: tuple[int, int, int, int]) -> bool:
    """Is this filter button the chosen one? Chosen ones have a yellow face."""
    x, y, w, h = rect
    strip = frame[y + 12:y + h - 12, x + 8:x + 30]
    if strip.size == 0:
        return False
    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    lit = ((hsv[:, :, 0] >= HUD_H_MIN) & (hsv[:, :, 0] <= HUD_H_MAX)
           & (hsv[:, :, 1] >= HUD_S_MIN) & (hsv[:, :, 2] >= HUD_V_MIN))
    return float(lit.mean()) >= FILTER_LIT_SHARE


def filter_is_open(frame: np.ndarray) -> bool:
    """Is the filter dialog on screen, whatever it has selected?

    With nothing selected no button is lit, and that used to be taken for a
    dialog that had not opened: whoever started the bot with the filter clear
    never got a wall.
    """
    for x, y, w, h in FILTER_FACE:
        patch = frame[y:y + h, x:x + w].reshape(-1, 3).astype(np.float32)
        if patch.size == 0 or patch.std(axis=0).max() > 12:
            return False
        if np.abs(np.median(patch, axis=0) - FILTER_BROWN).max() > 18:
            return False
    return True


def lit_types(frame: np.ndarray) -> list[tuple[int, int, int, int]]:
    """The "Type" buttons that are on."""
    return [rect for rect in FILTER_TYPES if _is_lit(frame, rect)]


def filter_centre(rect: tuple[int, int, int, int]) -> Target:
    x, y, w, h = rect
    return Target(x + w // 2, y + h // 2, min(w, h) // 4)


def read_filter(frame: np.ndarray, resources: dict = FILTER_RESOURCE
                ) -> tuple[str | None, bool | None]:
    """Which resource and which sorting the open filter dialog has chosen."""
    resource = next((name for name, rect in resources.items()
                     if _is_lit(frame, rect)), None)
    cheapest = next((flag for flag, rect in FILTER_SORT.items()
                     if _is_lit(frame, rect)), None)
    return resource, cheapest


# Placement mode: the game is holding a building and waiting to be told
# where to drop it. A red cross and a green tick sit side by side over the
# base. Pressing the wrong one of those two puts a trap somewhere in the
# user's layout, so this returns the cross and never the tick.
#
# Measured on the real thing: cross 36x30 at (846, 459), tick 29x27 at
# (890, 459) -- forty-four pixels apart, same row.
PLACE_BAND = (0.25, 0.35, 0.75, 0.75)       # left, top, right, bottom
# Loose rules found crosses and ticks all over an ordinary village: the
# scenery is full of red and green. What the real pair has that scenery does
# not is agreement -- two blobs of nearly the same size, both nearly square,
# on the same line, a fixed distance apart.
PLACE_S_MIN, PLACE_V_MIN = 120, 100
PLACE_MIN_AREA = 300
PLACE_MIN_SIDE, PLACE_MAX_SIDE = 20, 50
PLACE_MIN_ASPECT, PLACE_MAX_ASPECT = 0.65, 1.55
PLACE_SIZE_RATIO = 1.6
PLACE_ROW_TOLERANCE = 10
PLACE_MIN_GAP, PLACE_MAX_GAP = 32, 58


def find_placement_cancel(frame: np.ndarray) -> tuple[int, int] | None:
    """The red cross of placement mode, if the game is in it."""
    height, width = frame.shape[:2]
    left, top = int(width * PLACE_BAND[0]), int(height * PLACE_BAND[1])
    right, bottom = int(width * PLACE_BAND[2]), int(height * PLACE_BAND[3])
    box = frame[top:bottom, left:right]
    if box.size == 0:
        return None
    hsv = cv2.cvtColor(box, cv2.COLOR_BGR2HSV)
    hue, sat, val = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    strong = (sat >= PLACE_S_MIN) & (val >= PLACE_V_MIN)
    masks = {
        "rosso": (((hue <= 8) | (hue >= 172)) & strong),
        "verde": ((hue >= 35) & (hue <= 85) & strong),
    }

    found: dict[str, list[tuple[int, int]]] = {}
    for name, mask in masks.items():
        count, _labels, stats, _cent = cv2.connectedComponentsWithStats(
            mask.astype(np.uint8) * 255, 8)
        spots = []
        for i in range(1, count):
            x, y, w, h, area = (int(v) for v in stats[i])
            if area < PLACE_MIN_AREA:
                continue
            if not (PLACE_MIN_SIDE <= w <= PLACE_MAX_SIDE):
                continue
            if not (PLACE_MIN_SIDE <= h <= PLACE_MAX_SIDE):
                continue
            if not (PLACE_MIN_ASPECT <= w / float(h) <= PLACE_MAX_ASPECT):
                continue
            spots.append((left + x + w // 2, top + y + h // 2, w * h))
        found[name] = spots

    for cx, cy, carea in found["rosso"]:
        for gx, gy, garea in found["verde"]:
            if abs(gy - cy) > PLACE_ROW_TOLERANCE:
                continue
            if not (PLACE_MIN_GAP <= gx - cx <= PLACE_MAX_GAP):
                continue
            bigger, smaller = max(carea, garea), min(carea, garea)
            if smaller and bigger / smaller > PLACE_SIZE_RATIO:
                continue
            return (cx, cy)
    return None
