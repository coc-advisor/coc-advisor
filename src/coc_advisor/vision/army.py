"""The troop bar in a battle: which card is which, how many, still full.

The first bar reader found cards by their colour alone. On a snowy base the
ice behind the bar is as bright and saturated as the cards, card and
background melted into one 627-px blob, the reader saw no card at all and
the attack went home with half the army unused (16/12, round 9: balloons,
blimp, a hero and every spell still in hand).

This one recognises each card by its picture -- the card images come from
the Clash Rekt bot the user had installed, cut at this same 1600x900 -- and
reads the bar once, while every card is still coloured. The positions do not
move during a battle, so from then on a card is "full" or "spent" by the
colour inside its own frame, where the background cannot reach: full cards
measured 100-170 of saturation, spent (grey) ones 0-15.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from .digits import WHITE_ON_SCENE, DigitBank

HERE = Path(__file__).resolve().parent
CARD_DIR = HERE / "cards"
TOWNHALL_DIR = HERE / "townhall"

BAR_TOP = 720                 # the bar's band, 1600x900 frame
CARD_MIN_SCORE = 0.82         # measured 0.95-0.99 on the right card
SAME_CARD_PX = 60             # two matches closer than this are one card
FULL_MIN_SAT = 55             # full 100-170, grey 0-15
TH_MIN_SCORE = 0.55
# Reading the bar again, card by card where it was last time: the right card
# measured 0.92-0.99 even once spent, so below this the bar has changed.
AGAIN_MIN_SCORE = 0.88
AGAIN_NEAR = 12               # px a card may sit from its old place
NEXT_SLOT_PX = 170            # one card (cards are 121 px apart) and margin           # TH12 measured 0.71, the best wrong one 0.54

# The diamond of a zoomed-out base. The Town Hall is looked for only inside
# it, so a template cannot latch on to the scenery around the edge.
TH_AREA = (160, 20, 1460, 720)


@dataclass(frozen=True)
class Card:
    name: str                 # template name: troop_edragon, hero_king ...
    x: int                    # match box, frame pixels
    y: int
    w: int
    h: int
    score: float

    @property
    def kind(self) -> str:
        return self.name.split("_", 1)[0]       # troop, hero, spell, siege, event

    @property
    def label(self) -> str:
        """The name for the log. The clan's troops alone show its shield."""
        return {"siege_none": "truppe del clan",
                UNSEEN: "carta sconosciuta"}.get(
                    self.name, self.name.split("_", 1)[1])

    @property
    def tap(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2


@lru_cache(maxsize=1)
def _card_templates() -> dict[str, np.ndarray]:
    out = {}
    for path in sorted(CARD_DIR.glob("*.png")):
        image = cv2.imread(str(path))
        if image is not None:
            out[path.stem] = image
    return out


@lru_cache(maxsize=1)
def _townhall_templates() -> dict[str, np.ndarray]:
    out = {}
    for path in sorted(TOWNHALL_DIR.glob("*.png")):
        image = cv2.imread(str(path))
        if image is not None:
            out[path.stem] = image
    return out


def read_bar(frame: np.ndarray) -> list[Card]:
    """Every recognised card, left to right. Read it before deploying."""
    band = frame[BAR_TOP:]
    hits: list[Card] = []
    for name, template in _card_templates().items():
        th, tw = template.shape[:2]
        if th > band.shape[0] or tw > band.shape[1]:
            continue
        result = cv2.matchTemplate(band, template, cv2.TM_CCOEFF_NORMED)
        # Several cards of one kind are possible (two event troops, say):
        # take peaks until the score drops, blanking each one.
        for _ in range(4):
            _lo, score, _lp, loc = cv2.minMaxLoc(result)
            if score < CARD_MIN_SCORE:
                break
            hits.append(Card(name, loc[0], BAR_TOP + loc[1], tw, th, float(score)))
            x0 = max(0, loc[0] - SAME_CARD_PX)
            result[:, x0:loc[0] + SAME_CARD_PX] = -1
    # One card per place: the best-scoring template wins.
    hits.sort(key=lambda c: -c.score)
    cards: list[Card] = []
    for card in hits:
        centre = card.x + card.w // 2
        if all(abs(centre - (o.x + o.w // 2)) >= SAME_CARD_PX for o in cards):
            cards.append(card)
    cards.sort(key=lambda c: c.x)
    return sorted(cards + unseen_cards(frame, cards), key=lambda c: c.x)


# Cards sit 121 px apart, 135 across the space between two groups. A wider
# hole between two known cards is a card nobody recognised.
HOLE_MIN_PX = 200
SLOT_PX = 128
SLOT_TOP, SLOT_W, SLOT_H = 745, 109, 130
UNSEEN = "siege_sconosciuta"


def unseen_cards(frame: np.ndarray, cards: list[Card]) -> list[Card]:
    """The filled slots between known cards that match no picture.

    The siege card is the one that changes: by machine, by the badge to swap
    it, by the clan troops inside. In 12 attacks out of some 300 it was missed
    and stayed in hand. The bar has no empty slots between two cards, so
    whatever stands there can be deployed, with the heroes, name or no name.
    """
    centres = sorted(c.x + c.w // 2 for c in cards)
    out = []
    for left, right in zip(centres, centres[1:]):
        if right - left < HOLE_MIN_PX:
            continue
        missing = max(1, round((right - left) / SLOT_PX) - 1)
        for i in range(1, missing + 1):
            middle = left + (right - left) * i // (missing + 1)
            card = Card(UNSEEN, middle - SLOT_W // 2, SLOT_TOP, SLOT_W,
                        SLOT_H, 0.0)
            if is_full(frame, card):
                out.append(card)
    return out


def read_bar_again(frame: np.ndarray, previous: list[Card]) -> list[Card] | None:
    """The bar of the last attack, checked where it was; None if it changed.

    read_bar tries all 108 card pictures across the whole bar: 5 s on an idle
    PC, 15-20 s with MEmu busy, and that comes out of the 30 s before the
    battle starts. While the bot runs the army is always the same, so here
    each card of last time is looked for only around its old place (a few
    milliseconds), and the strip just past the last card is checked against
    every picture, so a card added at the end is not missed. A card missing,
    moved or replaced, or a new one after the last, returns None and the
    caller reads the whole bar as before.
    """
    if not previous:
        return None
    templates = _card_templates()
    band = frame[BAR_TOP:]
    height, width = band.shape[:2]
    cards: list[Card] = []
    for old in previous:
        template = templates.get(old.name)
        if template is None:
            return None
        th, tw = template.shape[:2]
        top = old.y - BAR_TOP
        x0, y0 = max(0, old.x - AGAIN_NEAR), max(0, top - AGAIN_NEAR)
        x1 = min(width, old.x + tw + AGAIN_NEAR)
        y1 = min(height, top + th + AGAIN_NEAR)
        window = band[y0:y1, x0:x1]
        if window.shape[0] < th or window.shape[1] < tw:
            return None
        result = cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED)
        _lo, score, _lp, loc = cv2.minMaxLoc(result)
        if score < AGAIN_MIN_SCORE:
            return None
        cards.append(Card(old.name, x0 + loc[0], BAR_TOP + y0 + loc[1],
                          tw, th, float(score)))
    # Nothing new after the last card.
    last = max(cards, key=lambda c: c.x + c.w)
    end = last.x + last.w // 2 + SAME_CARD_PX
    left = max(0, last.x + last.w - 20)
    strip = band[:, left:min(width, left + NEXT_SLOT_PX)]
    for name, template in templates.items():
        th, tw = template.shape[:2]
        if th > strip.shape[0] or tw > strip.shape[1]:
            continue
        result = cv2.matchTemplate(strip, template, cv2.TM_CCOEFF_NORMED)
        _lo, score, _lp, loc = cv2.minMaxLoc(result)
        if score >= CARD_MIN_SCORE:
            centre = left + loc[0] + tw // 2
            if centre >= end:
                return None
    return sorted(cards, key=lambda c: c.x)


def is_full(frame: np.ndarray, card: Card) -> bool:
    """True while the card still has something to deploy (it is coloured)."""
    patch = frame[card.y + 4:card.y + card.h - 4, card.x + 6:card.x + card.w - 6]
    if patch.size == 0:
        return False
    hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
    return float(hsv[:, :, 1].mean()) >= FULL_MIN_SAT


def read_count(frame: np.ndarray, card: Card, bank: DigitBank) -> int | None:
    """The "x8" above a troop or spell card, or None.

    The badge is read whole and the first glyph dropped: the reader knows
    digits only and takes the "x" for an 8 ("x6" -> 86). Measured on every
    card of two bars; a count read wrong is caught later anyway, because the
    card stays coloured until it is really empty.
    """
    if card.kind not in ("troop", "spell", "event") or card.w < 90:
        return None                       # heroes and sieges come one at a time
    strip = frame[max(0, card.y - 29):card.y - 1, card.x + 45:card.x + card.w + 2]
    if strip.size == 0:
        return None
    value, score = bank.read_int(strip, WHITE_ON_SCENE, min_score=0.0)
    if value is None or score < 0.35:
        return None
    text = str(value)
    if len(text) >= 2:
        text = text[1:]
    count = int(text) if text else 0
    return count if 0 < count <= 60 else None


def find_townhall(frame: np.ndarray) -> tuple[int, int] | None:
    """Centre of the enemy Town Hall on a zoomed-out base, or None."""
    x0, y0, x1, y1 = TH_AREA
    area = frame[y0:y1, x0:x1]
    best, where = 0.0, None
    for template in _townhall_templates().values():
        th, tw = template.shape[:2]
        result = cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED)
        _lo, score, _lp, loc = cv2.minMaxLoc(result)
        if score > best:
            best, where = float(score), (x0 + loc[0] + tw // 2, y0 + loc[1] + th // 2)
    return where if best >= TH_MIN_SCORE else None
