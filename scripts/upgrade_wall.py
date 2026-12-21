"""Upgrade the wall that is *already selected*.

Run it with no flags and it only reports: what is selected, what it costs,
what you hold, what it would click. It refuses to spend without `--yes`, and
`--yes` is meant to be typed by a person who has read that report.

    python scripts/upgrade_wall.py                  # report only
    python scripts/upgrade_wall.py --pay gold --yes

The guards and the spending live in `coc_advisor.upgrade`; this file is the
command line around them. To have the wall *found* as well, see
`upgrade_wall_auto.py`.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2

from coc_advisor import upgrade as upgrade_mod
from coc_advisor.device import capture as capture_mod
from coc_advisor.device import game as game_mod
from coc_advisor.safety import Aborted, KillSwitch

BANK = Path("src/coc_advisor/vision/digits.npz")
CAPTURES = Path("captures")


def save(frame, tag: str) -> Path:
    CAPTURES.mkdir(exist_ok=True)
    path = CAPTURES / f"upgrade-{tag}-{time.strftime('%H%M%S')}.png"
    cv2.imwrite(str(path), frame)
    return path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pay", choices=("gold", "elixir"), default="gold")
    parser.add_argument("--yes", action="store_true", help="Actually click.")
    args = parser.parse_args()

    found = game_mod.find_game()
    if found is None:
        print("finestra del gioco non trovata")
        return 2
    device = game_mod.WindowDevice(found, capture_mod.make_backend("printwindow"))
    if device.ensure_visible():
        print("la finestra era ridotta a icona: ripristinata")
    bank = upgrade_mod.DigitBank.load(BANK)

    try:
        with KillSwitch() as kill:
            return upgrade_mod.upgrade_selected(
                device, bank, pay=args.pay, yes=args.yes, kill=kill, save=save
            )
    except Aborted as exc:
        print(f"\n{exc}")
        return 130
    except upgrade_mod.actions.FocusError as exc:
        print(f"\nfuoco: {exc}")
        return 3
    finally:
        device.close()


if __name__ == "__main__":
    sys.exit(main())
