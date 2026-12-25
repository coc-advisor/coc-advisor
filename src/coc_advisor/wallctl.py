"""Upgrading walls: the loop, apart from the script that used to hold it.

    village -> open panel -> filter to one resource, cheapest first
            -> pick a wall row -> tap it, the game picks the wall
            -> check the popup agrees -> pay -> confirm -> check the balance

A wall row is one with no build time; an affordable price is white, an
unaffordable one red. Both are read from the screen, never assumed.

This lived in scripts/wall_cycle.py until the launcher needed to call it too.
Nothing here spends on its own: `yes` has to be passed down from whoever
asked.
"""
from __future__ import annotations

from . import panelctl, upgrade
from .vision.builders import find_build_button, read_builders
from .vision.popup import find_pay_faces
from .vision.resources import read_counters
from .vision.sections import FIRST_TAB, first_is_open

NO_WALL, NO_PANEL, LOST = 11, 13, 12
SETTLE = 2.2

# Walls are only worth paying for out of a storage that has something in it.
# Below this the run leaves the resource alone, so a morning of upgrades
# cannot empty the bank down to nothing.
MIN_STORAGE = 200_000        # the user's figure, 20/12

# Which filter to look for walls under, whatever we end up paying with.
#
# Walls take gold or elixir -- the popup offers a button for each -- but the
# panel does not list them symmetrically. Filtered to elixir the walls are
# right there at the top, at 100 000, 200 000 and 500 000. Filtered to gold
# the visible rows are small buildings and traps and the walls are far below
# the fold, and sorting the other way round does not bring them up either.
# So the row is always found under elixir and the payment is made with
# whichever resource was chosen.
FIND_WITH = "elixir"


def choose_resource(balances: dict, *, floor: int = MIN_STORAGE) -> str | None:
    """Which of gold or elixir to spend, or None if neither is full enough.

    Takes whichever has more, provided it clears the floor. Dark elixir is
    not in the running: walls do not take it.
    """
    options = [(name, balances.get(name) or 0) for name in ("gold", "elixir")]
    options = [(name, amount) for name, amount in options if amount > floor]
    if not options:
        return None
    options.sort(key=lambda pair: pair[1], reverse=True)
    return options[0][0]


def village_state(device, bank):
    """Balances and builders, read with the panel shut.

    Both have to be read from the village. With the panel open the right-hand
    side of the screen is the panel, and the counter reader will happily read
    a row's price as the gold you own -- it did exactly that once, and the
    upgrade that followed could not be checked.
    """
    frame = device.screenshot()
    # Both the HUD and the Build button have to be there. The button is what
    # the next click aims at, and the detector returns None when a popup
    # covers it -- which is the moment a fallback guess would press something
    # else. Nothing is pressed from a screen we have not recognised.
    if not panelctl.hud_visible(frame) or find_build_button(frame) is None:
        return frame, None, None
    balances = {r.resource: r.amount for r in read_counters(frame, bank)}
    return frame, balances, read_builders(frame, bank)


FILTER_TRIES = 4

# The sorting the bot itself left the filter on: True cheapest first, False
# dearest first, None not known. The game keeps the filter between one round
# and the next, so while nobody else touches it there is no need to open it
# again (the user's idea, 23/12: fourteen seconds a round). Forgotten whenever
# someone may have been at the game: a restart of it or of the bot, a pause.
_left_on: bool | None = None


def forget_filter() -> None:
    global _left_on
    _left_on = None


def set_filter(device, kill, resource: str, cheapest: bool = True,
               *, log=print, lab: bool = False) -> bool:
    """Point the panel's filter at one resource, one sorting, any type.

    `lab`: the laboratory's own, laid out differently and kept apart by the
    game, so what is known of the walls' filter still holds.

    Whatever the player left selected, nothing at all included. Every button
    is read before it is pressed, because pressing one that is on turns it
    off, and read again afterwards: a tap can be lost.
    """
    global _left_on
    buttons = panelctl.FILTER_LAB if lab else panelctl.FILTER_RESOURCE

    def lit(shot):
        # Said only when it matters: the default is the walls'.
        return panelctl.read_filter(shot, buttons) if lab \
            else panelctl.read_filter(shot)
    if not lab:
        _left_on = None                 # until it has been read back
    frame = device.screenshot()
    for _try in range(2):
        if panelctl.filter_is_open(frame):
            break
        device.press(*panelctl.FILTER_BUTTON)
        kill.sleep(SETTLE)
        frame = device.screenshot()
    if not panelctl.filter_is_open(frame):
        log("   il pannello dei filtri non si e' aperto")
        return False

    wanted = (resource, cheapest)
    for _try in range(FILTER_TRIES):
        got, types = lit(frame), panelctl.lit_types(frame)
        if got == wanted and not types:
            break
        presses = list(types)
        if got[0] != resource:
            presses.append(buttons[resource])
        if got[1] != cheapest:
            presses.append(panelctl.FILTER_SORT[cheapest])
        for rect in presses:
            target = panelctl.filter_centre(rect)
            device.press(target.x, target.y)
            kill.sleep(1.0)
        kill.sleep(SETTLE - 1.0)
        frame = device.screenshot()
        if not panelctl.filter_is_open(frame):
            log("   il pannello dei filtri si e' chiuso da solo")
            return False
    got, types = lit(frame), panelctl.lit_types(frame)
    device.press(*panelctl.FILTER_BUTTON)          # close the dialog
    kill.sleep(SETTLE)
    if got != wanted or types:
        log(f"   il filtro e' rimasto su {got}, volevo {wanted}"
            + (" (e un tipo e' ancora acceso)" if types else ""))
        return False
    if resource == FIND_WITH and not lab:
        _left_on = cheapest
    log(f"   filtro: {resource}, "
        f"{'dal piu\' economico' if cheapest else 'dal piu\' caro'}")
    return True


def can_pay(frame, panel_x, row, pay: str, listed_in: str,
            balances: dict, floor: int = 0) -> bool:
    """Whether this wall row can be paid in `pay`.

    The rows are listed under the `listed_in` filter, and the game paints a
    row's price red when *that* resource is short. A wall costs the same in
    gold and in elixir, so when paying in the other resource the colour says
    nothing: on 17/12 the bot meant to pay 2 000 000 in gold with 3 400 000
    in hand, saw the price red because elixir was at 1 900 000, and skipped
    the wall three times. So then the price is checked against the balance
    of what is actually being paid.

    And what is left must still clear the floor. The floor used to be
    checked only before paying: with 1 632 783 gold and a 1 500 000 wall
    the bot paid and left 132 783, well under the 500 000 the user keeps
    in hand.
    """
    have = balances.get(pay)
    if row.cost is None or have is None:
        return False
    if have - row.cost < floor:
        return False
    if pay == listed_in:
        return panelctl.row_affordable(frame, panel_x, row) is True
    return True


def out_of_reach(walls) -> bool:
    """Whether walls that cannot be paid, listed cheapest first, settle it.

    They do: any other wall costs more, so the dearest-first list has nothing
    to add. Not when a price was not read -- that one could be anything.
    """
    return bool(walls) and all(r.cost is not None for r in walls)


def _money(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def held_back_by_floor(walls, pay: str, balances: dict,
                       floor: int) -> str | None:
    """The line to log when a wall was affordable but for the floor.

    Without it a skipped wall looks like a fault: the user saw the gold
    there, the wall there, and a bot that walked away.
    """
    have = balances.get(pay)
    costs = sorted(r.cost for r in walls
                   if r.cost is not None and have is not None
                   and r.cost <= have and have - r.cost < floor)
    if not costs:
        return None
    name = {"gold": "oro", "elixir": "elisir"}.get(pay, pay)
    return (f"   muro saltato per scelta, non per errore: costa "
            f"{_money(costs[0])} e ho {_money(have)} di {name}. "
            f"Resterebbero {_money(have - costs[0])}, sotto i "
            f"{_money(floor)} da lasciare in cassa")


def was_paid(spent: int, cost: int) -> bool:
    """Whether the balance fell by the price of the wall.

    Not to the last unit: collectors pay in while the bot is working, and
    the counter may still be rolling when it is read. On 21/12 a 500 000 wall
    showed as 499 995 and was left out of the day's tally.
    """
    return cost * 0.98 <= spent <= cost


def to_buildings(device, kill, *, log=print) -> bool:
    """Put the open panel on its first tab, the only one with the walls.

    False only when another tab is open and stays open. If none can be told
    to be, the panel is left as it is: the rows will say what they are.
    """
    for _try in range(3):
        if first_is_open(device.screenshot()) is not False:
            return True
        log("   il menu Costruisci e' su un'altra sezione: torno alla prima")
        device.press(*FIRST_TAB)
        kill.sleep(SETTLE)
    if first_is_open(device.screenshot()) is not False:
        return True
    log("   il menu Costruisci non torna alla prima sezione")
    return False


def close_panel(device, bank, kill, *, log=print) -> bool:
    """Shut the panel with its own X, and make sure the village is back.

    The X is checked by its result, not trusted by its position. An earlier
    version of this project closed the game window because it pressed a fixed
    offset from a corner that it believed was the panel's.
    """
    device.press(*panelctl.PANEL_CLOSE)
    kill.sleep(SETTLE)
    frame = device.screenshot()
    if panelctl.hud_visible(frame):
        return True
    log("   il pannello non si e' chiuso: non premo altro")
    return False


def one_wall(device, bank, kill, pay: str, yes: bool, save,
             *, log=print, find_with: str = FIND_WITH,
             floor: int = 0) -> int:
    frame, balances, builders = village_state(device, bank)
    if balances is None:
        log("   non riconosco il villaggio, premo Indietro e riprovo")
        device.back()
        kill.sleep(SETTLE)
        frame, balances, builders = village_state(device, bank)
    if balances is None:
        log("non sono sul villaggio: mi fermo senza premere nulla")
        return LOST
    log(f"saldi: {balances}   {builders.describe()}")

    panel_x, frame = panelctl.open_panel(device, bank, kill=kill)
    if not panelctl.panel_is_open(frame, bank):
        log("il pannello Costruisci non si e' aperto")
        return NO_PANEL
    if first_is_open(frame) is False:
        if not to_buildings(device, kill, log=log):
            close_panel(device, bank, kill, log=log)
            return NO_PANEL
        frame = device.screenshot()
    # Try cheapest-first, then dearest-first. The panel only shows its top
    # rows, and sorted cheapest-first the gold list is all small buildings
    # -- the walls, at 200 000 and up, sit far below the fold. Elixir has
    # few cheap entries so its walls show either way. Rather than scroll,
    # ask the game to sort the other way round and look again.
    affordable, every_wall = [], []

    def look(shot):
        """The walls in this photo, and those of them that can be paid."""
        left, walls = panelctl.wall_rows(shot, bank)
        return left, walls, [r for r in walls
                             if can_pay(shot, left, r, pay, find_with,
                                        balances, floor)]

    orders = (True, False)
    if _left_on is not None and find_with == FIND_WITH:
        # The filter should still be as we left it. The photo is the proof:
        # walls in it, or the filter is set again from the start.
        for again in (False, True):
            if again:                   # the list may still be sliding in
                frame = device.screenshot()
            panel_x, walls, affordable = look(frame)
            if affordable:
                break
        if walls:
            log(f"   muri gia' in vista, non tocco il filtro: "
                f"{[r.cost for r in walls]}   "
                f"pagabili: {[r.cost for r in affordable]}")
        if affordable or (_left_on and out_of_reach(walls)):
            every_wall, orders = walls, ()
        else:
            log("   rimetto il filtro")

    for cheapest in orders:
        if not set_filter(device, kill, find_with, cheapest, log=log):
            close_panel(device, bank, kill, log=log)
            return NO_PANEL
        frame = device.screenshot()
        panel_x, walls, affordable = look(frame)
        if panel_x is None:
            close_panel(device, bank, kill, log=log)
            return NO_PANEL
        every_wall += walls
        log(f"   righe muro: {[r.cost for r in walls]}"
            f"   pagabili: {[r.cost for r in affordable]}")
        if affordable or (cheapest and out_of_reach(walls)):
            break
        log("   nessun muro con questo ordinamento, provo l'altro")
    if not affordable:
        log(held_back_by_floor(every_wall, pay, balances, floor)
            or "nessun muro pagabile in questa lista")
        close_panel(device, bank, kill, log=log)
        return NO_WALL

    row = affordable[0]
    target = panelctl.row_target(panel_x, row)
    log(f"   premo la riga da {row.cost} {row.resource}")
    device.press(target.x, target.y)
    # Give the camera time to finish flying to the wall. While it moves,
    # every frame of the recording is smeared and the cost orbs lose their
    # colour, so the sharpest-frame rule has nothing sharp to choose.
    kill.sleep(SETTLE + 3.0)

    # Find the two pay buttons by their faces, and tell them apart by
    # colour. Retry a couple of times: the frames come from a recording and
    # not all of them are worth reading. The buttons do not move, so reading
    # again settles it.
    frame, faces = None, {}
    for attempt in range(3):
        frame = device.screenshot()
        faces = find_pay_faces(frame)
        if pay in faces:
            break
        log(f"   lettura {attempt + 1}: facce trovate {sorted(faces)}")
        kill.sleep(1.6)
    save(frame, "riga-premuta")
    if pay not in faces:
        log(f"   non trovo il pulsante {pay} dopo tre letture: non premo nulla")
        close_panel(device, bank, kill, log=log)
        return NO_WALL
    log(f"   pulsante {pay} a {faces[pay]}, prezzo atteso {row.cost} dalla riga")

    code = upgrade.upgrade_selected(
        device, bank, pay=pay, yes=yes, kill=kill, log=log, save=save,
        frame=frame, builders=builders, balances=balances,
        expect_cost=row.cost, button_at=faces[pay],
    )
    close_panel(device, bank, kill, log=log)
    if code != upgrade.OK:
        return code

    _frame, after, _b = village_state(device, bank)
    if after is None or after.get(pay) is None:
        log("ESITO INCERTO: non rileggo il saldo")
        return upgrade.UNCERTAIN
    spent = (balances.get(pay) or 0) - after[pay]
    if was_paid(spent, row.cost):
        log(f"RIUSCITO: {pay} {balances[pay]} -> {after[pay]} (-{spent})")
        return upgrade.OK
    log(f"ESITO INCERTO: speso {spent}, atteso {row.cost}")
    return upgrade.UNCERTAIN
