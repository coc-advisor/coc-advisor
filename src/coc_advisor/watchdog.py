"""Getting back to the village from wherever the game has ended up.

Every loop in this project assumes it starts at the village, and every loop
so far has given up the moment it did not. That happened three times in one
afternoon -- a Play Store advert in front of the game, a reward chest after a
win, a search that took longer than the fixed wait allowed -- and each time
the run ended with a message and a shrug.

The ladder below climbs from the cheap and ordinary to the expensive and
rude, and stops the moment the village is back:

    1. the event menu, if it is up
    2. the green button, which is Return Home or Continue
    3. the red cross of placement mode, if the game is holding a building
    4. the panel's own X
    5. the back key, which clears adverts and most dialogs
    6. a tap in the middle, which is what the reward chest wants
    7. force-stop and relaunch the game

Restarting is deliberately last. It is slow, it loses whatever was on
screen, and doing it at every hiccup is exactly what makes an account look
automated -- which is the user's own objection to it, and a fair one.
"""
from __future__ import annotations

import time
from pathlib import Path

from . import darkctl, panelctl, wallctl
from .battlectl import CENTRE_TAP, on_attack_screen
from .safety import NullSwitch
from .vision.battle import find_event_menu, find_return_home
from .vision.builders import find_build_button
from .vision.chest import is_chest
from .vision.dialog import INACTIVITY, OTHER_DEVICE, system_dialog
from .vision.digits import DigitBank
from .vision.window import close_button

LADDER_ROUNDS = 18
CHEST_TAPS = 12
CHEST = "cassa premio"
WINDOW = "finestra aperta"
# Woods at the top left, with nothing on them: a tap there only lets go of
# whatever building is selected.
WOODS_TAP = (420, 60)
# After the last tap the chest opens by itself before the green button
# shows. Those frames are nothing known: look again rather than climb on.
CHEST_OPENING = 6
BATTLE_PATIENCE = 220.0        # a battle runs three minutes at most
RESTART_WAIT = 30.0
RESTART_POLL = 5.0
# Someone opened the village on another device. Taking it straight back
# throws them out in turn -- which is what happened on 17/12 -- so leave it
# alone for a while, then restart the game and carry on.
OTHER_DEVICE_WAIT = 8 * 60
RELOAD_TAP = (403, 546)


def identify(frame, bank: DigitBank) -> str:
    """A name for what is on screen, for the log and for the decision."""
    dialog = system_dialog(frame)
    if dialog == OTHER_DEVICE:
        return "altro dispositivo"
    if dialog == INACTIVITY:
        return "disconnesso per inattivita'"
    if is_chest(frame):
        return CHEST
    if panelctl.look(frame, bank).name == "villaggio":
        return "villaggio"
    if find_event_menu(frame) is not None:
        return "menu evento"
    if on_attack_screen(frame, bank):
        return "attacco in corso"
    if close_button(frame) is not None:
        return WINDOW
    if green_button(frame) is not None:
        return "schermata con pulsante verde"
    if panelctl.panel_is_open(frame, bank):
        return "pannello aperto"
    return "sconosciuta"


def green_button(frame):
    """Return Home or Continue -- but only away from the village.

    On the village the same shape can be a building's own button bar: a tap
    in the middle once selected a wall, and the watchdog pressed one of its
    buttons as if it were Return Home. Nothing was spent, because an
    upgrade still asks to confirm, but it is not a button to press blind.
    The battle's end screens never show the Build button; the village does.
    """
    if find_build_button(frame) is not None:
        return None
    return find_return_home(frame)


def restart_game(adb, device, bank: DigitBank, *, log=print,
                 package: str = "com.supercell.clashofclans",
                 after=None) -> bool:
    """Force-stop the game and bring it back up at the village.

    `after` is the caller's hook, run once the village is back. The game
    reopens wherever it was left, and that can be the Builder Base: the
    HUD and the Build button look the same there, so nothing below this
    line can tell. One run spent an hour and fifty minutes in the second
    village after a restart, finding no walls and no attack screen. The
    watchdog does not know which village the caller wants, so it asks.
    """
    log("   riavvio Clash of Clans")
    wallctl.forget_filter()
    darkctl.ask()
    adb.force_stop(package)
    time.sleep(3.0)
    adb.launch(package)
    waited = 0.0
    while waited < RESTART_WAIT * 3:
        time.sleep(RESTART_POLL)
        waited += RESTART_POLL
        try:
            frame = device.screenshot()
        except Exception as exc:                      # the emulator stalls
            log(f"   durante il riavvio: {exc}")
            continue
        seen = panelctl.look(frame, bank)
        if seen.name != "villaggio" and seen.hud:
            # The HUD is up but the village is not recognised. After a
            # restart that is the camera, not a popup: the game comes back
            # zoomed in, and big yellow buildings read as popup buttons.
            # Widening the view touches nothing.
            widen(device, log=log)
            frame = device.screenshot()
            seen = panelctl.look(frame, bank)
        if seen.name == "villaggio":
            widen(device, log=log)
            log(f"   villaggio tornato dopo {waited:.0f}s")
            if after is not None:
                after()
            return True
    log("   il villaggio non e' tornato dopo il riavvio")
    return False


def widen(device, *, log=print) -> int:
    """Zoom out, if the device can. Presses nothing on the game's UI."""
    zoom = getattr(device, "zoom_out", None)
    return zoom(log=log) if callable(zoom) else 0


UNKNOWN_DIR = Path(__file__).resolve().parents[2] / "captures" / "sconosciute"
UNKNOWN_KEEP = 40


def keep_unknown(frame, *, log=print) -> None:
    """Save a screen nothing recognised, so it can be taught later.

    The ladder copes with these by pressing Back and tapping the centre,
    and if that fails by restarting the game -- which works, but each one
    is a hole in what the bot knows, and it cannot be closed without
    seeing it. Only the newest UNKNOWN_KEEP are kept.
    """
    import cv2

    try:
        UNKNOWN_DIR.mkdir(parents=True, exist_ok=True)
        path = UNKNOWN_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}.png"
        cv2.imwrite(str(path), frame)
        old = sorted(UNKNOWN_DIR.glob("*.png"))[:-UNKNOWN_KEEP]
        for extra in old:
            extra.unlink(missing_ok=True)
        log(f"   (salvata in captures/sconosciute/{path.name})")
    except OSError:
        pass


def rescue(device, adb, bank: DigitBank, *, log=print, kill=None,
           allow_restart: bool = True,
           package: str = "com.supercell.clashofclans",
           after=None) -> bool:
    """Climb the ladder until the village is back. True if it got there.

    A battle in progress is not a thing to rescue from: it ends on its own
    within three minutes, and pressing anything in the meantime is how
    troops get thrown away. So that one case waits instead of acting.
    """
    kill = kill or NullSwitch()
    blind_taps = 0
    widened = False
    opening = 0
    closed = False

    for attempt in range(LADDER_ROUNDS):
        kill.check("recupero")

        if not adb.is_in_front(package):
            other = adb.foreground_package() or "?"
            log(f"   davanti c'e' {other}: Indietro, poi riavvio per intent")
            adb.back()
            kill.sleep(2.0)
            darkctl.ask()
            adb.launch(package)
            kill.sleep(8.0)
            continue

        frame = device.screenshot()
        where = identify(frame, bank)
        if where == "villaggio":
            if attempt:
                log(f"   villaggio recuperato al {attempt + 1}o tentativo")
            if after is not None:
                after()
            return True
        log(f"   schermata: {where}")
        if where == CHEST:
            # Four taps, one for each rolling pin along the bottom. One at a
            # time, each on a fresh look, so none lands on what comes after.
            log("   tocco la cassa")
            device.press(*CENTRE_TAP)
            kill.sleep(1.5)
            opening = CHEST_OPENING
            continue
        if where == "sconosciuta" and opening:
            log("   la cassa si sta aprendo: aspetto")
            opening -= 1
            kill.sleep(1.5)
            continue
        if where in ("sconosciuta", WINDOW):
            keep_unknown(frame, log=log)
        if where == WINDOW:
            # Its green button may spend gems. The X never does.
            log("   la chiudo con la X, senza premere altro")
            device.press(*close_button(frame))
            closed = True
            kill.sleep(2.5)
            continue
        if where == "sconosciuta" and closed \
                and find_build_button(frame) is not None:
            # The window is gone but its building is still selected, and the
            # village is not recognised under that row of buttons.
            log("   tolgo la selezione dall'edificio")
            device.press(*WOODS_TAP)
            closed = False
            kill.sleep(1.5)
            continue

        if where == "altro dispositivo":
            log("   un altro dispositivo e' entrato nel villaggio: lo lascio "
                f"giocare, aspetto {OTHER_DEVICE_WAIT // 60} minuti e poi rientro")
            kill.sleep(OTHER_DEVICE_WAIT)
            if allow_restart:
                restart_game(adb, device, bank, log=log, package=package,
                             after=after)
            else:
                log("   premo RELOAD")
                device.press(*RELOAD_TAP)
                kill.sleep(15.0)
            continue

        if where == "disconnesso per inattivita'":
            # The battle can still show behind the box, but it is over.
            if not allow_restart:
                log("   il riavvio non e' permesso")
                return False
            return restart_game(adb, device, bank, log=log, package=package,
                                after=after)

        if where == "attacco in corso":
            # Wait it out. Nothing good comes of pressing buttons here.
            log("   battaglia in corso: aspetto che finisca")
            waited = 0.0
            while waited < BATTLE_PATIENCE:
                kill.sleep(10.0)
                waited += 10.0
                if not on_attack_screen(device.screenshot(), bank):
                    break
            continue

        card = find_event_menu(frame)
        if card is not None:
            log(f"   menu evento: prendo la prima opzione a {card}")
            device.press(*card)
            kill.sleep(3.0)
            continue

        button = green_button(frame)
        if button is not None:
            log(f"   pulsante verde a {button}")
            device.press(*button)
            kill.sleep(4.0)
            continue

        cancel = panelctl.find_placement_cancel(frame)
        if cancel is not None:
            # Holding a building. The tick is forty-four pixels to the
            # right of this and would drop it into the user's base.
            log(f"   modalita' piazzamento: annullo con la X a {cancel}")
            device.press(*cancel)
            kill.sleep(2.5)
            continue

        if panelctl.panel_is_open(frame, bank):
            log("   chiudo il pannello con la sua X")
            device.press(*panelctl.PANEL_CLOSE)
            kill.sleep(2.5)
            continue

        if not widened:
            # Before Back or a blind tap. A village zoomed in does not look
            # like a village to the recogniser, and on the village Back
            # asks whether to quit the game while a tap in the middle
            # selects a building -- with its Upgrade button showing.
            log("   provo a dezoomare")
            widen(device, log=log)
            widened = True
            continue

        if blind_taps < 2:
            log("   premo Indietro")
            device.back()
            kill.sleep(2.5)
            blind_taps += 1
            continue

        log("   tocco il centro")
        device.press(*CENTRE_TAP)
        kill.sleep(3.0)
        blind_taps += 1
        # A reward chest that `is_chest` does not know (another season, another
        # backdrop) wants a tap per key, then Continue -- and a restart brings it straight back, so giving up early on it
        # loops for ever (it stopped a run twice in a row). With no village
        # HUD on screen the middle is a chest or a dialog, so keep tapping.
        # On the village a tap selects a building, so stop early there.
        on_village = find_build_button(frame) is not None
        if blind_taps >= (4 if on_village else CHEST_TAPS):
            break

    if allow_restart:
        return restart_game(adb, device, bank, log=log, package=package,
                            after=after)
    log("   non torno al villaggio e il riavvio non e' permesso")
    return False
