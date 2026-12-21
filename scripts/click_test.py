"""Innocuous click test: does the game accept synthetic input at all?

The handoff asks for this before anything that spends resources. Some touch
emulation layers silently drop SendInput events, and finding that out while
pointing at a 1 500 000 gold button is the wrong time.

The test clicks "Costruisci", which opens the "Edifici ed eroi" panel, and asks
`vision.panel.find_panel()` whether the panel appeared. Opening a panel buys
nothing. Nothing else is clicked.

    .venv\\Scripts\\python work\\click_test.py [--dry-run]
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2

from coc_advisor import actions, humanize
from coc_advisor.device import capture as capture_mod
from coc_advisor.device import game as game_mod
from coc_advisor.humanize import Target
from coc_advisor.safety import Aborted, KillSwitch
from coc_advisor.vision.panel import find_panel

CAPTURES = Path("captures")

# Measured on the live 1297x729 client. Expressed as a fraction of the client
# so a resized window still lands on the button: the HUD is anchored to the
# bottom-right corner, so measure from there.
BUILD_FROM_RIGHT = 71   # px from the right edge to the button centre
BUILD_FROM_BOTTOM = 66  # px from the bottom edge
BUILD_RADIUS = 25


def build_button(width: int, height: int) -> Target:
    return Target(width - BUILD_FROM_RIGHT, height - BUILD_FROM_BOTTOM, BUILD_RADIUS)


def save(frame, tag: str) -> Path:
    CAPTURES.mkdir(exist_ok=True)
    path = CAPTURES / f"clicktest-{tag}-{time.strftime('%H%M%S')}.png"
    cv2.imwrite(str(path), frame)
    return path


def main() -> int:
    parser = argparse.ArgumentParser()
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
        panel_before = find_panel(before)
        print(f"client {w}x{h}   pannello prima: {panel_before}")
        print(f"salvato {save(before, 'prima')}")

        target = build_button(w, h)
        print(f"bersaglio 'Costruisci': ({target.x}, {target.y}) r={target.radius}")

        with KillSwitch() as kill:
            result = actions.tap(device, target, kill=kill, dry_run=args.dry_run)
            print(result.describe())
            if args.dry_run:
                return 0
            # The panel slides in; give the animation time to finish.
            kill.sleep(humanize.delay(1.1))

            after = device.screenshot()
            panel_after = find_panel(after)
            print(f"pannello dopo: {panel_after}")
            print(f"salvato {save(after, 'dopo')}")

            if panel_after is None:
                print("\nESITO: il pannello NON si e' aperto.")
                print("  O il click non e' arrivato, o ha mancato il pulsante.")
                return 1
            print("\nESITO: il gioco accetta i click sintetici.")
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
