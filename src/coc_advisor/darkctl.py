"""Spending dark elixir: the heroes' pets and the laboratory.

    village -> open panel -> read the number under the icon: 0/1, stop here
            -> its tab -> (laboratory: filter on dark elixir, dearest first)
            -> a row -> its window -> check -> Confirm

Both take days, so they are not looked at every round: once each time the
game is restarted (the user's rule, 25/12), and after twelve hours without.

The laboratory only at exactly 1/1. A second place, 0/2 or 1/2, is the Goblin
Researcher's, and he is paid in gems.

Only dark elixir is ever spent. The row must cost dark elixir and be printed
in white; the window must have a green button with that same price and a drop
of dark elixir on it. Speeding up with gems is a green button too, and it
fails every one of these. Nothing here spends unless `yes` is passed down.
"""
from __future__ import annotations

import time

from . import panelctl, wallctl
from .vision import sections
from .vision.confirm import read_confirm
from .vision.panel import read_rows
from .vision.resources import find_orbs
from .vision.window import close_button

DARK = "dark_elixir"
EVERY = 12 * 3600               # seconds, when the game is never restarted
MAX_TRIES = 3                   # rounds in a row, when the panel plays up

# What a look came to. RETRY: something did not open, worth another go.
DONE, NOTHING, RETRY, UNSURE = "fatto", "niente", "riprova", "incerto"


class Section:
    """One of the two, and when it was last looked at."""

    def __init__(self, name: str, tab: str, *, lab: bool = False) -> None:
        self.name, self.tab, self.lab = name, tab, lab
        self.asked, self.looked_at, self.tries = True, 0.0, 0

    def has_room(self, places: tuple[int, int]) -> bool:
        return places == (1, 1) if self.lab else places[0] > 0

    def ask(self) -> None:
        self.asked, self.tries = True, 0

    def is_due(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return self.asked or now - self.looked_at >= EVERY

    def looked(self, outcome: str, now: float | None = None) -> None:
        """Book a look. One that failed is due again, but not for ever."""
        self.tries = self.tries + 1 if outcome == RETRY else 0
        if outcome == RETRY and self.tries < MAX_TRIES:
            return
        self.asked, self.tries = False, 0
        self.looked_at = time.time() if now is None else now


PETS = Section("famigli", sections.PETS)
LAB = Section("laboratorio", sections.LAB, lab=True)


def ask() -> None:
    """The game has been restarted: look at both again."""
    PETS.ask()
    LAB.ask()


def window_price(frame, bank) -> tuple[int, tuple[int, int]] | None:
    """What an open upgrade window asks in dark elixir, and where to pay it."""
    if close_button(frame) is None:
        return None
    found = read_confirm(frame, bank)
    if found is None or found.cost is None:
        return None
    left, top = found.x - found.width // 2, found.y - found.height // 2
    face = frame[top:top + found.height, left:left + found.width]
    if {o.resource for o in find_orbs(face, min_area=60)} != {DARK}:
        return None
    return found.cost, (found.x, found.y)


def _shut_window(device, kill) -> None:
    """Its own red X, and nothing else: the green button there costs."""
    cross = close_button(device.screenshot())
    if cross is not None:
        device.press(*cross)
        kill.sleep(wallctl.SETTLE)


def one_upgrade(what: Section, device, bank, kill, yes: bool, save, *,
                log=print) -> tuple[str, int]:
    """Start one upgrade there if there is room. (outcome, spent)"""
    def say(text: str) -> None:
        log(f"   {what.name}: {text}")

    _frame, before, _b = wallctl.village_state(device, bank)
    if before is None:
        say("non riconosco il villaggio, riprovo al prossimo giro")
        return RETRY, 0
    held = before.get(DARK)
    if held is None:                        # one bad photo is not a poor village
        _frame, before, _b = wallctl.village_state(device, bank)
        held = (before or {}).get(DARK)
    if held is None:
        say("non leggo quanto elisir nero c'e', riprovo al prossimo giro")
        return RETRY, 0

    _x, frame = panelctl.open_panel(device, bank, kill=kill)
    if not panelctl.panel_is_open(frame, bank):
        say("il pannello Costruisci non si e' aperto")
        return RETRY, 0

    def leave(outcome: str, why: str) -> tuple[str, int]:
        say(why)
        # The game may remember the tab, and the walls are in the first.
        wallctl.to_buildings(device, kill, log=log)
        wallctl.close_panel(device, bank, kill, log=log)
        return outcome, 0

    tab = sections.find_tab(frame, what.tab)
    if tab is None:                         # the panel may still be sliding in
        kill.sleep(1.0)
        frame = device.screenshot()
        tab = sections.find_tab(frame, what.tab)
    if tab is None:
        return leave(NOTHING, "in questo villaggio la sezione non c'e'")
    places = sections.places(frame, what.tab, bank)
    if places is None:
        return leave(RETRY, "non leggo se c'e' un posto libero")
    if not what.has_room(places):
        why = f"nessun posto libero ({places[0]}/{places[1]})"
        if places[0]:
            why += ", solo quello del Goblin, che costa gemme"
        return leave(NOTHING, why)

    for _try in range(2):
        if sections.is_open(frame, what.tab):
            break
        device.press(*tab)
        kill.sleep(wallctl.SETTLE)
        frame = device.screenshot()
    if not sections.is_open(frame, what.tab):
        return leave(RETRY, "la sezione non si e' aperta")

    if what.lab:
        if not wallctl.set_filter(device, kill, DARK, False, log=log, lab=True):
            return leave(RETRY, "il filtro non si e' lasciato impostare")
        frame = device.screenshot()

    # Rows behind a padlock have no price, and so are not among these.
    panel_x, rows = read_rows(frame, bank)
    rows.sort(key=lambda r: r.y)
    if not rows:
        return leave(NOTHING, "nessun miglioramento disponibile")
    payable = [r for r in rows
               if r.resource == DARK and r.cost is not None
               and r.cost <= held
               and panelctl.row_affordable(frame, panel_x, r) is True]
    if not what.lab:
        payable = [r for r in payable if r is rows[0]]
    if not payable:
        first = rows[0].cost
        return leave(NOTHING, "elisir nero insufficiente: il primo costa "
                     f"{'?' if first is None else wallctl._money(first)} e ne "
                     f"ho {wallctl._money(held)}")
    # The first is the dearest; by price too, should the sorting not be.
    row = max(payable, key=lambda r: r.cost)

    target = panelctl.row_target(panel_x, row)
    say(f"posto libero, apro quello da {wallctl._money(row.cost)} di elisir nero")
    device.press(target.x, target.y)
    kill.sleep(wallctl.SETTLE)
    price = None
    for _try in range(3):
        frame = device.screenshot()
        price = window_price(frame, bank)
        if price is not None:
            break
        kill.sleep(1.0)
    save(frame, what.name)
    if price is None or price[0] != row.cost:
        _shut_window(device, kill)
        return leave(RETRY, "la finestra non chiede il prezzo che mi aspetto: "
                     "non pago")
    if not yes:
        _shut_window(device, kill)
        return leave(NOTHING, "prova a vuoto, qui avrei premuto Conferma "
                     "(serve --yes)")

    # Once, never again: paid, the window stays and its green button, in the
    # same place, becomes "Finish Now" with gems. From here on only the X.
    device.press(*price[1])
    kill.sleep(wallctl.SETTLE)
    save(device.screenshot(), f"{what.name}-dopo")
    _shut_window(device, kill)              # none, if all went well
    wallctl.to_buildings(device, kill, log=log)
    wallctl.close_panel(device, bank, kill, log=log)
    _frame, after, _b = wallctl.village_state(device, bank)
    left = None if after is None else after.get(DARK)
    if left is None:
        say("ESITO INCERTO, non rileggo l'elisir nero")
        return UNSURE, 0
    spent = held - left
    if wallctl.was_paid(spent, row.cost):
        say(f"miglioramento avviato (spesi {wallctl._money(spent)} di elisir "
            f"nero)")
        return DONE, spent
    say(f"ESITO INCERTO, elisir nero {wallctl._money(held)} -> "
        f"{wallctl._money(left)}")
    return UNSURE, 0
