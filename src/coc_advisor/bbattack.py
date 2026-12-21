"""The Builder Base attack: one corner, the hero, then the witches.

The whole strategy, as the user described it on 20/12:

    pick one of the four corners at random, a few pixels off the last one
    -> put the hero down there, whichever of the two it is
    -> half a second later, one Night Witch
    -> two and a half seconds later, every witch that is left

Both heroes -- the Battle Machine and the Battle Copter -- can be upgrading
at once, and then there is no hero card at all and the attack opens with a
witch instead. That is read from the bar, never assumed.

An attack can run on in a second half against the other side of the same
base, and the troops that survived carry over. Rather than time it, the run
watches for the two things that can happen: the result screen with its
Return Home button, or a bar that has filled up again -- and in the second
case it simply attacks again, same strategy, in a fresh corner.

Nothing here spends anything. The Builder Base charges nothing to attack,
and the two buttons that do cost gems -- Boost Army and Boost Heroes, which
sit across the middle of the screen before a battle starts -- are kept well
away from every corner this module can choose.
"""
from __future__ import annotations

import random
import time

from .vision import builderbase as bb

# The four corners of the deployable ring, in a 1600x900 frame, measured on
# real attacks: a tap here lands outside the base's red line and the troop
# goes down. The jitter moves each attack a few pixels off the last one.
CORNERS = {
    "alto-sinistra": (300, 230),
    "alto-destra": (1300, 230),
    "basso-sinistra": (300, 690),
    "basso-destra": (1300, 690),
}
JITTER = 18

# Where the gem buttons are before a battle begins. Nothing is ever tapped
# inside these, whatever the jitter rolls: Boost Army and Boost Heroes both
# cost gems, and a stray tap there would spend the user's.
GEM_BUTTONS = ((228, 590, 480, 665), (490, 590, 755, 665))

HERO_THEN_WITCH = 0.5        # the user's half second
# And his two and a half before the rest -- drawn fresh each attack inside
# this span, so the run does not tap to the same clock every time.
WITCH_THEN_REST = (2.3, 2.6)
HOLD_SECONDS = 3.0           # a long press empties what is left of the bar
SETTLE = 0.45


def inside_gem_button(x: int, y: int) -> bool:
    return any(left <= x <= right and top <= y <= bottom
               for left, top, right, bottom in GEM_BUTTONS)


def pick_corner(avoid: str | None = None) -> tuple[str, int, int]:
    """One of the four corners, nudged a little, never the same twice."""
    names = [n for n in CORNERS if n != avoid] or list(CORNERS)
    name = random.choice(names)
    x, y = CORNERS[name]
    for _attempt in range(10):
        px = x + random.randint(-JITTER, JITTER)
        py = y + random.randint(-JITTER, JITTER)
        if not inside_gem_button(px, py):
            return name, px, py
    return name, x, y


def _place(device, slot, x: int, y: int, kill) -> None:
    """Select a card, then put it down. Two taps, as the game expects."""
    device.press(slot.x, slot.y)
    kill.sleep(SETTLE)
    device.press(x, y)


def deploy(device, kill, *, log=print, corner: str | None = None) -> dict:
    """One pass of the strategy over whatever the bar is holding now."""
    frame = device.screenshot()
    bar = bb.read_bar(frame)
    if not bar:
        log("   la barra delle truppe non c'e': non schiero nulla")
        return {"eroe": 0, "streghe": 0, "angolo": None}

    name, x, y = pick_corner(avoid=corner)
    hero = bb.hero_in_hand(frame)
    log(f"   angolo {name} ({x},{y}), "
        + (f"eroe in prima posizione" if hero else "nessun eroe: solo streghe"))

    placed_hero = 0
    if hero is not None:
        _place(device, hero, x, y, kill)
        placed_hero = 1
        kill.sleep(HERO_THEN_WITCH)

    witches = [s for s in bb.read_bar(device.screenshot())
               if not s.hero and s.state == bb.IN_HAND]
    if not witches:
        log("   nessuna strega da schierare")
        return {"eroe": placed_hero, "streghe": 0, "angolo": name}

    _place(device, witches[0], x, y, kill)
    kill.sleep(random.uniform(*WITCH_THEN_REST))

    # The rest in one long press: the game keeps sending the next card for
    # as long as the finger is down, which is how the user plays it.
    device.hold(x, y, seconds=HOLD_SECONDS)
    kill.sleep(1.0)

    left = [s for s in bb.read_bar(device.screenshot())
            if not s.hero and s.state == bb.IN_HAND]
    if len(left) >= len(witches):
        # The long press did nothing: the corner may not be deployable.
        log("   il tocco prolungato non ha schierato: riprovo in un altro angolo")
        name2, x2, y2 = pick_corner(avoid=name)
        device.hold(x2, y2, seconds=HOLD_SECONDS)
        kill.sleep(1.0)
        left = [s for s in bb.read_bar(device.screenshot())
                if not s.hero and s.state == bb.IN_HAND]
    sent = max(0, len(witches) - len(left))
    log(f"   schierate {placed_hero + 1 + sent} carte "
        f"({'eroe, ' if placed_hero else ''}1 strega, poi {sent})")
    return {"eroe": placed_hero, "streghe": 1 + sent, "angolo": name}


# How long one half of a battle can last. The clock shows two minutes; the
# ceiling is generous because the result screen is what ends the wait, not
# the clock.
HALF_LIMIT = 210.0
# Two and a half seconds between looks, not four: the ability bar is read
# on the same screenshots, and a charge left sitting is a charge wasted.
POLL = 2.5
# After setting the ability off, the bar empties and starts filling again.
# This is how long the run leaves it alone before looking: long enough for
# the bar to have visibly dropped, so the same charge is never spent twice.
ABILITY_REST = 6.0
# The bar coming back from empty is the second half starting. One reading
# is not enough -- cards fade in -- so it has to hold twice in a row.
REFILL_CONFIRM = 2


def wait_out(device, kill, *, log=print, limit: float = None) -> str:
    """Wait for this half to end. Returns 'fine' or 'seconda-meta'.

    The hero's ability is set off here, every time it comes up charged:
    the purple bar over the hero's card is on the same screenshots this
    loop already takes, and a tap on the card is all it needs. Witches
    have no ability and are left alone.
    """
    deadline = time.time() + (HALF_LIMIT if limit is None else limit)
    refilled = 0
    quiet_until = 0.0
    abilities = 0
    while time.time() < deadline:
        kill.sleep(POLL)
        frame = device.screenshot()
        if bb.result_screen(frame) is not None:
            if abilities:
                log(f"   abilita' dell'eroe usata {abilities} volte")
            return "fine"
        if time.time() >= quiet_until and bb.ability_ready(frame):
            # The purple bar is only drawn while the hero is out on the
            # field, so its being full is also the proof that there is a
            # hero to tap. A tap on a card still in hand would just pick
            # it up.
            device.press(*bb.HERO_CARD)
            abilities += 1
            quiet_until = time.time() + ABILITY_REST
            log("   abilita' dell'eroe attivata")
        if bb.cards_in_hand(frame) > 0 and bb.bar_is_up(frame):
            refilled += 1
            if refilled >= REFILL_CONFIRM:
                if abilities:
                    log(f"   abilita' dell'eroe usata {abilities} volte")
                return "seconda-meta"
        else:
            refilled = 0
    log("   la battaglia non si e' chiusa nel tempo previsto")
    return "fine"


def run(device, kill, *, log=print, save=None) -> dict:
    """Attack: deploy, wait, deploy again if a second half starts."""
    total = {"eroe": 0, "streghe": 0, "meta": 0}
    corner = None
    for half in range(2):
        done = deploy(device, kill, log=log, corner=corner)
        corner = done["angolo"]
        total["eroe"] += done["eroe"]
        total["streghe"] += done["streghe"]
        total["meta"] = half + 1
        if save:
            save(device.screenshot(), f"bb-schierato-{half + 1}")
        if wait_out(device, kill, log=log) == "fine":
            break
        log("   la barra si e' riempita di nuovo: seconda meta' del villaggio")
    return total


# -- one whole round -----------------------------------------------------
#
# The two buttons on the way in. Neither is read before it is pressed, so
# each is judged by what happens next: the bar appearing is the proof the
# attack started, and nothing is tapped twice on a screen we cannot place.
BATTLE_BUTTON = (105, 825)      # the crossed axes, bottom left
FIND_NOW = (1186, 590)          # in the Start Attack window
FIND_WAIT = 45.0                # finding an opponent took 10 s in testing
HOME_WAIT = 40.0


def _tap_green_middle(device, frame, kill, *, log=print) -> bool:
    """Press a green button in the middle of the screen, if there is one.

    Covers the star bonus window, which opens over the village after an
    attack and swallows the taps meant for Battle.
    """
    where = bb.result_screen(frame)
    if where is None:
        return False
    log(f"   chiudo la finestra aperta (pulsante verde a {where})")
    device.press(*where)
    kill.sleep(2.0)
    return True


def go_home(device, kill, *, log=print, limit: float = HOME_WAIT) -> bool:
    """From wherever the attack ended, back to the Builder Base."""
    deadline = time.time() + limit
    while time.time() < deadline:
        frame = device.screenshot()
        if bb.which_village(frame) == bb.BUILDER:
            return True
        if _tap_green_middle(device, frame, kill, log=log):
            continue
        kill.sleep(2.0)
    log("   non sono tornato al villaggio del costruttore")
    return False


def one_round(device, kill, *, log=print, save=None) -> dict | None:
    """Battle -> Find Now -> attack -> Return Home. None if it never started."""
    frame = device.screenshot()
    if bb.which_village(frame) != bb.BUILDER:
        _tap_green_middle(device, frame, kill, log=log)
        if not go_home(device, kill, log=log):
            return None

    log("   cerco un avversario nella Base del Costruttore")
    device.press(*BATTLE_BUTTON)
    kill.sleep(3.0)
    device.press(*FIND_NOW)

    deadline = time.time() + FIND_WAIT
    while time.time() < deadline:
        kill.sleep(3.0)
        if bb.bar_is_up(device.screenshot()):
            break
    else:
        log("   la schermata d'attacco non e' comparsa: non premo altro")
        go_home(device, kill, log=log)
        return None

    done = run(device, kill, log=log, save=save)

    frame = device.screenshot()
    where = bb.result_screen(frame)
    if where is not None:
        log("   attacco finito, torno al villaggio")
        device.press(*where)
        kill.sleep(3.0)
    go_home(device, kill, log=log)
    return done
