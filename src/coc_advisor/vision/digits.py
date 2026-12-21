"""Reading numbers out of Clash of Clans' UI.

Supercell ships a proprietary display font. Tesseract misreads it often enough
to be useless for costs, where a single wrong digit changes the answer by an
order of magnitude, so this module does template matching on individual glyphs
instead.

The pipeline is: binarize a strip of UI -> split it into glyphs with connected
components -> scale each glyph into a fixed box -> match against a bank of
labelled templates. Scaling to a fixed box is what lets one bank cover the
panel's small digits and the resource counters' larger ones.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

# Glyphs are normalised into this box. 20 rows is a little above the tallest
# digit we see (13 px), so normalisation scales up and never throws detail away.
BOX_H = 20
BOX_W = 24


@dataclass(frozen=True)
class Binarize:
    """How to separate glyph pixels from their background.

    Different parts of the UI need different rules, and each preset below was
    measured on real captures rather than guessed:

    - panel costs are bright pink on flat brown, so brightness alone separates
    - resource counters are white over the village, which can itself be bright,
      so they also need low saturation to reject sky, water and gold
    - with the 2x Loot Bonus up the search screen writes the loot in yellow
      instead of white, so that one needs a hue window and a saturation
      floor, which are the opposite of the rule above
    """

    v_min: int
    s_max: int = 255
    open_kernel: int = 0
    s_min: int = 0
    h_min: int | None = None
    h_max: int | None = None

    def apply(self, bgr: np.ndarray) -> np.ndarray:
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        mask = ((hsv[:, :, 2] > self.v_min)
                & (hsv[:, :, 1] < self.s_max)
                & (hsv[:, :, 1] >= self.s_min))
        if self.h_min is not None:
            mask &= hsv[:, :, 0] >= self.h_min
        if self.h_max is not None:
            mask &= hsv[:, :, 0] <= self.h_max
        out = mask.astype(np.uint8) * 255
        if self.open_kernel:
            k = np.ones((self.open_kernel, self.open_kernel), np.uint8)
            out = cv2.morphologyEx(out, cv2.MORPH_OPEN, k)
        return out


# Bright glyph on a flat, darker background: panel costs, panel names.
PANEL_TEXT = Binarize(v_min=210)
# White glyph over arbitrary scenery: the resource counters.
WHITE_ON_SCENE = Binarize(v_min=215, s_max=70, open_kernel=2)
# The same white, read three ways for the enemy's loot, whose gold figures are
# cream rather than white. Over the 342 legible screens of 21/12 no single
# rule read every line, and no line defeated all three.
LOOT_WHITES = (WHITE_ON_SCENE,
               Binarize(v_min=200, s_max=80, open_kernel=2),
               Binarize(v_min=225, s_max=70, open_kernel=2))
# Yellow glyph over arbitrary scenery: the loot on the search screen while
# the 2x Loot Bonus is running. Measured on captures/bonus/: hue 28 with a
# median saturation of 160, where the white rule wants saturation under 70
# -- which is why the bot read nothing at all and never attacked.
GOLD_ON_SCENE = Binarize(v_min=190, s_max=255, s_min=90, h_min=18, h_max=38,
                         open_kernel=2)


@dataclass(frozen=True)
class Glyph:
    """One connected blob that is probably a character."""

    x: int
    y: int
    w: int
    h: int
    bitmap: np.ndarray  # normalised BOX_H x BOX_W float32 in 0..1
    holes: int = 0      # enclosed background regions: see count_holes()

    @property
    def aspect(self) -> float:
        return self.w / self.h if self.h else 0.0


def count_holes(bitmap: np.ndarray) -> int:
    """Enclosed background regions inside a glyph.

    This splits the digits into three groups that never overlap, even at the
    10-pixel height the panel renders at: 8 has two holes; 0, 4, 6 and 9 have
    one; 1, 2, 3, 5 and 7 have none. Measured across every labelled sample so
    far without a single exception, which makes it a far harder constraint
    than any pixel score -- and it is what stops 8 being read as 0.
    """
    ink = (bitmap > 0.5).astype(np.uint8)
    # Pad so the surrounding background always touches the border and can be
    # told apart from background trapped inside the glyph.
    padded = np.pad(ink, 1)
    _count, labels = cv2.connectedComponents((padded == 0).astype(np.uint8), 4)
    outside = labels[0, 0]
    return len({int(v) for v in np.unique(labels) if v not in (0, outside)})


def normalise(patch: np.ndarray) -> np.ndarray:
    """Scale a glyph bitmap into the fixed box, preserving its aspect ratio.

    Keeping the aspect matters: '1' is a third as wide as '0', and stretching
    both to fill the box would throw away the clearest thing separating them.
    """
    h, w = patch.shape[:2]
    if h == 0 or w == 0:
        return np.zeros((BOX_H, BOX_W), np.float32)
    scale = BOX_H / h
    new_w = max(1, min(BOX_W, int(round(w * scale))))
    resized = cv2.resize(patch, (new_w, BOX_H), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((BOX_H, BOX_W), np.uint8)
    x0 = (BOX_W - new_w) // 2
    canvas[:, x0:x0 + new_w] = resized
    return (canvas.astype(np.float32) / 255.0)


def segment(
    bgr: np.ndarray,
    binarize: Binarize = PANEL_TEXT,
    min_area: int = 25,
    min_height: int = 8,
) -> list[Glyph]:
    """Split a strip of UI into glyphs, left to right."""
    mask = binarize.apply(bgr)
    count, _labels, stats, _cent = cv2.connectedComponentsWithStats(mask, 8)
    glyphs: list[Glyph] = []
    for i in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[i])
        if area < min_area or h < min_height:
            continue
        bitmap = normalise(mask[y:y + h, x:x + w])
        glyphs.append(
            Glyph(x=x, y=y, w=w, h=h, bitmap=bitmap, holes=count_holes(bitmap))
        )
    glyphs.sort(key=lambda g: g.x)
    return glyphs


# How short a glyph may be, against the median, and still count as a digit of
# the same number. Measured: real digits vary by at most a pixel or two; the
# noise this excludes comes in at half the height or less.
MIN_GLYPH_HEIGHT_RATIO = 0.7


def last_run(glyphs: list[Glyph]) -> list[Glyph]:
    """Keep only the rightmost group of glyphs that belong to one number.

    Numbers in this UI are right-aligned against their resource orb, and
    anything else on the same line sits well to the left -- the "+" button by
    the gem counter, for instance. Measured on real captures, digits inside a
    number are 1-2 px apart and thousands separators 8 px, while that button is
    61 px away, so a threshold proportional to glyph height separates them
    cleanly without a magic pixel count.
    """
    if len(glyphs) < 2:
        return glyphs
    heights = sorted(g.h for g in glyphs)
    median_h = heights[len(heights) // 2]

    # Every digit of one number is the same height -- one font, one size, and
    # none of these glyphs has a descender. So a blob much shorter than the
    # median is not part of the number, whatever the gap says. This is what
    # keeps the round highlight on a storage bar, 9 px tall against digits of
    # 17, from being read as a leading digit: it sits only 16 px away, well
    # inside the gap limit, so spacing alone cannot rule it out.
    glyphs = [g for g in glyphs if g.h >= MIN_GLYPH_HEIGHT_RATIO * median_h]
    if len(glyphs) < 2:
        return glyphs

    limit = max(6, int(round(1.8 * median_h)))

    run: list[Glyph] = [glyphs[-1]]
    for left, right in zip(reversed(glyphs[:-1]), reversed(glyphs[1:])):
        if right.x - (left.x + left.w) > limit:
            break
        run.append(left)
    run.reverse()
    return run


# Air between two glyphs, over the digit height: 1-2 px inside a group of
# three, 7-9 px between groups, on digits 17-18 px tall.
GROUP_GAP_MIN = 0.28
GROUP_GAP_MAX = 0.85


def first_run(glyphs: list[Glyph]) -> list[Glyph] | None:
    """The number that starts at the left of the strip, or None if unsure.

    The enemy's loot is left-aligned beside its orb, with the village behind
    it. Reading from the right, as the HUD needs, took a mound of snow to the
    right of the elixir line for the number: 40% of the elixir readings of
    21/12 were lost that way, with every digit perfectly legible.

    The number ends at the first blob that is not a digit in line with the
    others. Two things keep that from cutting a number short: the game writes
    it in groups of three, so a broken last group is refused; and so is a run
    with anything at all where the next group would start, because that may
    be a smudged digit -- 517 461 once came back as 517. From six digits up
    there is no next group to miss: it would mean hundreds of millions.
    """
    if not glyphs:
        return None
    first = glyphs[0]
    groups, run = [1], [first]
    for g in glyphs[1:]:
        left = run[-1]
        gap = (g.x - left.x - left.w) / first.h
        if gap > GROUP_GAP_MAX:
            break
        in_line = abs(g.h - first.h) <= 2 and abs(g.y - first.y) <= 2
        if not in_line or g.w > 1.3 * first.h:
            if len(run) < 6 or gap < GROUP_GAP_MIN:
                return None
            break
        if gap >= GROUP_GAP_MIN:
            groups.append(0)
        groups[-1] += 1
        run.append(g)
    if groups[0] > 3 or any(n != 3 for n in groups[1:]):
        return None
    return run


class DigitBank:
    """Labelled glyph templates, and classification against them."""

    def __init__(self) -> None:
        # digit -> list of normalised bitmaps. Several per digit, because the
        # same glyph is rendered at different sizes in different panels.
        self.templates: dict[str, list[np.ndarray]] = {}
        # digit -> hole counts seen for it, parallel to templates.
        self.holes: dict[str, list[int]] = {}

    def add(self, label: str, glyph: Glyph) -> None:
        self.templates.setdefault(label, []).append(glyph.bitmap)
        self.holes.setdefault(label, []).append(glyph.holes)

    def classify(self, glyph: Glyph) -> tuple[str, float]:
        """Best-matching label and its score.

        Candidates are first restricted to templates with the same hole count,
        which removes the confusions pixel scores alone get wrong. If nothing
        in the bank has that hole count -- a glyph broken up by compression,
        say -- we fall back to the whole bank rather than refusing to read.
        """
        best = self._best(glyph, restrict_holes=True)
        if best[0]:
            return best
        return self._best(glyph, restrict_holes=False)

    def _best(self, glyph: Glyph, restrict_holes: bool) -> tuple[str, float]:
        best_label, best_score = "", -1.0
        for label, bitmaps in self.templates.items():
            hole_counts = self.holes.get(label, [])
            for i, template in enumerate(bitmaps):
                if restrict_holes:
                    known = hole_counts[i] if i < len(hole_counts) else None
                    if known is not None and known != glyph.holes:
                        continue
                score = _similarity(glyph.bitmap, template)
                if score > best_score:
                    best_label, best_score = label, score
        return best_label, best_score

    def read(
        self, bgr: np.ndarray, binarize: Binarize = PANEL_TEXT,
        min_score: float = 0.55, from_left: bool = False
    ) -> tuple[str, float]:
        """Read a whole strip. Returns the digits and the weakest glyph score.

        The weakest score is the one worth checking: a number is only as
        trustworthy as its least certain digit.
        """
        pick = first_run if from_left else last_run
        glyphs = pick(segment(bgr, binarize))
        if not glyphs:
            return "", 0.0
        digits, worst = [], 1.0
        for glyph in glyphs:
            label, score = self.classify(glyph)
            if score < min_score:
                return "", score
            digits.append(label)
            worst = min(worst, score)
        return "".join(digits), worst

    def read_int(
        self, bgr: np.ndarray, binarize: Binarize = PANEL_TEXT,
        min_score: float = 0.55, from_left: bool = False
    ) -> tuple[int | None, float]:
        text, score = self.read(bgr, binarize, min_score, from_left)
        if not text or not text.isdigit():
            return None, score
        return int(text), score

    # ----- persistence -------------------------------------------------

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        arrays, index = {}, {}
        for label, bitmaps in sorted(self.templates.items()):
            index[label] = len(bitmaps)
            for i, bitmap in enumerate(bitmaps):
                arrays[f"{label}_{i}"] = bitmap
            arrays[f"holes_{label}"] = np.asarray(self.holes.get(label, []), np.int16)
        np.savez_compressed(path, index=json.dumps(index), **arrays)

    @classmethod
    def load(cls, path: Path) -> "DigitBank":
        bank = cls()
        with np.load(path, allow_pickle=False) as data:
            index = json.loads(str(data["index"]))
            for label, count in index.items():
                bank.templates[label] = [data[f"{label}_{i}"] for i in range(count)]
                key = f"holes_{label}"
                bank.holes[label] = (
                    [int(v) for v in data[key]] if key in data else [0] * count
                )
        return bank

    def summary(self) -> str:
        parts = [f"{label}:{len(v)}" for label, v in sorted(self.templates.items())]
        return f"{sum(len(v) for v in self.templates.values())} templates  " + " ".join(parts)


def _similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Zero-mean correlation plus overlap of the inked pixels, scaled to 0..1.

    The two disagree in useful ways. Correlation alone is swayed by the large
    empty margin a narrow glyph leaves in the box; intersection-over-union
    alone ignores stroke weight. Summing them roughly tripled the margin
    between the best and second-best label on the labelled set.
    """
    return (_ncc(a, b) + _iou(a, b)) / 2.0


def _ncc(a: np.ndarray, b: np.ndarray) -> float:
    a = a - a.mean()
    b = b - b.mean()
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float((a * b).sum() / denom) if denom else 0.0


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    ink_a = a > 0.5
    ink_b = b > 0.5
    union = int((ink_a | ink_b).sum())
    return float(int((ink_a & ink_b).sum()) / union) if union else 0.0
