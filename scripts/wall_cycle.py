#!/usr/bin/env python
"""Upgrade walls from the Build panel on the MEmu emulator.

The loop itself lives in coc_advisor.wallctl, because the launcher calls it
too. This is the command-line way in.

Nothing is spent without --yes. Without it the run reports what it would
have done and stops at the last click, which is the point of having it.

    --pay auto     spend whichever of gold or elixir has more, and only
                   above 500 000; this is what the launcher uses
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2

from coc_advisor import upgrade, wallctl
from coc_advisor.device.adb import Adb, AdbError
from coc_advisor.device.emulator import COC_PACKAGE, EmulatorDevice
from coc_advisor.safety import Aborted, KillSwitch
from coc_advisor.vision.digits import DigitBank

HERE = Path(__file__).resolve().parent.parent
LOST = wallctl.LOST


def log(message: str) -> None:
    print(message, flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pay", default="elixir",
                    choices=["elixir", "gold", "auto"])
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--min-storage", type=int, default=wallctl.MIN_STORAGE,
                    help="con --pay auto, non toccare una riserva sotto questa")
    ap.add_argument("--yes", action="store_true", help="spendi davvero")
    args = ap.parse_args()

    shots = HERE / "captures"
    shots.mkdir(exist_ok=True)

    def save(frame, name):
        path = shots / f"ciclo-{name}-{time.strftime('%H%M%S')}.png"
        cv2.imwrite(str(path), frame)
        return path

    bank = DigitBank.load(HERE / "src/coc_advisor/vision/digits.npz")
    try:
        adb = Adb()
        adb.ensure_connected()
        if not adb.is_in_front(COC_PACKAGE):
            # Not "is it running" -- running is not enough. MEmu drops a Play
            # Store advert over the game, which stays running behind it and
            # ignores every tap.
            log("Clash of Clans non e' in primo piano: lo porto avanti")
            adb.launch(COC_PACKAGE)
            time.sleep(12)
            if not adb.is_in_front(COC_PACKAGE):
                log(f"in primo piano c'e' {adb.foreground_package() or '?'}")
                return LOST
        device = EmulatorDevice(adb)
    except AdbError as exc:
        log(f"ADB: {exc}")
        return LOST

    if not args.yes:
        log("PROVA A VUOTO: nessuna risorsa verra' spesa (aggiungi --yes)\n")

    code = upgrade.OK
    with KillSwitch() as kill:
        try:
            for turn in range(args.count):
                if args.count > 1:
                    log(f"\n=== muro {turn + 1} di {args.count} ===")
                pay = args.pay
                if pay == "auto":
                    _f, balances, _b = wallctl.village_state(device, bank)
                    if balances is None:
                        log("non riconosco il villaggio")
                        return LOST
                    pay = wallctl.choose_resource(balances,
                                                  floor=args.min_storage)
                    if pay is None:
                        log(f"ne' oro ne' elisir sopra {args.min_storage:,}"
                            .replace(",", " ") + ": non tocco niente")
                        return upgrade.OK
                    log(f"pago in {pay}")
                code = wallctl.one_wall(device, bank, kill, pay, args.yes,
                                        save, log=log)
                if code != upgrade.OK:
                    break
        except Aborted:
            log("interrotto con ESC")
            return 130
    return code


if __name__ == "__main__":
    sys.exit(main())
