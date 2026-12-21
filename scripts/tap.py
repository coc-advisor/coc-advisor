"""Tap one point in the game window and report what changed.

A deliberately dumb tool: it clicks exactly where told and then shows the
before/after so a human can judge the result. Everything smarter is built on
top of it.

    python work/tap.py 1276 23 --tag chiudi-pannello
    python work/tap.py 1276 23 --dry-run

Always rehearse with --dry-run first: it resolves the coordinates and prints
the screen pixel it *would* hit without sending anything.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from coc_advisor import actions, humanize
from coc_advisor.device import capture as capture_mod
from coc_advisor.device import game as game_mod
from coc_advisor.humanize import Target
from coc_advisor.safety import Aborted, KillSwitch
from coc_advisor.vision.panel import find_panel

CAPTURES = Path("captures")


def save(frame, tag: str) -> Path:
    CAPTURES.mkdir(exist_ok=True)
    path = CAPTURES / f"tap-{tag}-{time.strftime('%H%M%S')}.png"
    cv2.imwrite(str(path), frame)
    return path


def changed_fraction(a: np.ndarray, b: np.ndarray) -> float:
    """Share of pixels that moved by more than a sampling wobble.

    Useful as a sanity check: a click that does nothing leaves the frame all
    but identical, while any panel or popup changes a big slab of it.
    """
    if a.shape != b.shape:
        return 1.0
    diff = cv2.absdiff(a, b).max(axis=2)
    return float((diff > 24).mean())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("x", type=int)
    parser.add_argument("y", type=int)
    parser.add_argument("--radius", type=int, default=8)
    parser.add_argument("--wait", type=float, default=1.1)
    parser.add_argument("--tag", default="tap")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    found = game_mod.find_game()
    if found is None:
        print("finestra del gioco non trovata")
        return 2
    device = game_mod.WindowDevice(found, capture_mod.make_backend("printwindow"))
    if device.ensure_visible():
        print("la finestra era ridotta a icona: ripristinata")

    try:
        before = device.screenshot()
        h, w = before.shape[:2]
        if not (0 <= args.x < w and 0 <= args.y < h):
            print(f"({args.x}, {args.y}) e' fuori dal client {w}x{h}")
            return 2
        print(f"client {w}x{h}   pannello prima: {find_panel(before)}")

        target = Target(args.x, args.y, args.radius)
        with KillSwitch() as kill:
            result = actions.tap(device, target, kill=kill, dry_run=args.dry_run)
            print(result.describe())
            if args.dry_run:
                return 0

            print(f"  prima: {save(before, args.tag + '-prima')}")
            kill.sleep(humanize.delay(args.wait))
            after = device.screenshot()
            print(f"  dopo:  {save(after, args.tag + '-dopo')}")
            print(
                f"pannello dopo: {find_panel(after)}   "
                f"pixel cambiati: {changed_fraction(before, after):.1%}"
            )
        return 0
    except Aborted as exc:
        print(f"\n{exc}")
        return 130
    except actions.FocusError as exc:
        print(f"\nfuoco: {exc}")
        return 3
    finally:
        device.close()


if __name__ == "__main__":
    sys.exit(main())
