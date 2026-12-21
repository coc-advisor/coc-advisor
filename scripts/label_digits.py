"""Add labelled glyphs from a real capture to the digit bank.

Replaces the lost `work/train2.py`. You give it a PNG and the numbers you can
read in it with your own eyes; it segments the same strips the live reader
segments and stores each glyph under the digit you said it is.

Only captures saved as PNG should be used. The original bank was built from
WebP-compressed screenshots, and that compression is exactly what made an `8`
lose one of its two holes -- the defect this script exists to fix.

    python scripts/label_digits.py capture.png --gold 2388767 --elixir 659567 \
        --dark 94930 --gems 1026 [--panel 1500000,1000000,...] [--dry-run]

A strip is only accepted when the glyph count matches the digits you gave: a
mismatch means the segmentation found something extra (or lost something), and
guessing the alignment would poison the bank with mislabelled templates.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import cv2

from coc_advisor.vision.digits import (
    PANEL_TEXT,
    WHITE_ON_SCENE,
    DigitBank,
    last_run,
    segment,
)
from coc_advisor.vision.panel import read_rows
from coc_advisor.vision.resources import (
    UNKNOWN,
    dominant_column,
    find_orbs,
)

BANK_PATH = Path("src/coc_advisor/vision/digits.npz")


def counter_strips(img):
    """The four resource strips, keyed by resource, as the live reader cuts them."""
    h, w = img.shape[:2]
    x0, y1 = int(w * 0.72), int(h * 0.42)
    corner = img[0:y1, x0:w]
    candidates = [o for o in find_orbs(corner, min_area=120) if o.resource != UNKNOWN]
    out = {}
    for orb in dominant_column(candidates):
        cy = orb.y + orb.h // 2
        right = x0 + orb.x - 4
        left = max(0, right - 130)
        out[orb.resource] = img[max(0, cy - 16):cy + 16, left:right]
    return out


def _popup_strip(img, button):
    """The exact strip read_popup read this cost from."""
    left, top, right, bottom = button.strip_box
    return img[top:bottom, left:right]


def add_strip(
    bank: DigitBank,
    strip,
    truth: str,
    binarize,
    where: str,
    min_area: int = 25,
    min_height: int = 8,
    max_aspect: float = 99.0,
) -> int:
    """Label one strip. Returns how many glyphs were added (0 on mismatch)."""
    if strip is None or strip.size == 0:
        print(f"  {where:22} SALTATO: nessun ritaglio")
        return 0
    glyphs = last_run(
        [
            g
            for g in segment(
                strip, binarize, min_area=min_area, min_height=min_height
            )
            if g.aspect <= max_aspect
        ]
    )
    if len(glyphs) != len(truth):
        print(
            f"  {where:22} SALTATO: {len(glyphs)} glifi segmentati "
            f"ma {len(truth)} cifre dichiarate ({truth})"
        )
        return 0
    holes = []
    for glyph, label in zip(glyphs, truth):
        bank.add(label, glyph)
        holes.append(f"{label}:{glyph.holes}")
    print(f"  {where:22} +{len(glyphs)} glifi  buchi[{' '.join(holes)}]")
    return len(glyphs)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--gold")
    parser.add_argument("--elixir")
    parser.add_argument("--dark", dest="dark_elixir")
    parser.add_argument("--gems")
    parser.add_argument(
        "--popup",
        help="True cost shown on the popup's Migliora buttons, e.g. 1000000.",
    )
    parser.add_argument(
        "--panel",
        help="Comma-separated true costs of the panel rows, top to bottom.",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--bank", type=Path, default=BANK_PATH)
    args = parser.parse_args()

    img = cv2.imread(str(args.capture))
    if img is None:
        print(f"non riesco a leggere {args.capture}")
        return 2

    bank = DigitBank.load(args.bank)
    print(f"banco di partenza: {bank.summary()}")

    added = 0
    strips = counter_strips(img)
    for key in ("gold", "elixir", "dark_elixir", "gems"):
        truth = getattr(args, key)
        if truth:
            added += add_strip(
                bank, strips.get(key), truth.replace(" ", ""), WHITE_ON_SCENE, key
            )

    if args.popup:
        # Popup digits render smaller than the counters (7x9 against 12x13),
        # which is exactly why they need their own samples.
        from coc_advisor.vision.popup import (
            GLYPH_MIN_AREA,
            GLYPH_MIN_HEIGHT,
            MAX_GLYPH_ASPECT,
            POPUP_TEXT,
            read_popup,
        )

        truth = args.popup.replace(" ", "")
        for button in read_popup(img, bank).buttons:
            strip = _popup_strip(img, button)
            added += add_strip(
                bank, strip, truth, POPUP_TEXT, f"popup/{button.resource}",
                min_area=GLYPH_MIN_AREA, min_height=GLYPH_MIN_HEIGHT,
                max_aspect=MAX_GLYPH_ASPECT,
            )

    if args.panel:
        costs = [c.strip().replace(" ", "") for c in args.panel.split(",")]
        _panel_x, rows = read_rows(img, bank)
        if len(rows) != len(costs):
            print(
                f"  pannello SALTATO: {len(rows)} righe trovate, "
                f"{len(costs)} costi dichiarati"
            )
        else:
            # Re-cut each row's cost strip exactly as read_rows does, so the
            # glyphs we store are the ones the reader will meet at runtime.
            panel_x = _panel_x
            panel = img[:, panel_x:]
            for row, truth in zip(rows, costs):
                top = max(0, row.y - 16)
                bottom = min(panel.shape[0], row.y + 16)
                # The orb position is implied by the row; recover it from the
                # same geometry read_rows used.
                added += add_strip(
                    bank,
                    panel[top:bottom, max(0, row.cost_left):row.cost_right],
                    truth,
                    PANEL_TEXT,
                    f"pannello y={row.y}",
                )

    print(f"banco finale:      {bank.summary()}   (+{added} glifi)")
    if args.dry_run:
        print("--dry-run: non salvato")
        return 0
    if added:
        bank.save(args.bank)
        print(f"salvato in {args.bank}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
