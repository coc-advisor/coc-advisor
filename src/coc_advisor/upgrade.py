"""Spending resources on the wall that is currently selected.

This is the only place in the project that can make the game spend anything,
which is why it lives in one function instead of being copied into each
script. Five guards stand between a caller and a wrong purchase:

1. the popup must read as a wall -- a gold and an elixir button side by side,
   which no other building offers. The name is not read yet, so the pair of
   buttons stands in for it;
2. the price about to be paid must be read confidently, and if the other price
   is legible too the two must agree, because a wall costs the same either way;
3. the balance must cover it;
4. a builder must be free. A wall upgrade is instant but still occupies one
   for that instant, so with 0/4 the game refuses -- only a Wall Ring avoids
   this, and nothing here ever spends one;
5. the game's own confirmation dialog must ask for exactly that price.

Guard 5 is the generous one. Pressing "Migliora" spends nothing: the game
answers with a modal, and only its green Conferma button moves money. So a
disagreement at that point costs nothing to walk away from, and the dialog is
left open for a person to decide.

Afterwards the balance is re-read. If it did not fall by the cost, this says
the upgrade did not take rather than claiming success. That check is what
uncovered the confirmation dialog in the first place.

`builders` and `balances` can be passed in by a caller that read them earlier.
That matters: with the build panel open the HUD shifts, the builder chip is no
longer where its reader looks, and guard 4 would refuse a perfectly good
upgrade. A caller that is about to open the panel should read both first.
"""

from __future__ import annotations

from typing import Callable

import numpy as np

from . import actions, humanize
from .device.game import WindowDevice
from .humanize import Target
from .safety import KillSwitch, NullSwitch
from .vision.builders import Builders, read_builders
from .panelctl import hud_visible
from .vision.confirm import read_confirm
from .vision.digits import DigitBank
from .vision.popup import UpgradeButton, read_popup
from .vision.resources import read_counters

MIN_CONFIDENCE = 0.60

# Exit codes, shared by the scripts that wrap this.
OK = 0
REFUSED = 1
REPORT_ONLY = 10
UNCERTAIN = 20


def money(value: int | None) -> str:
    return "?" if value is None else f"{value:,}".replace(",", " ")


def read_state(
    frame: np.ndarray, bank: DigitBank
) -> tuple[Builders, dict[str, int | None]]:
    """Builders and balances, to be read while the HUD is unobstructed."""
    return (
        read_builders(frame, bank),
        {r.resource: r.amount for r in read_counters(frame, bank)},
    )


def upgrade_selected(
    device: WindowDevice,
    bank: DigitBank,
    *,
    pay: str = "gold",
    yes: bool = False,
    kill: KillSwitch | NullSwitch | None = None,
    log: Callable[[str], None] = print,
    save: Callable[[np.ndarray, str], object] | None = None,
    frame: np.ndarray | None = None,
    builders: Builders | None = None,
    balances: dict[str, int | None] | None = None,
    expect_cost: int | None = None,
    button_at: tuple[int, int] | None = None,
) -> int:
    """Check every guard, then upgrade the selected wall. Returns an exit code."""
    kill = kill or NullSwitch()

    def keep(img: np.ndarray, tag: str) -> None:
        if save is not None:
            log(f"{tag}: {save(img, tag)}")

    if frame is None:
        frame = device.screenshot()
        keep(frame, "prima")

    if button_at is not None:
        # The caller found the button itself and says what it costs.
        #
        # This is the emulator's path. There the popup's cost orbs are too
        # faint to detect reliably, so `find_pay_faces` names the buttons by
        # their faces and tells them apart by colour, and the price comes
        # from the panel row that was pressed to get here -- read off a crisp
        # part of the screen, and white, which is the game saying it can be
        # afforded.
        #
        # Skipping the popup costs one of the five checks, the one where the
        # two printed prices agree with each other. What replaces it is
        # stronger: the game's own confirmation dialog, below, has to ask for
        # exactly `expect_cost` or nothing is paid.
        if expect_cost is None:
            log("\nRIFIUTO: mi e' stato indicato un pulsante ma nessun "
                "importo atteso; non pago una cifra che non conosco.")
            return REFUSED
        bx, by = button_at
        button = UpgradeButton(resource=pay, cost=expect_cost, confidence=1.0,
                               x=bx, y=by, width=60, height=60, inferred=True)
        log(f"pulsante {pay} indicato da chi ha chiamato: ({bx}, {by}), "
            f"prezzo atteso {money(expect_cost)}")
    else:
        popup = read_popup(frame, bank)
        log("pulsanti nel popup:")
        log(popup.describe())

        if not popup.looks_like_wall:
            log(
                "\nRIFIUTO: il popup non ha la firma di un muro "
                "(un pulsante oro e uno elisir affiancati)."
            )
            return REFUSED

        button = popup.by_resource(pay)
        other = popup.by_resource("elixir" if pay == "gold" else "gold")
        assert button is not None and other is not None
        if button.inferred:
            # This button was found by its face, with no price of its own. It may
            # be paid only against a figure from outside the popup that the twin
            # price agrees with -- and the game's own dialog, checked below, has
            # to ask for that same figure. Three sources, independently read.
            if expect_cost is None or other.cost != expect_cost:
                log(
                    f"\nRIFIUTO: il prezzo in {pay} non e' leggibile e non ho un "
                    f"importo atteso che il prezzo in {other.resource} confermi "
                    f"({money(other.cost) if other.cost else 'illeggibile'} "
                    f"contro {money(expect_cost) if expect_cost else 'nessuno'})."
                )
                return REFUSED
            log(
                f"  (il pulsante {pay} e' stato trovato dalla sua faccia; pago "
                f"{money(expect_cost)}, che il prezzo in {other.resource} "
                "conferma e che la finestra del gioco dovra' chiedere)"
            )
        elif button.confidence < MIN_CONFIDENCE:
            log(
                f"\nRIFIUTO: costo {pay} letto con confidenza "
                f"{button.confidence:.2f}, minimo {MIN_CONFIDENCE}."
            )
            return REFUSED
        if (button.cost is not None and other.cost is not None
                and other.cost != button.cost):
            log(
                f"\nRIFIUTO: i due prezzi non coincidono ({money(button.cost)} "
                f"contro {money(other.cost)}); un muro costa uguale in oro e in "
                "elisir, quindi una delle due letture e' sbagliata."
            )
            return REFUSED
        if other.cost is None:
            log(
                f"  (il costo in {other.resource} non e' leggibile: il gioco lo "
                "stampa in rosso quando non te lo puoi permettere)"
            )

    if builders is None:
        builders = read_builders(frame, bank)
    log(f"\n{builders.describe()}")
    if not builders.any_free:
        reason = (
            f"ne risultano liberi {builders.free} su {builders.total}"
            if builders.known
            else "il contatore non e' leggibile in questa schermata"
        )
        log(
            f"\nRIFIUTO: serve almeno un costruttore libero e {reason}.\n"
            "  Il miglioramento di un muro e' istantaneo ma occupa comunque\n"
            "  un costruttore; solo un Anello delle Mura ne fa a meno, e\n"
            "  questo codice non ne spende."
        )
        return REFUSED

    if balances is None:
        balances = {r.resource: r.amount for r in read_counters(frame, bank)}
    held = balances.get(pay)
    cost = button.cost if button.cost is not None else expect_cost
    log("\nsaldi letti: " + "  ".join(f"{k}={money(v)}" for k, v in balances.items()))
    log(f"costo {pay}: {money(cost)}   disponibile: {money(held)}")

    if cost is None or held is None:
        log("\nRIFIUTO: costo o saldo non letti.")
        return REFUSED
    if held < cost:
        log(f"\nRIFIUTO: mancano {money(cost - held)} di {pay}.")
        return REFUSED

    log(
        f"\nAZIONE: click su Migliora ({pay}) a ({button.x}, {button.y}) "
        f"raggio {button.radius}; spesa {money(cost)} {pay}; "
        f"resteranno {money(held - cost)}."
    )
    if not yes:
        log("\nsolo report: serve --yes per cliccare davvero.")
        return REPORT_ONLY

    log(actions.tap(device, Target(button.x, button.y, button.radius), kill=kill).describe())
    kill.sleep(humanize.delay(1.6))
    after = device.screenshot()
    keep(after, "migliora")

    dialog = read_confirm(after, bank)
    if dialog is None:
        log(
            "\nESITO INCERTO: nessuna finestra di conferma e nessuna spesa "
            "rilevata. Controlla a vista."
        )
        return UNCERTAIN
    log(f"finestra di conferma: {dialog.describe()}")
    if dialog.cost is None:
        log(
            "\nRIFIUTO: prezzo sulla finestra di conferma non leggibile."
            "\n  La lascio aperta: non e' stato speso nulla, decidi tu."
        )
        return REFUSED
    if dialog.cost != cost:
        log(
            f"\nRIFIUTO: la finestra chiede {money(dialog.cost)}, non "
            f"{money(cost)} come letto sul pulsante."
            "\n  La lascio aperta: non e' stato speso nulla, decidi tu."
        )
        return REFUSED

    kill.sleep(humanize.delay(0.7))
    log(actions.tap(device, Target(dialog.x, dialog.y, dialog.radius), kill=kill).describe())
    kill.sleep(humanize.delay(2.2))
    after = device.screenshot()
    keep(after, "dopo")

    # Only read the counters if the HUD is actually on screen.
    #
    # When the upgrade came from the Build panel, the panel is still open and
    # covers the right-hand side where the counters live. Read anyway and the
    # counter reader returns the panel's own figures -- a row's price as the
    # gold you own -- and a successful upgrade is reported as uncertain. The
    # caller closes the panel and checks the balance itself; saying so is
    # better than inventing a disagreement.
    if not hud_visible(after):
        log(
            "\nSALDO NON VERIFICATO QUI: la HUD e' coperta (il pannello e'\n"
            "  ancora aperto). Il click e' stato dato e la finestra chiedeva\n"
            "  l'importo giusto; chi ha chiamato deve chiudere il pannello e\n"
            "  rileggere il saldo."
        )
        return OK
    new_balances = {r.resource: r.amount for r in read_counters(after, bank)}
    new_held = new_balances.get(pay)
    log("saldi dopo: " + "  ".join(f"{k}={money(v)}" for k, v in new_balances.items()))
    if new_held is None:
        log("\nESITO INCERTO: saldo non rileggibile. Controlla a vista.")
        return UNCERTAIN
    spent = held - new_held
    if spent == cost:
        log(f"\nESITO: upgrade riuscito, spesi {money(cost)} {pay}.")
        return OK
    log(
        f"\nESITO INCERTO: il saldo e' cambiato di {money(spent)}, atteso "
        f"{money(cost)}. Controlla a vista."
    )
    return UNCERTAIN
