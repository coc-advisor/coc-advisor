#!/usr/bin/env python
"""The loop the launcher runs: attack, upgrade walls, and keep going.

Started with the settings already decided -- they are command-line
arguments, not something to change while it runs. To change them, stop it
and start it again; that is the whole bargain, and it keeps the loop from
having to reason about a target that moves underneath it.

On start it restarts Clash of Clans, so the first screen is known rather
than guessed, then runs its checks and reports each one. After that, each
round:

    watchdog back to the village
    -> one wall, if walls are on and a storage is above the floor
    -> one attack, if attacking is on
    -> a pause of a minute or two

Nothing spends without --yes.
"""
from __future__ import annotations

import argparse
import random
import sys
import time
import traceback
from contextlib import contextmanager
from pathlib import Path

import cv2

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "src"))

from coc_advisor import (battlectl, bbattack, darkctl, diario, edrag, panelctl,
                         sveglia, upgrade, wallctl, watchdog)
from coc_advisor.vision import builderbase as bb
from coc_advisor.device import memu
from coc_advisor.device.adb import Adb, AdbError, NoPicture
from coc_advisor.device.emulator import COC_PACKAGE, EmulatorDevice
from coc_advisor.safety import Aborted, KillSwitch
from coc_advisor.vision.battle import (find_return_home, find_speed_1x,
                                        read_loot, troop_slots)
from coc_advisor.vision.builders import find_build_button, read_builders
from coc_advisor.vision.dialog import system_dialog
from coc_advisor.vision.digits import DigitBank
from coc_advisor.vision.resources import read_counters

# Between two rounds. Was 45-110 s; the user (17/12) sees no reason for more
# than half a minute, and the long breaks already cover looking human.
PAUSE_MIN, PAUSE_MAX = 5.0, 20.0
UNSURE = 20          # upgrade's "clicked, but could not read the balance"
# Above this, one wall a round cannot keep up with the attacks: every
# attack brings more than a wall costs, and a full storage throws the rest
# of the loot away. So walls go one after another until that resource is
# back down to --min-storage.
BURST_ABOVE = 8_000_000
FARM_ROUNDS = 10
BURST_MAX = 40       # walls in one burst at most, whatever the counters say
# --pause-auto: every one to three hours, once the round in hand is over, the
# game is closed for ten to twenty-five minutes and then opened again. Both
# drawn at random each time. Nothing is touched while it is closed.
BREAK_EVERY = (60 * 60, 3 * 60 * 60)
MAX_ERRORS = 3       # rounds in a row that may fail before the run stops

# Rounds in a row that did nothing before we stop and ask where we are.
# A round does nothing often enough on its own -- no wall within reach, no
# village worth attacking -- so a single one means little. Three in a row
# with neither a wall nor an attack is the shape of a bot standing in the
# wrong village, and that is worth one screenshot to rule out.
IDLE_BEFORE_CHECK = 3

BREAK_LENGTH = (10 * 60, 25 * 60)
LOG_DIR = HERE / "stato"

# Everything the runner says also goes to stato/log-<date>.txt, with the
# time in front. The launcher only shows it in its window, and once the
# window is closed what happened during an attack is gone -- which is how a
# failed attack once had to be diagnosed from a screenshot alone.
_log_file = None


def open_log():
    global _log_file
    LOG_DIR.mkdir(exist_ok=True)
    path = LOG_DIR / f"log-{time.strftime('%Y-%m-%d')}.txt"
    _log_file = open(path, "a", encoding="utf-8")
    return path


def log(message: str = "") -> None:
    print(message, flush=True)
    if _log_file is not None:
        stamp = time.strftime("%H:%M:%S")
        for line in str(message).splitlines() or [""]:
            _log_file.write(f"{stamp}  {line}\n")
        _log_file.flush()


def money(value) -> str:
    return f"{value:,}".replace(",", " ") if value is not None else "?"


_gems: int | None = None


def note_gems(balances) -> None:
    """Write the gems down at every reading, and say so loudly if they fell.

    The bot never means to spend one. On 23/12 it did, 500 of them, and it
    took the old captures to find out when.
    """
    global _gems
    now = (balances or {}).get("gems")
    if now is None:
        return
    if _gems is not None and now < _gems:
        log(f"   ATTENZIONE: gemme calate, {money(_gems)} -> {money(now)} "
            f"({now - _gems:+}). Il bot non dovrebbe mai spenderne.")
    elif now != _gems:
        log(f"   gemme: {money(now)}")
    _gems = now


# -- the checks -----------------------------------------------------------

def report(name: str, good: bool, detail: str = "") -> bool:
    """One line of the start-up checks, and the answer it carries."""
    log(f"   [{'OK ' if good else 'NO '}] {name}"
        + (f" -- {detail}" if detail else ""))
    return good


def checks(adb, device, bank, *, restart: bool) -> bool:
    """Prove the whole chain works before touching anything that matters.

    Reading, tapping and recognising are each tested in turn, because each
    has failed on its own at some point: a blank screencap, a tap the game
    ignored, a counter read off the wrong row.
    """
    ok = True
    width, height, right = adb.check_size()
    ok &= report("risoluzione 1600x900", right, f"{width}x{height}")

    if restart:
        log("   riavvio Clash of Clans per partire da una schermata nota")
        diario.add(diario.RIAVVII)
        if not watchdog.restart_game(adb, device, bank, log=log):
            report("Clash of Clans al villaggio", False)
            return False
    ok &= report("Clash of Clans in primo piano", adb.is_in_front(COC_PACKAGE),
                 adb.foreground_package() or "?")

    try:
        frame = device.screenshot()
        ok &= report("cattura dello schermo", frame is not None,
                     f"{frame.shape[1]}x{frame.shape[0]}")
    except AdbError as exc:
        return report("cattura dello schermo", False, str(exc))

    if not watchdog.rescue(device, adb, bank, log=log):
        return report("villaggio raggiunto", False)
    frame = device.screenshot()
    ok &= report("villaggio riconosciuto", True)

    # Which of the two villages, before anything is read off the HUD: the
    # counters, the builders and the walls all mean something else over
    # there. Counting builders used to decide this and got it wrong -- on
    # 20/12 it found three where it expected at most two, the Builder Base
    # passed for home, and the bot spent two rounds hunting walls that
    # were not there. The HUD says it plainly: gems high up and no dark
    # elixir is the Builder Base.
    where = bb.which_village(frame)
    if where == bb.BUILDER:
        log("   sono nella Base del Costruttore: torno al villaggio "
            "principale")
        with KillSwitch(hold_seconds=ESC_HOLD) as kill:
            reach_home_village(device, adb, kill)
        frame = device.screenshot()
        where = bb.which_village(frame)
    ok &= report("villaggio principale (non la Base del Costruttore)",
                 where != bb.BUILDER,
                 "sei nella Base del Costruttore e non sono riuscito a "
                 "tornare indietro: prendi la barca in alto a destra, "
                 "oppure accendi \"Attacco nel secondo villaggio\" nel "
                 "launcher" if where == bb.BUILDER else "")

    balances = {r.resource: r.amount for r in read_counters(frame, bank)}
    legible = [n for n in ("gold", "elixir") if balances.get(n) is not None]
    ok &= report("lettura delle risorse", len(legible) == 2,
                 "  ".join(f"{n}={money(balances.get(n))}"
                           for n in ("gold", "elixir", "dark_elixir", "gems")))
    note_gems(balances)

    builders = read_builders(frame, bank)
    ok &= report("lettura dei costruttori", builders is not None,
                 builders.describe() if builders else "illeggibili")

    ok &= report("pulsante Costruisci trovato",
                 find_build_button(frame) is not None)

    # A restart puts the camera back to the game's default, which is zoomed
    # in, and the zoom carries over from the village into the attack. Widen
    # it here, where the pinch is known to work, and say how far it moved.
    pinches = device.zoom_out(log=log)
    ok &= report("zoom indietro al massimo", True, f"{pinches} pizzichi")

    # The one test that presses something: open the panel and shut it. It
    # spends nothing and proves the taps are reaching the game, which is
    # the single failure that wasted most of a day early on.
    with KillSwitch(hold_seconds=ESC_HOLD) as kill:
        panel_x, opened = panelctl.open_panel(device, bank, kill=kill)
        # The panel being there is the proof, not how many rows can be
        # read: filtered to dark elixir it held two heroes, the row reader
        # found too little, and the check failed a panel that was open.
        touched = panel_x is not None or bool(
            panelctl.panel_is_open(opened, bank))
        ok &= report("il gioco risponde ai tocchi", touched,
                     "pannello Costruisci aperto e richiuso")
        if touched:
            wallctl.close_panel(device, bank, kill, log=log)
    return bool(ok)


# -- the round ------------------------------------------------------------

def builder_checks(adb, device, bank, kill) -> bool:
    """The start-up checks for a run that works in the Builder Base.

    The ordinary checks cannot be reused: they insist on the main village,
    on dark elixir and on the Build panel, and every one of those would
    fail here on purpose. What has to be true instead is short -- ADB
    answers, the screen can be read, and we are standing in the Builder
    Base or can get there by boat.
    """
    ok = True
    width, height, right = adb.check_size()
    ok &= report("risoluzione 1600x900", right, f"{width}x{height}")
    try:
        frame = device.screenshot()
        ok &= report("cattura dello schermo", frame is not None,
                     f"{frame.shape[1]}x{frame.shape[0]}")
    except AdbError as exc:
        return report("cattura dello schermo", False, str(exc))

    if not report("Clash of Clans aperto", open_game(adb, device, bank)):
        return False
    reached = reach_builder_base(device, kill)
    ok &= report("Base del Costruttore raggiunta", reached,
                 "" if reached else "ne' il villaggio principale ne' il "
                                    "secondo: guarda lo schermo")
    if not reached:
        return False

    pinches = device.zoom_out(log=log)
    ok &= report("zoom indietro al massimo", True, f"{pinches} pizzichi")
    ok &= report("pulsante d'attacco al suo posto", True,
                 f"asce a {bbattack.BATTLE_BUTTON}")
    return bool(ok)


def dark_round(what, device, bank, kill, args, save) -> None:
    """A look at the pets or the laboratory, if due. Then on with the round."""
    if not what.is_due():
        return
    outcome, spent = darkctl.one_upgrade(
        what, device, bank, kill, args.yes, save, log=log)
    what.looked(outcome)
    if spent > 0:
        diario.add(diario.NERO_SPESO, spent)


def one_wall_round(device, adb, bank, kill, args, save) -> None:
    _frame, balances, _b = wallctl.village_state(device, bank)
    if balances is None:
        log("   non riconosco il villaggio, chiamo il cane da guardia")
        if rescue_home(device, adb, bank, kill):
            diario.add(diario.RECUPERI)
        return
    note_gems(balances)
    pay = wallctl.choose_resource(balances, floor=args.min_storage)
    if pay is None:
        log(f"   muri saltati per scelta: oro {money(balances.get('gold'))} "
            f"ed elisir {money(balances.get('elixir'))} non superano i "
            f"{money(args.min_storage)} da lasciare in cassa")
        return

    # The burst: every resource above BURST_ABOVE goes down to the floor,
    # one wall after another. The other one is left alone.
    burst_above = getattr(args, "raffica_sopra", BURST_ABOVE)
    burst = {name for name in ("gold", "elixir")
             if (balances.get(name) or 0) > burst_above}
    if burst:
        names = " e ".join("oro" if n == "gold" else "elisir" for n in sorted(burst, reverse=True))
        log(f"   {names} sopra {money(burst_above)}: muri di seguito "
            f"finche' non torna a {money(args.min_storage)}")
    walls = 0
    while True:
        if burst:
            pay = wallctl.choose_resource(
                {n: balances.get(n) for n in burst}, floor=args.min_storage)
            if pay is None:
                log(f"   raffica finita: {walls} muri")
                return
        after = one_wall(device, bank, kill, args, save, pay, balances.get(pay))
        if not burst or not args.yes:
            return
        if after is None:
            log(f"   raffica interrotta dopo {walls} muri: "
                f"l'ultimo non e' andato o il saldo non si legge")
            return
        walls += 1
        balances = after
        if walls >= BURST_MAX:
            log(f"   raffica fermata a {BURST_MAX} muri, riprendo al prossimo giro")
            return
        if time_is_up(getattr(args, "stop_at", None)):
            log(f"   timer scaduto: chiudo la raffica a {walls} muri")
            return
        kill.check("raffica di muri")
        if pause_point(args, kill):
            return              # the balances are old: the next round reads them


def one_wall(device, bank, kill, args, save, pay, before):
    """One wall paid in `pay`. The balances after it if it was counted."""
    log(f"   muro, pago in {pay} (ne ho {money(before)})")
    code = wallctl.one_wall(device, bank, kill, pay, args.yes, save, log=log,
                            floor=args.min_storage)
    # Pressing a row in the Build panel flies the camera to that wall and
    # zooms in on it, and it stays that way after the panel shuts. Zoomed
    # in, the village is not recognised as the village; widen it now
    # rather than leave the next round to the watchdog.
    device.zoom_out(log=log)
    # UNSURE: the confirm was pressed for the right amount, but the panel
    # hid the counters. With the panel shut and the view widened the
    # balance can be read now, and it settles the question.
    if args.yes and code in (upgrade.OK, UNSURE):
        _f, after, _bb = wallctl.village_state(device, bank)
        spent = None
        if after and after.get(pay) is not None and before is not None:
            spent = before - after[pay]
        if code == upgrade.OK or (spent and spent > 0):
            diario.add(diario.MURI)
            if spent and spent > 0:
                diario.add(diario.SPESO, spent)
            log(f"   muro migliorato (speso {money(spent)} {pay})")
            # Only a balance that went down is worth carrying on from.
            return after if spent and spent > 0 else None
        log("   esito incerto e " + (
            "il saldo non si rilegge" if spent is None
            else f"saldo {pay} invariato") + ": non lo conto")
    elif code != upgrade.OK:
        log(f"   niente muro questa volta (codice {code})")
    return None


def time_is_up(stop_at: float | None) -> bool:
    return stop_at is not None and time.time() >= stop_at


# The launcher's Pausa button: it leaves this file, and takes it away again on
# Riprendi. The bot looks for it only where stopping does no harm -- between
# two rounds, two walls, or the walls and the attack -- so a battle under way
# is always played to the end.
PAUSE_FILE = HERE / "stato" / "pausa"
ESC_HOLD = 2.0      # seconds: a passing ESC in another window is not a stop
PAUSED = "in pausa: premi Riprendi per continuare"
RESUMED = "fine della pausa, riprendo"


# Left alone this long the game disconnects ("Anyone there?").
IDLE_DISCONNECT = 4 * 60


def pause_point(args, kill) -> float:
    """Wait here while the user keeps the bot paused. Seconds waited, or 0."""
    if not PAUSE_FILE.exists():
        return 0.0
    since = time.monotonic()
    clock = getattr(args, "clock", None)
    if clock is not None:
        clock.tick()
    log(PAUSED)
    wallctl.forget_filter()             # whoever paused may play meanwhile
    while PAUSE_FILE.exists():
        kill.sleep(0.5)
        if time_is_up(getattr(args, "stop_at", None)):
            break                       # the timer goes on counting
    if clock is not None:
        clock.skip()                    # a pause is not play time
    log(RESUMED)
    return max(time.monotonic() - since, 0.1)


def break_would_outlast(stop_at: float | None) -> bool:
    """No point shutting the game for a break the timer ends anyway."""
    return stop_at is not None and time.time() + BREAK_LENGTH[1] >= stop_at


def next_break_at() -> float:
    return time.time() + random.uniform(*BREAK_EVERY)


def take_break(adb, device, bank, kill, *, with_emulator: bool = True) -> None:
    """Close down, wait, come back. Only ever between two rounds.

    With `with_emulator` the whole of MEmu goes down, not just the game.
    Nothing is happening during a break, so it costs only the minute the
    emulator takes to boot afterwards, and it clears whatever MEmu has
    piled up over hours of screenshots and injected touches -- which is
    where the ADB failures that end a run overnight appear to start.

    If the emulator refuses to come back the round that follows will find
    nothing and the watchdog will say so; we do not press on quietly.
    """
    length = random.uniform(*BREAK_LENGTH)
    until = time.strftime("%H:%M", time.localtime(time.time() + length))
    what = "MEmu" if with_emulator else "Clash of Clans"
    log(f"   pausa automatica: chiudo {what} per {length / 60:.0f} "
        f"minuti, fino alle {until}")
    if with_emulator:
        memu.stop(adb, log=log)
    else:
        adb.force_stop(COC_PACKAGE)
    kill.sleep(length)
    log(f"   fine della pausa automatica: riapro {what}")
    if with_emulator and not memu.start(adb, log=log):
        log("   MEmu non e' tornato su: riprovo una volta")
        if not memu.restart(adb, log=log):
            log("   MEmu resta giu': il prossimo giro non trovera' nulla")
            return
    if with_emulator:
        # The emulator is a new one as far as ADB is concerned.
        try:
            device.connect()
        except AdbError as exc:
            log(f"   non riesco a riagganciare l'emulatore: {exc}")
            return
    log("   riapro Clash of Clans")
    if not watchdog.restart_game(
            adb, device, bank, log=log,
            after=lambda: ensure_home_village(device, adb, kill)):
        log("   il villaggio non e' tornato: ci pensa il cane da guardia "
            "al prossimo giro")


def restart_emulator(adb, device, bank, kill) -> None:
    """No photo comes out any more: close MEmu, open it again, and the game.

    Whatever goes wrong here is left to the next round, which counts it.
    """
    log("   non vedo piu' lo schermo: riavvio MEmu")
    try:
        if not memu.restart(adb, log=log):
            return
        device.connect()
        watchdog.restart_game(
            adb, device, bank, log=log,
            after=lambda: ensure_home_village(device, adb, kill))
    except AdbError as exc:
        log(f"   dopo il riavvio di MEmu: {exc}")


def open_game(adb, device, bank) -> bool:
    """Bring Clash of Clans up if something else is on the screen.

    The watchdog does this for the main village. A run in the Builder Base
    does not go through it, and on 22/12 one started with MEmu off, booted
    it, and then looked for the village on Android's home screen.
    """
    for _try in range(2):
        if adb.is_in_front(COC_PACKAGE):
            return True
        log("   Clash of Clans non e' aperto: lo apro")
        watchdog.restart_game(adb, device, bank, log=log)
    return adb.is_in_front(COC_PACKAGE)


def reach_builder_base(device, kill) -> bool:
    """Make sure we are standing in the Builder Base, boat ride included."""
    for _try in range(3):
        where = bb.which_village(device.screenshot())
        if where == bb.BUILDER:
            return True
        if where == bb.HOME:
            # Widen the view first: the boat stands on the shore, and from
            # close in it is often off screen entirely.
            device.zoom_out(log=log)
            boat = bb.find_boat(device.screenshot())
            if boat is None:
                log("   non vedo la barca per il secondo villaggio: "
                    "non tocco nulla")
                return False
            log(f"   prendo la barca per la Base del Costruttore {boat}")
            device.press(*boat)
            deadline = time.time() + bb.BOAT_WAIT
            while time.time() < deadline:
                kill.sleep(3.0)
                if bb.which_village(device.screenshot()) == bb.BUILDER:
                    device.zoom_out(log=log)
                    return True
            continue
        # Neither village: a window is over the HUD. Close it and look again.
        bbattack.go_home(device, kill, log=log, limit=20.0)
    return bb.which_village(device.screenshot()) == bb.BUILDER


# Scrolling the Builder Base towards the boat home. The boat moors in the
# far corner and most views do not reach it; each of these drags the map
# down and left, which walks the camera up and right towards it. They add
# up on purpose -- the game stops the view at the edge of the map, which
# is where the boat is.
LOOK_FOR_BOAT = ((-350, 150), (-250, 100), (-350, 250), (-200, 200),
                 (-400, 50), (-300, 300))


def reach_home_village(device, adb, kill) -> bool:
    """From the Builder Base back to the main village, by boat.

    The bot used to stop here and ask to be carried back by hand. The boat
    is found by its picture: when it is not on screen the view is scrolled
    and the question asked again, and nothing is ever tapped on a guess.
    """
    device.zoom_out(log=log)
    looks = (None,) + LOOK_FOR_BOAT      # look first, then scroll and look
    for move in looks:
        if move is not None:
            adb.swipe(800, 420, 800 + move[0], 420 + move[1], 500)
            kill.sleep(1.6)
        frame = device.screenshot()
        if bb.which_village(frame) == bb.HOME:
            return True
        boat = bb.find_boat_back(frame)
        if boat is None:
            continue
        log(f"   prendo la barca per il villaggio principale {boat}")
        device.press(*boat)
        deadline = time.time() + bb.BOAT_WAIT
        while time.time() < deadline:
            kill.sleep(3.0)
            if bb.which_village(device.screenshot()) == bb.HOME:
                device.zoom_out(log=log)
                return True
        log("   la barca non mi ha portato via: continuo a cercarla")
    log("   non trovo la barca per tornare al villaggio principale")
    return False


def work_done() -> tuple:
    """Walls and attacks so far today -- the mark of a round that did work."""
    today = diario.today()
    return (today.get(diario.MURI, 0), today.get(diario.ATTACCHI, 0))


def say_where_we_are(device, adb, kill, *, rounds: int) -> None:
    """After a run of empty rounds, name the village out loud."""
    log(f"   {rounds} giri di fila senza fare nulla: guardo in che "
        f"villaggio sono")
    where = bb.which_village(device.screenshot())
    if where == bb.HOME:
        log("   sono nel villaggio principale, quindi e' il villaggio a non "
            "offrire nulla: vado avanti")
        return
    if where is None:
        log("   non riesco a leggere la HUD: non indovino, riprovo al "
            "prossimo giro")
        return
    log("   ERRORE: sono nella Base del Costruttore, ecco perche' non "
        "trovo ne' muri ne' avversari")
    ensure_home_village(device, adb, kill)


def ensure_home_village(device, adb, kill) -> bool:
    """Check we are in the main village, and sail back if we are not.

    The watchdog calls this after every restart. The game reopens wherever
    it was last left, and the Builder Base passes every test the watchdog
    makes: same HUD, same Build button. On 20/12 another device came into
    the village, the bot waited its six minutes, restarted -- and the game
    came back in the second village. Thirty-one rounds later it had found
    no wall and no attack screen, because neither is where it looks there.

    An unreadable HUD is not an answer: a window over the counters reads as
    neither village, and sailing on a guess is how the bot taps grass. So
    that case is left alone and the next round asks again.
    """
    where = bb.which_village(device.screenshot())
    if where != bb.BUILDER:
        return True
    log("   il gioco e' tornato nella Base del Costruttore: prendo la barca")
    if reach_home_village(device, adb, kill):
        log("   sono di nuovo nel villaggio principale")
        return True
    log("   non riesco a tornare al villaggio principale")
    return False


class Disconnected(Exception):
    """One of the game's grey boxes came up: nothing else can be done."""


def stop_at_dialog(frame) -> None:
    what = system_dialog(frame)
    if what is not None:
        raise Disconnected(what)


@contextmanager
def frames_checked(device, by):
    """Every screenshot goes through `by` in here; None checks nothing.

    On 22/12 the user came in from the phone while the bot was looking for
    walls, and it went on tapping until the end of the phase: the box was
    only looked for between one phase and the next. Now any photo that shows
    it ends the round. The watchdog and the wait for a battle's end know the
    box themselves, so they run with the check off.
    """
    before = getattr(device, "on_frame", None)
    device.on_frame = by
    try:
        yield
    finally:
        device.on_frame = before


def rescue_home(device, adb, bank, kill) -> bool:
    """The watchdog, told which village we mean to come back to."""
    with frames_checked(device, None):
        return watchdog.rescue(
            device, adb, bank, log=log, kill=kill,
            after=lambda: ensure_home_village(device, adb, kill))


def one_builder_round(device, adb, bank, kill, args, save) -> bool:
    """One attack in the Builder Base. True if the elixir farm did one and
    the village was seen again after it: the next can start at once."""
    if not args.yes:
        log("   attacco al secondo villaggio saltato: prova a vuoto (serve --yes)")
        return False
    if getattr(args, "strategia_costruttore", "streghe") == "elisir":
        # main() has just seen the Builder Base, no need to ask again.
        done = bbattack.farm_round(device, kill, log=log, at_home=True,
                                   save=save if args.foto else None)
        if done is None:
            return False
        diario.add(diario.ATTACCHI)
        diario.add(diario.ATTACCHI_COSTRUTTORE)
        log("   attacco chiuso con la resa" if done["resa"]
            else "   attacco finito senza resa")
        return done["casa"]
    if not reach_builder_base(device, kill):
        log("   non sono riuscito a raggiungere la Base del Costruttore")
        return False
    done = bbattack.one_round(device, kill, log=log, save=save if args.foto else None)
    if done is None:
        return False
    diario.add(diario.ATTACCHI)
    diario.add(diario.ATTACCHI_COSTRUTTORE)
    log(f"   attacco finito: {done['streghe']} streghe e {done['eroe']} eroi "
        f"in {done['meta']} meta'")
    return False


def one_attack_round(device, adb, bank, kill, args, save) -> None:
    _frame, before, _b = wallctl.village_state(device, bank)
    if before is None:
        if rescue_home(device, adb, bank, kill):
            diario.add(diario.RECUPERI)
        return
    note_gems(before)
    if not args.yes:
        log("   attacco saltato: prova a vuoto (serve --yes)")
        return

    limits = battlectl.Thresholds(args.min_gold, args.min_elixir)

    # Widen the view on the village before searching. The camera's zoom
    # carries over into the attack screen, and a restart resets it to
    # zoomed in: a run that opened that way tapped the enemy's defences
    # instead of the grass around them and deployed nothing. The pinch is
    # proven on the village; deploy_everything pinches again in the battle
    # as a second guard.
    device.zoom_out(log=log)

    log("   ricerca avversario")
    device.press(*battlectl.BATTLE_BUTTON)
    kill.sleep(3.5)
    device.press(*battlectl.FIND_MATCH)
    kill.sleep(5.0)
    device.press(*battlectl.ATTACK_NOW)

    deadline = time.time() + 60
    # Every second here comes off the search countdown, so look often and do
    # not take a second frame to confirm what the first one said.
    while not (there := battlectl.on_attack_screen(device.screenshot(), bank)):
        if time.time() >= deadline:
            break
        kill.sleep(1.0)
    if not there:
        log("   la schermata d'attacco non e' comparsa")
        if rescue_home(device, adb, bank, kill):
            diario.add(diario.RECUPERI)
        return

    loot = battlectl.find_village(
        device, bank, limits, kill=kill, log=log,
        on_skip=lambda: diario.add(diario.SCARTATI))
    if loot is None:
        log("   la schermata d'attacco e' sparita durante la ricerca")
        if rescue_home(device, adb, bank, kill):
            diario.add(diario.RECUPERI)
        return

    if args.strategia == "edrag":
        log("   attacco draghi elettrici + mongolfiere")
        done = edrag.run(device, bank, kill=kill, log=log,
                         save=save if args.foto else None)
        log(f"   schierate {done['carte']} carte")
    else:
        corner = battlectl.pick_corner()
        log(f"   attacco, angolo {corner}")
        emptied = battlectl.deploy_everything(device, corner, kill=kill, log=log)
        log(f"   schierati {emptied} slot")
    with frames_checked(device, None):
        wait_for_the_end(device, kill, args, save)

    if not rescue_home(device, adb, bank, kill):
        return
    _f, after, _bb = wallctl.village_state(device, bank)
    diario.add(diario.ATTACCHI)
    if after and before:
        for name, counter in (("gold", diario.ORO), ("elixir", diario.ELISIR)):
            was, now = before.get(name), after.get(name)
            if was is not None and now is not None:
                log(f"   {name}: {money(was)} -> {money(now)} ({now - was:+})")
                if now > was:
                    diario.add(counter, now - was)
        log(f"   elisir nero: {money(before.get('dark_elixir'))} -> "
            f"{money(after.get('dark_elixir'))}   "
            f"gemme: {money(before.get('gems'))} -> {money(after.get('gems'))}")
        was, now = before.get("dark_elixir"), after.get("dark_elixir")
        if was is not None and now is not None and now > was:
            diario.add(diario.NERO, now - was)
        note_gems(after)


def wait_for_the_end(device, kill, args, save) -> None:
    """Watch the battle until its result, its 4x button or a grey box."""
    save(device.screenshot(), "schierato")

    def finished(frame):
        if battlectl.clear_event_menu(device, log=log, frame=frame):
            return False
        return find_return_home(frame) is not None

    deadline = time.time() + 300
    shot = 0
    look_again = 8.0
    while time.time() < deadline:
        frame = device.screenshot()
        if system_dialog(frame) is not None:
            log("   il gioco si e' disconnesso durante la battaglia")
            break
        if finished(frame):
            save(frame, "esito")
            break
        speed = find_speed_1x(frame)
        if speed is not None:
            device.press(*speed)
            log("   ultimo minuto: premo 1x, la battaglia va a 4x")
            look_again = 3.0
        if args.foto:
            shot += 1
            save(frame, f"battaglia{shot:02}")
        kill.sleep(look_again)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--attacca", action="store_true")
    ap.add_argument("--attacca-costruttore", action="store_true",
                    help="attacca nella Base del Costruttore invece che nel "
                         "villaggio principale")
    ap.add_argument("--muri", action="store_true")
    ap.add_argument("--famigli", action="store_true",
                    help="migliora i famigli con l'elisir nero, uno alla volta")
    ap.add_argument("--laboratorio", action="store_true",
                    help="migliora la truppa o l'incantesimo piu' caro in "
                         "elisir nero, se il laboratorio e' libero")
    ap.add_argument("--min-gold", type=int, default=400_000)
    ap.add_argument("--min-elixir", type=int, default=400_000)
    ap.add_argument("--min-storage", type=int, default=wallctl.MIN_STORAGE)
    ap.add_argument("--giri", type=int, default=0, help="0 = senza fine")
    ap.add_argument("--no-riavvio", action="store_true")
    ap.add_argument("--yes", action="store_true", help="agisci davvero")
    ap.add_argument("--strategia", choices=("edrag", "angolo"), default="edrag",
                    help="edrag = draghi elettrici + mongolfiere in fila; "
                         "angolo = tutto in un angolo (la prima versione)")
    ap.add_argument("--strategia-costruttore", choices=("streghe", "elisir"),
                    default="streghe",
                    help="streghe = eroe e streghe notturne; elisir = una "
                         "carta e poi la resa, per l'elisir (perde trofei: "
                         "usare con --giri)")
    ap.add_argument("--raffica-sopra", type=int, default=BURST_ABOVE,
                    help="sopra questa cifra di oro o elisir: muri a raffica")
    ap.add_argument("--attesa-dispositivo", type=int, default=8,
                    choices=range(1, 31), metavar="1-30",
                    help="minuti di attesa se entra un altro dispositivo")
    ap.add_argument("--tieni-sveglio", action="store_true",
                    help="impedisce al PC di andare in sospensione mentre gira")
    ap.add_argument("--niente-memu", action="store_true",
                    help="non avviare ne' riavviare MEmu: usa quello acceso")
    ap.add_argument("--pause-auto", action="store_true",
                    help="ogni 1-3 ore chiude il gioco per 10-25 minuti")
    ap.add_argument("--ferma-dopo", type=int, default=0, metavar="MINUTI",
                    help="si ferma da solo dopo questi minuti, a giro finito "
                         "(0 = mai)")
    ap.add_argument("--chiudi-memu", action="store_true",
                    help="quando il timer scade chiude anche MEmu")
    ap.add_argument("--foto", action="store_true",
                    help="salva una cattura ogni 8 s durante la battaglia")
    args = ap.parse_args()

    # Every one of these rounds costs trophies: never without an end.
    farming = (args.attacca_costruttore
               and args.strategia_costruttore == "elisir")
    if farming and args.giri <= 0:
        args.giri = FARM_ROUNDS

    shots = HERE / "captures"
    shots.mkdir(exist_ok=True)

    def save(frame, name):
        path = shots / f"run-{name}-{time.strftime('%H%M%S')}.png"
        cv2.imwrite(str(path), frame)
        return path

    path = open_log()
    log("=" * 58)
    log(f"log anche su {path.relative_to(HERE)}")
    log(f"attacco: {'SI' if args.attacca else 'no'}    "
        f"muri: {'SI' if args.muri else 'no'}    "
        f"famigli: {'SI' if args.famigli else 'no'}    "
        f"laboratorio: {'SI' if args.laboratorio else 'no'}    "
        f"{'SPENDE DAVVERO' if args.yes else 'PROVA A VUOTO'}")
    log(f"soglie attacco: oro {money(args.min_gold)}  "
        f"elisir {money(args.min_elixir)}")
    args.stop_at = (time.time() + args.ferma_dopo * 60
                    if args.ferma_dopo > 0 else None)
    if args.stop_at:
        log(f"timer: mi fermo dopo le "
            f"{time.strftime('%H:%M', time.localtime(args.stop_at))}, a giro "
            f"finito" + (", e chiudo MEmu" if args.chiudi_memu else ""))
    if farming:
        log(f"villaggio secondario, solo elisir: {args.giri} giri con resa "
            f"(si perdono trofei)")
    log(f"muri: lascio {money(args.min_storage)} in cassa, "
        f"a raffica sopra {money(args.raffica_sopra)}")
    watchdog.OTHER_DEVICE_WAIT = args.attesa_dispositivo * 60
    if args.tieni_sveglio:
        granted = sveglia.keep_awake()
        log("sospensione del PC: " + (
            "bloccata finche' il bot gira (lo schermo resta acceso)"
            if granted else "NON bloccata, Windows ha rifiutato la richiesta"))
    log(f"altro dispositivo nel villaggio: aspetto {args.attesa_dispositivo} "
        f"minuti, poi riapro il gioco")
    log("MEmu: " + ("lo avvio io se e' spento, e lo riavvio a ogni pausa"
                    if not args.niente_memu else
                    "non lo tocco, uso quello gia' acceso"))
    next_break = next_break_at() if args.pause_auto else None
    if next_break:
        log(f"pause automatiche: SI, la prima dopo il giro che finisce "
            f"dopo le {time.strftime('%H:%M', time.localtime(next_break))}")
    log("=" * 58)

    bank = DigitBank.load(HERE / "src/coc_advisor/vision/digits.npz")
    try:
        adb = Adb()
        if not args.niente_memu and not memu.android_is_up(
                adb, tries=memu.FIRST_TRIES):
            log("\nMEmu non risponde: lo avvio prima di partire")
            memu.start(adb, log=log)
        adb.ensure_connected()
        device = EmulatorDevice(adb)
    except AdbError as exc:
        log(f"ADB non risponde: {exc}")
        return 12

    log("\ncontrolli:")
    if args.attacca_costruttore and (args.attacca or args.muri
                                     or args.famigli or args.laboratorio):
        log("attacco al secondo villaggio e lavoro nel primo non si possono "
            "fare insieme: scegline uno.")
        return 2

    if args.attacca_costruttore:
        with KillSwitch(hold_seconds=ESC_HOLD) as kill:
            passed = builder_checks(adb, device, bank, kill)
    else:
        passed = checks(adb, device, bank, restart=not args.no_riavvio)
    if not passed:
        log("\nun controllo non e' passato: non parto.")
        return 12
    log("\ntutti i controlli passati.\n")

    if not (args.attacca or args.muri or args.famigli or args.laboratorio
            or args.attacca_costruttore):
        log("nessuna funzione attiva: non c'e' niente da fare.")
        return 0

    turn = 0
    errors = 0
    idle = 0
    straight_on = False         # farming, and the last round ended at home
    clock = args.clock = diario.WorkClock()
    with KillSwitch(hold_seconds=ESC_HOLD) as kill:
        try:
            while args.giri == 0 or turn < args.giri:
                paused = pause_point(args, kill)
                if paused and time_is_up(args.stop_at):
                    log("timer scaduto: mi fermo qui.")
                    if args.chiudi_memu:
                        memu.stop(adb, log=log)
                    return 0
                turn += 1
                log(f"--- giro {turn} ---")
                farmed = False
                try:
                    if straight_on and not paused:
                        pass            # seen a moment ago: no photos to spare
                    elif args.attacca_costruttore:
                        # The watchdog knows the main village and would walk us
                        # out of this one looking for it. So after a long pause
                        # the disconnected game is restarted here.
                        if system_dialog(device.screenshot()) is not None:
                            # Knows how long to leave another device alone.
                            watchdog.rescue(device, adb, bank, log=log, kill=kill)
                        elif paused >= IDLE_DISCONNECT:
                            watchdog.restart_game(adb, device, bank, log=log)
                        open_game(adb, device, bank)
                        if not reach_builder_base(device, kill):
                            log("non riesco a tornare alla Base del Costruttore: "
                                "mi fermo.")
                            return 12
                    elif not rescue_home(device, adb, bank, kill):
                        log("non riesco a tornare al villaggio: mi fermo.")
                        return 12
                    straight_on = False
                    with frames_checked(device, stop_at_dialog):
                        before_work = work_done()
                        for wanted, what in ((args.laboratorio, darkctl.LAB),
                                             (args.famigli, darkctl.PETS)):
                            if wanted:
                                dark_round(what, device, bank, kill, args, save)
                        if args.muri:
                            one_wall_round(device, adb, bank, kill, args, save)
                        if args.attacca and pause_point(args, kill):
                            # Whoever paused may have been playing meanwhile.
                            rescue_home(device, adb, bank, kill)
                        if args.attacca and not time_is_up(args.stop_at):
                            one_attack_round(device, adb, bank, kill, args, save)
                        if args.attacca_costruttore:
                            farmed = straight_on = one_builder_round(
                                device, adb, bank, kill, args, save)
                            if turn % bbattack.CART_EVERY == 0:
                                straight_on = False
                                bbattack.collect_cart(
                                    device, kill, log=log,
                                    save=save if args.foto else None)
                        errors = 0
                        idle = 0 if work_done() != before_work else idle + 1
                        if idle >= IDLE_BEFORE_CHECK and not args.attacca_costruttore:
                            say_where_we_are(device, adb, kill, rounds=idle)
                            idle = 0
                except (Aborted, KeyboardInterrupt):
                    raise
                except Disconnected as what:
                    # The next round starts by sorting it out.
                    log(f"   gioco interrotto ({what}): lascio stare il resto "
                        f"del giro")
                    continue
                except Exception as exc:                 # noqa: BLE001
                    # One bad round is not worth the night's run: write it
                    # down, let the watchdog find the village, go on. Three
                    # in a row is not chance any more, and then it stops.
                    errors += 1
                    log(f"   ERRORE nel giro ({errors}/{MAX_ERRORS} di fila): "
                        f"{type(exc).__name__}: {exc}")
                    for line in traceback.format_exc().rstrip().splitlines()[-6:]:
                        log(f"      {line}")
                    straight_on = farmed = False
                    if errors >= MAX_ERRORS:
                        log("troppi errori di fila: mi fermo.")
                        return 13
                    if isinstance(exc, NoPicture) and not args.niente_memu:
                        restart_emulator(adb, device, bank, kill)
                clock.tick()
                for label, value in diario.describe_today():
                    if value != "0":
                        log(f"   oggi: {label} = {value}")
                log(f"   oggi: tempo di gioco = "
                    f"{diario.duration(diario.today().get(diario.TEMPO))}")
                if time_is_up(args.stop_at):
                    log("timer scaduto: mi fermo qui.")
                    if args.chiudi_memu:
                        memu.stop(adb, log=log)
                    return 0
                if args.giri and turn >= args.giri:
                    if args.attacca_costruttore and turn % bbattack.CART_EVERY:
                        bbattack.collect_cart(device, kill, log=log)
                    log(f"fatti i {args.giri} giri richiesti: mi fermo qui.")
                    return 0
                if next_break and time.time() >= next_break \
                        and break_would_outlast(args.stop_at):
                    log("   pausa automatica saltata: il timer scade prima")
                    next_break = None
                if next_break and time.time() >= next_break:
                    take_break(adb, device, bank, kill,
                               with_emulator=not args.niente_memu)
                    clock.skip()            # the break is not play time
                    straight_on = False
                    next_break = next_break_at()
                    log(f"   prossima pausa automatica dopo le "
                        f"{time.strftime('%H:%M', time.localtime(next_break))}\n")
                    continue
                if farmed:
                    continue        # the fast one: no pause between rounds
                pause = random.uniform(PAUSE_MIN, PAUSE_MAX)
                log(f"   pausa di {pause:.0f}s\n")
                kill.sleep(pause)
                clock.tick()
        except Aborted:
            log("fermato con ESC, tenuto premuto: mi fermo qui.")
            return 130
        except KeyboardInterrupt:
            log("fermato.")
            return 130
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:                                    # noqa: BLE001
        # The window shows it, the log would not: on 24/12 it just ended.
        for row in traceback.format_exc().rstrip().splitlines():
            log(f"   {row}")
        log("il bot si e' chiuso per l'errore qui sopra.")
        sys.exit(1)
