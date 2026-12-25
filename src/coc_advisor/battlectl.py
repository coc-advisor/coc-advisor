"""Driving an attack: find a village worth hitting, then empty the army into it.

The plan is deliberately stupid, because the point is loot, not stars: pick a
corner at random and drop everything there. No judgement about which troops
to use, no reading of the enemy's layout. What it *does* judge is whether a
village is worth the trouble at all, and that it reads off the screen.

Every search costs gold -- how much depends on the Town Hall level -- so a
village turned down is not free: the real price of a picky threshold is that
toll times the number skipped.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

import numpy as np

from .safety import KillSwitch, NullSwitch
from .vision import army
from .vision.battle import (Loot, loot_orbs, next_visible, read_loot,
                            troop_slots)
from .vision.digits import DigitBank

# Buttons, measured at 1600x900 on MEmu. These are the emulator's own layout
# and would need measuring again elsewhere; each is checked by its effect
# rather than trusted, which is why a wrong one costs a refusal and not a
# misfire.
BATTLE_BUTTON = (105, 812)        # village: opens the battle menu
FIND_MATCH = (245, 667)           # battle menu: "Find a Match", costs gold
ATTACK_NOW = (1409, 800)          # army screen: the green "Attack!"
NEXT_VILLAGE = (1436, 627)        # attack screen: "Next", costs gold again
RETURN_HOME = (800, 770)          # result screen

# Where to drop the army. Four corners of the screen, well clear of the base
# and of every button; the one used is picked per attack and jittered per
# deployment, so two attacks never look alike.
CORNERS = ((250, 180), (1150, 180), (300, 620), (1150, 620))
CORNER_JITTER = 25

# A slot empties in about two seconds of holding. Hold a little longer than
# that, and never the same length twice.
HOLD_MIN, HOLD_MAX = 2.5, 3.5


@dataclass(frozen=True)
class Thresholds:
    """How much loot makes a village worth attacking.

    Either pile on its own is enough -- a village fat in gold is worth taking
    even if its elixir is bare. Dark elixir is ignored on purpose.
    """
    gold: int = 400_000
    elixir: int = 400_000


def on_attack_screen(frame: np.ndarray, bank: DigitBank) -> bool:
    """Two independent signs, because one is not enough.

    The loot panel must read *and* the troop bar must hold cards. The village
    screen alone yields three false cards out of its own furniture, and a
    result screen reads no loot; needing both rules out each.
    """
    return loot_orbs(frame) >= 2 and len(troop_slots(frame)) > 0


def pick_corner() -> tuple[int, int]:
    x, y = random.choice(CORNERS)
    return x, y


def jitter(point: tuple[int, int], *, spread: int = CORNER_JITTER
           ) -> tuple[int, int]:
    x, y = point
    return (x + random.randint(-spread, spread),
            y + random.randint(-spread, spread))


# Give up after this many slots in a row refuse to go out. Without a stop
# like this one bad run spent the whole three minutes retrying, and came
# home having spent the search toll and taken nothing.
STUCK_LIMIT = 4
# Spells do not pour out under a held finger the way troops do: one tap
# places one spell. A slot of five rage needs five taps, which is why the
# hold kept reporting those slots as refusing to deploy. They go in the same
# spot as everything else -- they are wasted there, and that is the point:
# the rage lands on the troops and they clear out faster.
SPELL_TAPS = 10
SPELL_TAP_PAUSE = 0.35
DEPLOY_PASSES = 2


def deploy_everything(device, corner: tuple[int, int], *, kill=None,
                      log=print, passes: int = DEPLOY_PASSES) -> int:
    """Empty every filled slot into `corner`. Returns how many it emptied.

    The view is widened first, then the slots are walked by position. The first version always took the left-most
    filled slot and, when a deployment did not take, changed corner and tried
    again -- so a slot that would not go out at all was retried for
    twenty-two rounds while the corner rotated underneath it, and the attack
    ended with one slot spent and no loot. A refusal now moves to the next
    slot as well as the next corner.

    Whether it worked is read back from the bar rather than assumed. The bar
    is counted twice per round, before and after, because its reading is
    noisy while troops are walking out and only the difference is reliable.
    """
    kill = kill or NullSwitch()

    # Widen the view before choosing where to drop anything. The attack
    # screen is usually already as wide as it goes, but not always: one
    # real round opened zoomed in, all four corners of the screen fell
    # inside the enemy's base, and four slots in a row refused before the
    # run gave up. Zooming out costs a few seconds and removes the whole
    # class of failure.
    zoom = getattr(device, "zoom_out", None)
    if callable(zoom):
        zoom(log=log)

    emptied = 0
    for attempt in range(passes):
        frame = device.screenshot()
        slots = troop_slots(frame)
        if attempt:
            # Second time round, leave the heroes and the siege machine
            # alone. Their cards stay coloured for as long as they are
            # alive out there, so the bar still shows them as if they were
            # in hand, and a tap on one of those cards does not deploy
            # anything -- it fires a hero's ability, or makes a Stone
            # Slammer drop its load wherever it happens to be. They went
            # in on the first pass; there is nothing left to send.
            slots = still_to_send(frame, slots)
        if not slots:
            break
        if attempt:
            log(f"   secondo giro sui {len(slots)} slot rimasti")
        stuck = 0
        for slot in slots:
            kill.check("schieramento")
            # Clear the event menu first. Nothing deploys while it is up,
            # and it dims the troop bar as well, so a round that met it
            # read no slots at all and called that a refusal.
            frame = device.screenshot()
            if clear_event_menu(device, log=log, frame=frame):
                kill.sleep(1.5)
                frame = device.screenshot()
            before = len(troop_slots(frame))
            if not before:
                break
            device.press(*slot)
            kill.sleep(0.4)
            spot = jitter(corner)
            hold = random.uniform(HOLD_MIN, HOLD_MAX)
            device.hold(*spot, seconds=hold)
            # Let the troops finish walking out before counting. Read too
            # soon and the bar is mid-animation: one run reported four slots
            # left, then one, then three.
            kill.sleep(1.8)
            frame = device.screenshot()
            if clear_event_menu(device, log=log, frame=frame):
                kill.sleep(1.5)
                frame = device.screenshot()
            after = len(troop_slots(frame))
            if after < before:
                emptied += 1
                stuck = 0
                log(f"   slot {slot[0]} svuotato in {spot}, tenuto "
                    f"{hold:.1f}s ({after} rimasti)")
                continue

            # The hold did nothing. Before giving up on the slot, tap the
            # same spot a few times: that is what a spell slot wants, and
            # the spot is deliberately the one the troops went to.
            for _tap in range(SPELL_TAPS):
                device.press(*jitter(spot, spread=6))
                kill.sleep(SPELL_TAP_PAUSE)
            kill.sleep(1.2)
            frame = device.screenshot()
            if clear_event_menu(device, log=log, frame=frame):
                kill.sleep(1.5)
                frame = device.screenshot()
            after = len(troop_slots(frame))
            if after < before:
                emptied += 1
                stuck = 0
                log(f"   slot {slot[0]} svuotato a tocchi in {spot} "
                    f"({after} rimasti)")
                continue

            stuck += 1
            corner = pick_corner()
            log(f"   slot {slot[0]} non si schiera in {spot}: "
                f"passo al prossimo")
            if stuck >= STUCK_LIMIT:
                log(f"   {STUCK_LIMIT} slot di fila non si schierano, smetto")
                return emptied
    return emptied


# How near a slot centre a card's own centre has to be for the two to be
# the same card. The cards sit about 126 px apart, so this is generous
# without ever reaching the neighbour.
SAME_CARD_PX = 40


def still_to_send(frame, slots: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The slots worth pressing again: no heroes, no siege machines.

    If the bar cannot be read the slots come back untouched -- better the
    old behaviour than dropping troops that were really still in hand.
    """
    try:
        cards = army.read_bar(frame)
    except Exception:                                  # noqa: BLE001
        return slots
    keep_away = [c.tap[0] for c in cards if c.kind in ("hero", "siege")]
    if not keep_away:
        return slots
    return [s for s in slots
            if not any(abs(s[0] - x) <= SAME_CARD_PX for x in keep_away)]


LOOT_TRIES = 3


def read_loot_steady(device, bank: DigitBank, *, kill=None,
                     tries: int = LOOT_TRIES) -> Loot:
    """Read the loot until two readings agree on each pile.

    One reading is not enough. On a village holding 1 347 567 gold, 474 896
    elixir and 9 097 dark, a single pass read the gold exactly right and the
    other two as 0 and 9 652 -- the frames the emulator gives back vary in
    sharpness and the lower rows suffer first. The loot does not move while
    the search screen is up, so two readings that agree are almost certainly
    the number, and a pile that never agrees is reported unknown rather than
    guessed at.
    """
    kill = kill or NullSwitch()
    seen: dict[str, list[int | None]] = {"gold": [], "elixir": [],
                                         "dark_elixir": []}
    doubled = False
    for attempt in range(tries):
        if attempt:
            kill.sleep(0.8)
        loot = read_loot(device.screenshot(), bank)
        doubled = doubled or loot.doubled
        for name in seen:
            seen[name].append(getattr(loot, name))
        # A frame costs about 2.4 s and the search countdown is 30: when two
        # readings already agree on everything, a third only burns time.
        if attempt and all(v[-1] is not None and v[-1] == v[-2]
                           for v in seen.values()):
            break

    agreed: dict[str, int | None] = {}
    for name, values in seen.items():
        agreed[name] = next((v for v in values
                             if v is not None and values.count(v) >= 2), None)
    return Loot(agreed["gold"], agreed["elixir"], agreed["dark_elixir"],
                doubled)


MAX_SKIPS = 15
# Next presses in a row that leave the same village on screen. After this
# many it is attacked as it is (the user's call, 21/12).
MAX_STUCK = 3


def same_loot(a: Loot | None, b: Loot) -> bool:
    """Is this the village we just tried to leave?"""
    if a is None:
        return False
    pairs = [(x, y) for x, y in ((a.gold, b.gold), (a.elixir, b.elixir))
             if x is not None and y is not None]
    return bool(pairs) and all(x == y for x, y in pairs)


def find_village(device, bank: DigitBank, limits: Thresholds, *, kill=None,
                 log=print, max_skips: int = MAX_SKIPS, settle: float = 6.0,
                 on_skip=None) -> Loot | None:
    """Press Next until a village clears the bar. Each press costs gold.

    After `max_skips` villages the last one is attacked anyway. Giving up
    used to leave the bot on the scouting screen, where the watchdog took it
    for a battle in progress and waited three minutes for it to end; a poor
    attack is worth more than three idle minutes (the user's call, 17/12).
    None only when the attack screen itself is gone.

    The countdown can also run out before Next is pressed, and then the
    battle starts by itself. On 21/12 the bot went on pressing a button that
    was no longer there for three minutes. So when Next is gone, or has
    failed `MAX_STUCK` times, the village in front of us is attacked.

    `on_skip` is called once for each village left behind: when another one
    is really there, not when Next is pressed, which may do nothing.
    """
    kill = kill or NullSwitch()
    previous: Loot | None = None
    stuck = 0
    for skipped in range(max_skips + 1):
        frame = device.screenshot()
        if not on_attack_screen(frame, bank):
            log("   non sono sulla schermata d'attacco")
            return None
        loot = read_loot_steady(device, bank, kill=kill)
        if loot.gold is None and loot.elixir is None:
            # Nothing legible at all is a bad frame, not a poor village.
            # Pressing Next on it would spend the toll for no reason.
            log("   bottino illeggibile, rileggo")
            kill.sleep(1.5)
            loot = read_loot_steady(device, bank, kill=kill)
        log(f"   bottino: {loot.describe()}")
        if (on_skip is not None and previous is not None
                and not same_loot(previous, loot)):
            on_skip()
        if loot.worth_attacking(limits.gold, limits.elixir):
            return loot
        stuck = stuck + 1 if same_loot(previous, loot) else 0
        previous = loot
        # Looked at twice: the button may still be sliding in.
        if not next_visible(frame) and not next_visible(device.screenshot()):
            log("   sotto soglia, ma il pulsante Next non c'e' piu': la "
                "battaglia e' gia' partita, attacco comunque questo")
            return loot
        if stuck >= MAX_STUCK:
            log(f"   {MAX_STUCK} Next a vuoto, il villaggio e' sempre lo "
                "stesso: attacco comunque questo")
            return loot
        if skipped == max_skips:
            log(f"   {max_skips} villaggi scartati e nessuno sopra soglia: "
                "attacco comunque questo")
            return loot
        log(f"   sotto soglia (oro {limits.gold:,} / elisir {limits.elixir:,})"
            .replace(",", " ") + ": premo Next")
        device.press(*NEXT_VILLAGE)
        # Wait for the next village to arrive, do not guess how long it
        # takes. A fixed six seconds was not enough once and the run ended
        # with "I am not on the attack screen" while the search was still
        # spinning.
        kill.sleep(settle)
        waited = settle
        while waited < settle + 40 and not on_attack_screen(
                device.screenshot(), bank):
            kill.sleep(1.0)
            waited += 3.0           # the pause plus the frame it takes
    return None


# After a battle the game does not go straight home. A win can put a reward
# chest in the way -- a screen with nothing but the chest and the word
# "Tap!", then a second screen naming the prize with a green Continue. Both
# were met on the first real attack, and both have to be cleared before the
# village is back.
CENTRE_TAP = (800, 430)


def go_home(device, bank: DigitBank, *, kill=None, log=print,
            rounds: int = 12) -> bool:
    """Press on until the village is back. True if it got there.

    The green button is found rather than remembered, because it is Return
    Home on one screen and Continue on the next and they are not in quite the
    same place. Where there is no button the screen wants a tap on the chest
    itself, so the centre is the fallback -- bounded, and checked against the
    village each time round, so it cannot turn into blind tapping.
    """
    from . import panelctl
    from .vision.battle import find_return_home

    kill = kill or NullSwitch()
    for _round in range(rounds):
        kill.check("ritorno al villaggio")
        frame = device.screenshot()
        if panelctl.look(frame, bank).name == "villaggio":
            return True
        button = find_return_home(frame)
        if button is not None:
            log(f"   pulsante verde a {button}")
            device.press(*button)
        else:
            log("   nessun pulsante: tocco il centro")
            device.press(*CENTRE_TAP)
        kill.sleep(4.0)
    return panelctl.look(device.screenshot(), bank).name == "villaggio"


def clear_event_menu(device, *, log=print, frame=None) -> bool:
    """Take a reward if the event menu is up. True if it pressed.

    During the events the game interrupts an attack at damage milestones
    with three rewards to choose between, and nothing can be deployed while
    it is up -- which is the likelier reading of several rounds once blamed
    on the corners. It takes the middle card, the loot one (see
    vision.battle.REWARD_PICK).
    """
    from .vision.battle import find_event_menu

    frame = device.screenshot() if frame is None else frame
    card = find_event_menu(frame)
    if card is None:
        return False
    log(f"   menu evento: prendo la ricompensa di mezzo a {card}")
    device.press(*card)
    return True
