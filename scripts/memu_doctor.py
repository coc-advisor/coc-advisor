"""Check the emulator transport end to end, without touching anything.

Reads only: connects, measures the screen, grabs a frame, and runs every
reader we have against it. This is the first thing to run after moving to
ADB, because it answers the one question that decides whether the rest of
the project carries over -- does the digit bank, trained at 1297x729 on the
desktop window, still read numbers at the emulator's 1600x900?

    python scripts/memu_doctor.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import cv2

from coc_advisor import panelctl
from coc_advisor.device.adb import Adb, AdbError, EXPECTED_SIZE
from coc_advisor.device.emulator import EmulatorDevice
from coc_advisor.vision.builders import read_builders
from coc_advisor.vision.digits import DigitBank
from coc_advisor.vision.popup import read_popup
from coc_advisor.vision.resources import read_counters

BANK = Path("src/coc_advisor/vision/digits.npz")
CAPTURES = Path("captures")


def money(value) -> str:
    return "?" if value is None else f"{value:,}".replace(",", " ")


def main() -> int:
    adb = Adb()
    print(f"adb:    {adb.path}")
    print(f"target: {adb.serial}")
    try:
        adb.ensure_connected()
    except AdbError as exc:
        print(f"\n{exc}")
        return 2
    print("connesso.")

    device = EmulatorDevice(adb)
    width, height = device.size
    print(f"schermo: {width}x{height}", end="")
    if (width, height) != EXPECTED_SIZE:
        print(f"   ATTENZIONE: atteso {EXPECTED_SIZE[0]}x{EXPECTED_SIZE[1]}")
        print("  Imposta MEmu su 1600x900, 300 DPI, e riavvialo.")
    else:
        print("   (come atteso)")

    running = device.game_is_running()
    print(f"Clash of Clans in esecuzione: {'si' if running else 'NO'}")
    if not running:
        print("  Avvialo nell'emulatore e rilancia.")
    print(f"app in primo piano: {adb.foreground_package() or '?'}")

    started = time.perf_counter()
    frame = device.screenshot()
    elapsed = (time.perf_counter() - started) * 1000
    CAPTURES.mkdir(exist_ok=True)
    path = CAPTURES / f"memu-{time.strftime('%H%M%S')}.png"
    cv2.imwrite(str(path), frame)
    print(f"\ncattura: {frame.shape[1]}x{frame.shape[0]} in {elapsed:.0f} ms -> {path}")

    bank = DigitBank.load(BANK)
    print(f"banco cifre: {bank.summary()}")

    print("\n--- quello che i lettori vedono a questa risoluzione ---")
    counters = read_counters(frame, bank)
    if counters:
        for row in counters:
            print(f"  {row.resource:12} {money(row.amount):>14}  conf={row.confidence:.2f}")
    else:
        print("  nessun contatore trovato")

    print(f"  {read_builders(frame, bank).describe()}")

    popup = read_popup(frame, bank)
    print(f"  popup: {len(popup.buttons)} pulsanti"
          + (f", firma muro: {popup.looks_like_wall}" if popup.buttons else ""))

    print(f"  schermata: {panelctl.look(frame, bank).name}")
    print(f"  pulsante Costruisci atteso a: {panelctl.build_button(device)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
