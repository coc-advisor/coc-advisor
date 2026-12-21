#!/usr/bin/env python
"""Attack for loot: find a village worth hitting and empty the army into it.

    village -> Battle -> Find a Match -> Attack!
            -> read the loot; Next until one clears the bar
            -> drop every filled slot in one random corner
            -> wait out the battle -> Return Home

Nothing happens without --yes. Without it the run walks up to the first
button that spends and stops there, saying what it would do.

What it costs: gold for each search, and again for every village
turned down. What it spends besides: the whole army, which is the point, and
the shield, which ends at the first attack.
"""
from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

import cv2

from coc_advisor import battlectl, panelctl
from coc_advisor.device.adb import Adb, AdbError
from coc_advisor.device.emulator import COC_PACKAGE, EmulatorDevice
from coc_advisor.safety import Aborted, KillSwitch
from coc_advisor.vision.battle import find_return_home, read_loot, troop_slots
from coc_advisor.vision.digits import DigitBank
from coc_advisor.vision.resources import read_counters

HERE = Path(__file__).resolve().parent.parent
OK, NO_VILLAGE, LOST, REPORT_ONLY = 0, 11, 12, 10


def log(message: str) -> None:
    print(message, flush=True)


def money(value: int | None) -> str:
    return f"{value:,}".replace(",", " ") if value is not None else "?"


def balances(device, bank) -> dict[str, int | None]:
    return {r.resource: r.amount for r in read_counters(device.screenshot(), bank)}


def wait_for(device, bank, test, *, seconds: float, kill, every: float = 4.0):
    """Poll until `test` passes, and say what was on screen if it never does."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        frame = device.screenshot()
        if test(frame):
            return frame
        kill.sleep(every)
    return None


def one_attack(device, bank, kill, limits, *, yes: bool, save) -> int:
    frame = device.screenshot()
    if panelctl.look(frame, bank).name != "villaggio":
        log("non sono sul villaggio: premo Indietro e riprovo")
        device.back()
        kill.sleep(3)
        frame = device.screenshot()
        if panelctl.look(frame, bank).name != "villaggio":
            log("non riesco a tornare al villaggio")
            return LOST
    before = {r.resource: r.amount for r in read_counters(frame, bank)}
    log(f"saldi: oro {money(before.get('gold'))}  "
        f"elisir {money(before.get('elixir'))}")

    if not yes:
        log("\nPROVA A VUOTO: il prossimo click sarebbe Battle, poi "
            "'Find a Match', che costa oro.")
        log(f"  soglie: oro {money(limits.gold)} o elisir {money(limits.elixir)}")
        log("  aggiungi --yes per procedere davvero.")
        return REPORT_ONLY

    log("apro il menu battaglia")
    device.press(*battlectl.BATTLE_BUTTON)
    kill.sleep(3.5)
    log("ricerca avversario")
    device.press(*battlectl.FIND_MATCH)
    kill.sleep(5.0)
    log("premo Attack!")
    device.press(*battlectl.ATTACK_NOW)

    found = wait_for(device, bank,
                     lambda f: battlectl.on_attack_screen(f, bank),
                     seconds=60, kill=kill)
    if found is None:
        log("la schermata d'attacco non e' comparsa")
        return LOST

    loot = battlectl.find_village(device, bank, limits, kill=kill, log=log)
    if loot is None:
        return NO_VILLAGE

    corner = battlectl.pick_corner()
    log(f"attacco. angolo scelto: {corner}")
    emptied = battlectl.deploy_everything(device, corner, kill=kill, log=log)
    log(f"schierati {emptied} slot")
    save(device.screenshot(), "schierato")

    log("aspetto la fine della battaglia")
    # Wait for the button itself, not for the battle to look finished. The
    # two are not the same moment: the loot panel and the troop bar both go
    # before the result screen has finished arriving.
    #
    # The battle does not end on its own while spells are left unused, so
    # this wait is usually the full three minutes, and the event menu can
    # appear anywhere in it. Clearing it here as well as during the
    # deployment means it is never left sitting on screen.
    def finished(frame):
        if battlectl.clear_event_menu(device, log=log, frame=frame):
            return False
        return find_return_home(frame) is not None

    done = wait_for(device, bank, finished, seconds=300, kill=kill, every=8.0)
    if done is None:
        log("la schermata di fine battaglia non e' comparsa")
        return LOST
    save(done, "esito")
    log("torno al villaggio")
    if not battlectl.go_home(device, bank, kill=kill, log=log):
        log("non sono tornato al villaggio")
        return LOST
    home = device.screenshot()
    after = {r.resource: r.amount for r in read_counters(home, bank)}
    for name in ("gold", "elixir"):
        was, now = before.get(name), after.get(name)
        if was is not None and now is not None:
            log(f"  {name}: {money(was)} -> {money(now)}  "
                f"({now - was:+,})".replace(",", " "))
    return OK


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--min-gold", type=int, default=400_000)
    ap.add_argument("--min-elixir", type=int, default=400_000)
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--yes", action="store_true", help="attacca davvero")
    args = ap.parse_args()

    shots = HERE / "captures"
    shots.mkdir(exist_ok=True)

    def save(frame, name):
        path = shots / f"att-{name}-{time.strftime('%H%M%S')}.png"
        cv2.imwrite(str(path), frame)
        return path

    bank = DigitBank.load(HERE / "src/coc_advisor/vision/digits.npz")
    limits = battlectl.Thresholds(args.min_gold, args.min_elixir)
    try:
        adb = Adb()
        adb.ensure_connected()
        if not adb.is_in_front(COC_PACKAGE):
            log("porto Clash of Clans in primo piano")
            adb.launch(COC_PACKAGE)
            time.sleep(12)
        device = EmulatorDevice(adb)
    except AdbError as exc:
        log(f"ADB: {exc}")
        return LOST

    code = OK
    with KillSwitch() as kill:
        try:
            for turn in range(args.count):
                if args.count > 1:
                    log(f"\n=== attacco {turn + 1} di {args.count} ===")
                code = one_attack(device, bank, kill, limits,
                                  yes=args.yes, save=save)
                if code not in (OK,):
                    break
                if turn + 1 < args.count:
                    pause = random.uniform(20, 45)
                    log(f"pausa di {pause:.0f}s")
                    kill.sleep(pause)
        except Aborted:
            log("interrotto con ESC")
            return 130
    return code


if __name__ == "__main__":
    sys.exit(main())
