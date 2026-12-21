"""Find a wall through the build panel, then upgrade it.

The village view is the hard way to find a wall: the clickable tile sits well
below the sprite, the offset grows with zoom, and getting it wrong once meant
collecting an elixir pump instead. The build panel is the easy way. Clicking a
wall row makes the *game* choose an upgradeable wall and jump the camera to
it, so the only thing this code has to locate is a row in a list -- and
`read_rows` already does that exactly, by the resource orb.

What it cannot do is tell which row is a wall: building names and icons are
not read yet. So it tries. Clicking a row spends nothing, and the popup that
follows is read by `popup.looks_like_wall`, the gold-and-elixir pair no other
building has. A row that is not a wall costs a few seconds and nothing else.

    python scripts/upgrade_wall_auto.py                  # find and report
    python scripts/upgrade_wall_auto.py --pay gold --yes

Two things make trying safe rather than reckless:

**Nothing is clicked in a screen this code does not recognise.** After each
row the screen is classified as panel, building popup, confirmation dialog --
or unknown, which stops the run with a capture saved. Some unknown states can
spend: choosing a *new* building from the panel puts the game into placement
mode, and flailing there could buy something. Stopping is cheap; guessing is
not.

**The HUD is read before the panel opens.** With the panel open the HUD slides
left, the builder chip is no longer where its reader looks, and guard 4 would
refuse the upgrade for lack of builders that are in fact free. Builders and
balances are taken from the first frame and handed to `upgrade_selected`.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from pathlib import Path

import cv2

from coc_advisor import actions, humanize, panelctl
from coc_advisor import upgrade as upgrade_mod
from coc_advisor.device import capture as capture_mod
from coc_advisor.device import game as game_mod
from coc_advisor.safety import Aborted, KillSwitch
from coc_advisor.vision.digits import DigitBank
from coc_advisor.vision.panel import read_rows
from coc_advisor.vision.popup import read_popup

BANK = Path("src/coc_advisor/vision/digits.npz")
CAPTURES = Path("captures")

NO_WALL = 11      # searched the whole list, no wall row
LOST = 12         # screen in a state this code does not know
NO_PANEL = 13     # the build panel would not open


def save(frame, tag: str) -> Path:
    CAPTURES.mkdir(exist_ok=True)
    path = CAPTURES / f"auto-{tag}-{time.strftime('%H%M%S')}.png"
    cv2.imwrite(str(path), frame)
    return path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pay", choices=("gold", "elixir"), default="gold")
    parser.add_argument("--yes", action="store_true", help="Actually spend.")
    parser.add_argument("--max-scrolls", type=int, default=8)
    parser.add_argument("--max-rows", type=int, default=14)
    args = parser.parse_args()

    found = game_mod.find_game()
    if found is None:
        print("finestra del gioco non trovata")
        return 2
    device = game_mod.WindowDevice(found, capture_mod.make_backend("printwindow"))
    if device.ensure_visible():
        print("la finestra era ridotta a icona: ripristinata")
    bank = DigitBank.load(BANK)

    try:
        with KillSwitch() as kill:
            # --- the HUD, read while nothing covers it -----------------------
            frame = device.screenshot()
            if panelctl.panel_is_open(frame, bank) is not None:
                print("il pannello era aperto: lo chiudo per leggere la HUD")
                frame = panelctl.close_panel(device, kill=kill)
            builders, balances = upgrade_mod.read_state(frame, bank)
            print(builders.describe())
            print("saldi: " + "  ".join(
                f"{k}={upgrade_mod.money(v)}" for k, v in balances.items()
            ))
            if not builders.any_free:
                print(
                    "\nRIFIUTO: nessun costruttore libero (o contatore non "
                    "leggibile). Non apro nemmeno il pannello."
                )
                return upgrade_mod.REFUSED

            # --- the search --------------------------------------------------
            tried: Counter = Counter()
            seen_lists: set = set()
            attempts = 0
            wall_frame = None

            for step in range(args.max_scrolls + 1):
                panel_x, rows, frame = panelctl.goto_scroll(device, bank, step, kill=kill)
                if panel_x is None:
                    print(f"\nRIFIUTO: il pannello non si apre (passo {step}).")
                    return NO_PANEL

                fingerprint = panelctl.rows_fingerprint(rows)
                if fingerprint in seen_lists:
                    print(f"\nfine della lista al passo {step}.")
                    break
                seen_lists.add(fingerprint)
                print(f"\npasso {step}: {len(rows)} righe visibili")

                while True:
                    todo = panelctl.untried_rows(rows, tried, args.pay)
                    if not todo:
                        break
                    if attempts >= args.max_rows:
                        print(f"\nfermato: {attempts} righe provate, limite raggiunto.")
                        return NO_WALL
                    row = todo[0]
                    tried[panelctl.row_key(row)] += 1
                    attempts += 1
                    print(f"  provo {row.describe()}")

                    target = panelctl.row_target(panel_x, row)
                    actions.tap(device, target, kill=kill)
                    kill.sleep(humanize.delay(1.8))
                    shot = device.screenshot()
                    state = panelctl.look(shot, bank)

                    if not state.known:
                        print(f"    schermata sconosciuta: {save(shot, 'perso')}")
                        print(
                            "\nMI FERMO: non riconosco questa schermata e non "
                            "clicco alla cieca.\n  Alcuni stati spendono (per "
                            "esempio il piazzamento di un edificio nuovo)."
                        )
                        return LOST

                    popup = read_popup(shot, bank)
                    if popup.looks_like_wall:
                        print(f"    e' un muro: {popup.describe().strip()}")
                        wall_frame = shot
                        break
                    print(f"    non e' un muro ({state.name})")

                    # Clicking a row usually leaves the panel open at the same
                    # place, so the cheap path is simply to read it again. Only
                    # if it did close is the scroll position rebuilt.
                    if state.panel_x is not None:
                        panel_x, rows = read_rows(shot, bank, panel_x=state.panel_x)
                        frame = shot
                    else:
                        panel_x, rows, frame = panelctl.goto_scroll(
                            device, bank, step, kill=kill
                        )
                    if panel_x is None or not rows:
                        print(f"\nRIFIUTO: il pannello non si riapre (passo {step}).")
                        return NO_PANEL

                if wall_frame is not None:
                    break

            if wall_frame is None:
                print(
                    f"\nNESSUN MURO: provate {attempts} righe e la lista e' finita."
                    "\n  Sul pannello puo' esserci un filtro attivo che nasconde i "
                    "muri."
                )
                return NO_WALL

            print(f"\nmuro trovato dopo {attempts} righe provate.\n")
            return upgrade_mod.upgrade_selected(
                device, bank, pay=args.pay, yes=args.yes, kill=kill, save=save,
                frame=wall_frame, builders=builders, balances=balances,
            )
    except capture_mod.CaptureError as exc:
        print(
            f"\nLA FINESTRA DEL GIOCO NON E' PIU' LEGGIBILE: {exc}\n"
            "  Probabilmente e' stata chiusa o ridotta a icona. Riaprila e "
            "rilancia."
        )
        return 4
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
