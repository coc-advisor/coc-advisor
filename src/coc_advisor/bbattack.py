"""The Builder Base attack: one corner, the hero, then the witches.

The whole strategy, as the user described it on 20/12:

    pick the left or the right corner of the field, as far out as it goes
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
from .vision.battle import find_speed_1x
from .vision.dialog import system_dialog
from .vision.window import close_button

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

# Where the hero and the witches go down, since 21/12: the left and right
# corners of the field itself, not the edge of the base. The long walk is the
# point (the user's idea) -- the hero's ability charges on the way and the
# witches raise more bats before anything shoots at them. The top and bottom
# corners are off screen and under the troop bar.
FAR_SPOTS = {
    "a sinistra": (130, 435),
    "a destra": (1470, 435),
}
FAR_JITTER = (22, 14)
STEP_IN = 70                 # if the game refuses the spot, this much closer
STEPS_IN = 3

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


def pick_far_spot(avoid: str | None = None) -> tuple[str, int, int]:
    """One end of the field, nudged a little, never the same twice."""
    name = random.choice([n for n in FAR_SPOTS if n != avoid])
    x, y = FAR_SPOTS[name]
    dx, dy = FAR_JITTER
    return name, x + random.randint(-dx, dx), y + random.randint(-dy, dy)


def _place(device, slot, x: int, y: int, kill) -> None:
    """Select a card, then put it down. Two taps, as the game expects."""
    if not slot.selected:       # else a tap might put it back down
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

    name, x, y = pick_far_spot(avoid=corner)
    hero = bb.hero_in_hand(frame)
    log(f"   da lontano, {name} ({x},{y}), "
        + ("eroe in prima posizione" if hero else "nessun eroe: solo streghe"))

    placed_hero = 0
    if hero is not None:
        _place(device, hero, x, y, kill)
        placed_hero = 1
        kill.sleep(HERO_THEN_WITCH)

    witches = _witches(device)
    if not witches:
        log("   nessuna strega da schierare")
        return {"eroe": placed_hero, "streghe": 0, "angolo": name}

    _place(device, witches[0], x, y, kill)
    kill.sleep(random.uniform(*WITCH_THEN_REST))

    # The rest in one long press: the game keeps sending the next card for
    # as long as the finger is down, which is how the user plays it.
    device.hold(x, y, seconds=HOLD_SECONDS)
    kill.sleep(1.0)
    left = _witches(device)
    for _step in range(STEPS_IN):
        if len(left) < len(witches):
            break
        # Nothing went down: the spot is off the field on this map. Come in
        # a little on the same side, and bring the hero again if there is no
        # sign of it out there.
        x += STEP_IN if x < 800 else -STEP_IN
        log(f"   li' non si schiera: mi avvicino a ({x},{y})")
        if hero is not None and bb.ability_bar(device.screenshot()) is None:
            _place(device, hero, x, y, kill)
            kill.sleep(HERO_THEN_WITCH)
        _place(device, witches[0], x, y, kill)
        kill.sleep(SETTLE)
        device.hold(x, y, seconds=HOLD_SECONDS)
        kill.sleep(1.0)
        left = _witches(device)
    if hero is None or hero.selected:
        # When the first hero has died, the game loads the other one for the
        # second half: look once more before leaving it in hand.
        late = bb.hero_in_hand(device.screenshot())
        if late is not None:
            log("   c'e' ancora un eroe in mano: lo schiero")
            _place(device, late, x, y, kill)
            placed_hero = 1
    sent = len(witches) - len(left)
    if sent <= 0:
        log("   nessuna strega e' scesa in campo")
        return {"eroe": placed_hero, "streghe": 0, "angolo": name}
    log(f"   schierate {placed_hero + sent} carte "
        f"({'eroe, ' if placed_hero else ''}{sent} streghe)")
    return {"eroe": placed_hero, "streghe": sent, "angolo": name}


def _witches(device) -> list:
    """The witches still in hand."""
    return [s for s in bb.read_bar(device.screenshot())
            if not s.hero and s.state == bb.IN_HAND]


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
# In the last minute of each half the same green "1x" as in the main village
# comes up, in the same place (24/12). Once it is at 4x the ability charges
# four times as fast too, so look more often and wait less.
FAST_POLL, FAST_ABILITY_REST = 0.8, 2.0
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
    fast = False
    while time.time() < deadline:
        kill.sleep(FAST_POLL if fast else POLL)
        frame = device.screenshot()
        if system_dialog(frame) is not None:
            log("   il gioco si e' disconnesso durante la battaglia")
            return "fine"
        if bb.result_screen(frame) is not None:
            if abilities:
                log(f"   abilita' dell'eroe usata {abilities} volte")
            return "fine"
        speed = find_speed_1x(frame)
        if speed is not None:
            device.press(*speed)
            fast = True
            log("   ultimo minuto: premo 1x, la battaglia va a 4x")
        if time.time() >= quiet_until and bb.ability_ready(frame):
            # The purple bar is only drawn while the hero is out on the
            # field, so its being full is also the proof that there is a
            # hero to tap. A tap on a card still in hand would just pick
            # it up.
            device.press(*bb.HERO_CARD)
            abilities += 1
            quiet_until = time.time() + (
                FAST_ABILITY_REST if fast else ABILITY_REST)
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
    cross = close_button(frame)
    if cross is not None:
        # Its green button may spend gems. The X never does.
        log("   finestra aperta: la chiudo con la X")
        device.press(*cross)
        kill.sleep(2.0)
        return True
    where = bb.result_screen(frame)
    if where is None:
        return False
    log(f"   chiudo la finestra aperta (pulsante verde a {where})")
    device.press(*where)
    kill.sleep(2.0)
    return True


def go_home(device, kill, *, log=print, limit: float = HOME_WAIT,
            again: float = 2.0) -> bool:
    """From wherever the attack ended, back to the Builder Base."""
    deadline = time.time() + limit
    while time.time() < deadline:
        frame = device.screenshot()
        if bb.which_village(frame) == bb.BUILDER:
            return True
        if _tap_green_middle(device, frame, kill, log=log):
            continue
        kill.sleep(again)
    log("   non sono tornato al villaggio del costruttore")
    return False


def _find_opponent(device, kill, *, log=print, at_home: bool = False,
                   again: float = 3.0):
    """From the Builder Base to the attack screen: its photo, or None.

    `at_home` is for whoever has just seen the village: a photo takes two
    and a half seconds here, and the same question need not be asked twice.
    """
    if not at_home:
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
    kill.sleep(3.0)
    while time.time() < deadline:
        frame = device.screenshot()
        if bb.bar_is_up(frame):
            return frame
        kill.sleep(again)
    log("   la schermata d'attacco non e' comparsa: non premo altro")
    go_home(device, kill, log=log)
    return None


def one_round(device, kill, *, log=print, save=None) -> dict | None:
    """Battle -> Find Now -> attack -> Return Home. None if it never started."""
    if _find_opponent(device, kill, log=log) is None:
        return None

    done = run(device, kill, log=log, save=save)

    frame = device.screenshot()
    where = bb.result_screen(frame)
    if where is not None:
        if save:
            save(frame, "bb-esito")
        log("   attacco finito, torno al villaggio")
        device.press(*where)
        kill.sleep(3.0)
    go_home(device, kill, log=log)
    return done


# -- one card, then surrender ---------------------------------------------
#
# The user's second strategy (21/12), for elixir only: every attack pays some
# even at 0%, so put one card down, give up, go home, again. It loses
# trophies, which is why the launcher asks how many rounds to do.
SURRENDER = (114, 626)          # red, bottom left, once the battle is on
SURRENDER_OK = (974, 579)       # green, in the "Surrender?" window
CARD_THEN_SURRENDER = (0.5, 1.5)
ASK_WAIT = (0.8, 1.6)           # the window slides in
# This one is meant to be fast (user, 24/12). A photo shows the screen more
# than a second after it is asked for, so the waits before one can be short.
FARM_LOOK = (0.3, 0.6)          # between one look and the next
FARM_LEAVE = (1.3, 1.8)         # after Return Home, before the first look
FARM_SPREAD = 55                # how far from a corner the card may land
SURRENDER_TRIES = 3


def _press_near(device, point, dx: int, dy: int) -> None:
    """Somewhere on a button, not always its middle."""
    device.press(point[0] + random.randint(-dx, dx),
                 point[1] + random.randint(-dy, dy))


def farm_spot() -> tuple[int, int]:
    """Anywhere around one of the four corners, clear of the gem buttons."""
    while True:
        x, y = random.choice(list(CORNERS.values()))
        x += random.randint(-FARM_SPREAD, FARM_SPREAD)
        y += random.randint(-FARM_SPREAD, 20)
        if not inside_gem_button(x, y):
            return x, y


def surrender(device, kill, *, log=print, save=None):
    """Surrender, Okay, wait for the result: its green button, or None."""
    for attempt in range(SURRENDER_TRIES):
        _press_near(device, SURRENDER, 55, 14)
        kill.sleep(random.uniform(*ASK_WAIT))
        if save:
            save(device.screenshot(), f"bb-resa-{attempt + 1}")
        _press_near(device, SURRENDER_OK, 80, 25)
        for _look in range(5):
            kill.sleep(random.uniform(*FARM_LOOK))
            where = bb.result_screen(device.screenshot())
            if where is not None:
                return where
        log("   la resa non e' passata: riprovo")
    return None


def farm_round(device, kill, *, log=print, save=None,
               at_home: bool = False) -> dict | None:
    """One attack given up on purpose. None if it never started.

    "casa" in the answer says the village was seen again at the end.
    """
    frame = _find_opponent(device, kill, log=log, at_home=at_home,
                           again=FARM_LOOK[1])
    if frame is None:
        return None

    def in_hand(photo):
        return [c for c in bb.read_bar(photo)
                if c.hero or c.state == bb.IN_HAND]

    # The cards fade in: a second photo only if the first shows none.
    cards = in_hand(frame) or in_hand(device.screenshot())
    if not cards:
        log("   nessuna carta da schierare")
        go_home(device, kill, log=log)
        return None
    x, y = farm_spot()
    _place(device, cards[0], x, y, kill)
    wait = random.uniform(*CARD_THEN_SURRENDER)
    log(f"   una carta in ({x},{y}), mi arrendo dopo {wait:.1f}s")
    kill.sleep(wait)
    where = surrender(device, kill, log=log, save=save)
    given_up = where is not None
    if not given_up:
        log("   non riesco ad arrendermi: aspetto la fine della battaglia")
        wait_out(device, kill, log=log)
        where = bb.result_screen(device.screenshot())
    if save:
        save(device.screenshot(), "bb-resa-esito")
    if where is not None:
        device.press(*where)
        kill.sleep(random.uniform(*FARM_LEAVE))
    home = go_home(device, kill, log=log, again=FARM_LOOK[1])
    return {"resa": given_up, "casa": home}


CART_EVERY = 3                  # rounds; the cart fills up in five or six
CART_COLLECT = (1176, 758)
CART_CLOSE = (1339, 89)
# Drags that walk the view towards the cart, at the top of the village.
LOOK_FOR_CART = ((-250, 300), (-150, 150), (150, 100))


def collect_cart(device, kill, *, log=print, save=None) -> bool:
    """Empty the Elixir Cart into the storage. Free; True if it was done.

    Finding it empty is ordinary: the pay for an attack arrives only when
    that opponent has finished theirs, so three attacks may still owe all
    three. Nothing is lost, the next visit finds it.
    """
    device.zoom_out(log=log)
    where = bb.find_cart(device.screenshot())
    for dx, dy in LOOK_FOR_CART:
        if where is not None:
            break
        x, y = 1000 + random.randint(-30, 30), 300 + random.randint(-20, 20)
        device.drag(x, y, x + dx, y + dy, 600)
        kill.sleep(random.uniform(1.4, 2.0))
        where = bb.find_cart(device.screenshot())
    if where is None:
        log("   carretto dell'elisir ancora vuoto: ci riprovo piu' avanti")
        return False
    device.press(*where)
    kill.sleep(random.uniform(1.8, 2.6))
    frame = device.screenshot()
    ready = bb.collect_ready(frame)
    if ready:
        _press_near(device, CART_COLLECT, 60, 18)
        kill.sleep(random.uniform(1.6, 2.4))
        frame = device.screenshot()
        if save:
            save(frame, "bb-carretto")
    done = ready and not bb.collect_ready(frame)
    log("   carretto dell'elisir svuotato" if done
        else "   carretto dell'elisir: niente da raccogliere")
    if bb.which_village(device.screenshot()) != bb.BUILDER:
        _press_near(device, CART_CLOSE, 10, 10)
        kill.sleep(1.5)
    return done
