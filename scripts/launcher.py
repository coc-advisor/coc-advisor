#!/usr/bin/env python
"""A window to start and stop the bot, and to watch what it is doing.

The settings are read once, when you press Avvia, and handed to the runner
as arguments; while it runs they are greyed out. To change anything you stop
it and start it again. That is simpler to reason about than a loop whose
target moves, and it is how the bot this project was compared against works
too.

The runner is a separate process, not a thread: if it falls over, the window
stays up and shows why. Everything it prints also lands in
stato/log-<date>.txt, which the "Apri log" button opens.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import ttk

import customtkinter as ctk

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "src"))

from coc_advisor import diario, medie     # noqa: E402

RUNNER = HERE / "scripts" / "runner.py"
SAVED = HERE / "stato" / "launcher.json"
STEP = 100_000
ATTACK_DEFAULT = 400_000
KEEP_DEFAULT = 200_000
BURST_DEFAULT = 8_000_000
OTHER_DEVICE_DEFAULT = 8          # minutes
# Shown under the walls, not working yet (user, 23/12). Dark elixir only.
COMING_SOON = ("Miglioramento famigli (elisir nero)",
               "Miglioramento truppe / pozioni (elisir nero)")
LOG_LINES = 1500
FARM_ROUNDS_DEFAULT = 10
PAUSE_FILE = HERE / "stato" / "pausa"      # see pause_point in runner.py

# There used to be a "Spendi davvero" box. A bot like this is meant to
# spend, so it left the window (the user's call, 20/12) and pressing Avvia is
# the go-ahead. Set this to False to have it stop before every paying click.
SPEND_FOR_REAL = True

HOME, BUILDER = "Villaggio principale", "Villaggio secondario"


@dataclass(frozen=True)
class Strategy:
    key: str
    name: str
    summary: str
    how: str
    army: str
    ready: bool = True


HOME_STRATEGIES = (
    Strategy(
        "edrag", "Draghi elettrici in fila",
        "Rende di più. Vuole un esercito preciso.",
        "Cerca il municipio nemico e sceglie il lato del villaggio più "
        "vicino.\n\n"
        "Schiera i draghi elettrici in fila su quel lato, con le mongolfiere "
        "subito dietro. Poi mette eroi e macchina d'assedio nel punto più "
        "vicino al municipio.\n\n"
        "Le furie cadono lungo la strada verso il municipio, tutte le altre "
        "pozioni sul municipio. Dopo qualche secondo attiva le abilità degli "
        "eroi e rimette in campo quello che è avanzato.",
        "•  Draghi elettrici: riempi l'esercito, 9 o 10 bastano. Vanno "
        "bene anche i draghi normali.\n"
        "•  Mongolfiere: con i posti che avanzano, facoltative.\n"
        "•  Pozioni: 5 furie. Nei posti che restano fulmini o terremoti.\n"
        "•  Eroi: tutti quelli che hai liberi.\n"
        "•  Macchina d'assedio: dirigibile o sganciapietre."),
    Strategy(
        "angolo", "Tutto in un angolo",
        "Va con qualsiasi esercito, ma rende meno.",
        "Sceglie a caso uno dei quattro angoli e ci schiera tutto quello che "
        "trova nella barra: truppe, eroi, assedio e pozioni.\n\n"
        "Non guarda com'è fatto il villaggio nemico. Nelle prove ha preso "
        "circa 450 000 d'oro ad attacco, contro i 730 000 dei draghi "
        "elettrici.",
        "•  Qualsiasi esercito, purché sia pieno.\n"
        "•  Meglio truppe resistenti o volanti: entrano tutte dallo stesso "
        "punto."),
)
BUILDER_STRATEGIES = (
    Strategy(
        "streghe", "Eroe e streghe notturne",
        "Partono da lontano, l'eroe davanti.",
        "Schiera nell'angolo sinistro o destro del campo, a caso, il più "
        "lontano possibile dal villaggio: lungo la strada l'eroe carica "
        "l'abilità e le streghe evocano più pipistrelli.\n\n"
        "Schiera l'eroe, mezzo secondo dopo una strega notturna, e dopo "
        "altri due secondi e mezzo tutte le altre. Se l'eroe è in "
        "miglioramento parte direttamente con le streghe.\n\n"
        "Se fai tre stelle e si apre la seconda metà del villaggio, ripete "
        "tutto con le truppe rimaste.\n\n"
        "Ogni 3 attacchi svuota il carretto dell'elisir.",
        "•  Solo streghe notturne, in tutti i posti.\n"
        "•  Macchina da guerra o elicottero da guerra, se è libero."),
    Strategy(
        "elisir", "Fast Elixir Farm - attack and quit",
        "Veloce, ma perdi trofei a ogni giro.",
        "Schiera una carta in un punto a caso, dopo circa un secondo si "
        "arrende e torna al villaggio. Il gioco paga dell'elisir per ogni "
        "attacco iniziato, anche allo 0%: nelle prove circa 140 000 a giro.\n\n"
        "ATTENZIONE: ogni resa fa perdere trofei. Per questo scegli quanti "
        "giri fare: finiti quelli, il bot si ferma.\n\n"
        "L'elisir arriva nel carretto in alto nel villaggio, che ne tiene "
        "800 000. Il bot lo svuota ogni 3 giri e alla fine. Ogni ricompensa "
        "compare solo quando anche l'avversario ha finito il suo attacco: "
        "se il carretto è ancora vuoto, il bot riprova più avanti.",
        "•  Qualsiasi: basta una carta sola, eroe o truppa."),
)

# -- look -----------------------------------------------------------------

BG = "#16181c"
PANEL = "#1e2126"
FIELD = "#292d34"
LINE = "#343942"
INK = "#eceae4"
MUTED = "#9a9ea6"
GOLD = "#e3b04b"
GOLD_HOVER = "#f0c264"
ON_GOLD = "#201a0c"
GOLD_DEEP = "#7a5c1c"            # these four go behind light text
GREEN_DEEP = "#1f8a4c"
BLUE_DEEP = "#2f5f9e"
RED_DEEP = "#a83a34"
GREEN = "#5fc489"
RED = "#e5736b"
BLUE = "#84aee6"
LOG_BG = "#101215"

FACE = "Segoe UI"
UI = (FACE, 13)
UI_SMALL = (FACE, 12)
UI_BOLD = (FACE, 13, "bold")
UI_SECTION = (FACE, 14, "bold")
UI_TITLE = (FACE, 20, "bold")
UI_HERO = (FACE, 34, "bold")
UI_NUMBER = (FACE, 19, "bold")
MONO = ("Consolas", 12)

ATTACCHI_CASA = "attacchi_casa"      # worked out, not on file: see counted()

TILES = (
    (diario.MURI, "Muri migliorati"),
    (ATTACCHI_CASA, "Attacchi principale"),
    (diario.ATTACCHI_COSTRUTTORE, "Attacchi secondario"),
    (diario.SPESO, "Speso nei muri"),
    (diario.ORO, "Oro guadagnato"),
    (diario.ELISIR, "Elisir guadagnato"),
)
# What an attack brings in on average (user, 23/12), under the tiles.
AVERAGES = (
    (diario.ORO, "Oro ad attacco"),
    (diario.ELISIR, "Elisir ad attacco"),
)
# Worth having at hand when something looks off, not worth a tile.
FOOTNOTE = (
    (diario.SCARTATI, "villaggi saltati"),
    (diario.RECUPERI, "recuperi"),
    (diario.RIAVVII, "riavvii del gioco"),
)


def counted(counts: dict, key: str) -> int:
    """One number of a day's tally, the main village's attacks included."""
    if key == ATTACCHI_CASA:
        return diario.home_attacks(counts)
    return int(counts.get(key, 0))


def per_attack(counts: dict, key: str) -> str:
    """The day's gold or elixir over its attacks, or a dash without any.

    Only the main village's attacks: the Builder Base's bring nothing into
    these two counts and would drag the average down.
    """
    attacks = diario.home_attacks(counts)
    return spaced(round(int(counts.get(key, 0)) / attacks)) if attacks else "—"


def console_python() -> str:
    """python.exe next to whatever is running the window.

    The window runs under pythonw, which has no console. A runner started
    from it with no console makes every adb call open a window of its own.
    python.exe with CREATE_NO_WINDOW gets a hidden console instead, and
    everything it starts shares it.
    """
    here = Path(sys.executable)
    if here.name.lower() == "pythonw.exe":
        sibling = here.with_name("python.exe")
        if sibling.exists():
            return str(sibling)
    return str(here)


def spaced(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def elapsed(seconds: float) -> str:
    """1h 05m 09s while it runs, so the pill visibly moves."""
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02}m"
    return f"{minutes}m {secs:02}s"


def line_tag(line: str) -> str | None:
    """Which colour a line of the runner's output gets."""
    low = line.lower()
    if "per scelta" in low:         # says "non per errore": not an error
        return "warn"
    if "[ok ]" in low or "riuscito" in low or "migliorato" in low \
            or "recuperato" in low or "tutti i controlli passati" in low:
        return "ok"
    if "[no ]" in low or "traceback" in low or "error" in low \
            or "non riesco" in low or "non e' passato" in low \
            or "interrotto" in low or "non e' comparsa" in low:
        return "bad"
    if low.startswith("--- giro") or low.startswith("====") \
            or low.startswith("$ "):
        return "head"
    if "azione:" in low or "spesa" in low or "ricerca avversario" in low \
            or "riavvio clash" in low \
            or low.startswith("timer"):
        return "warn"
    return None


def label(parent, text: str = "", *, font=UI, colour=INK, wrap: int = 0,
          **kw) -> ctk.CTkLabel:
    return ctk.CTkLabel(parent, text=text, font=font, text_color=colour,
                        fg_color="transparent", justify="left", anchor="w",
                        wraplength=wrap, height=kw.pop("height", 20), **kw)


def link(parent, text: str, command) -> ctk.CTkButton:
    return ctk.CTkButton(parent, text=text, command=command, font=UI_SMALL,
                         fg_color="transparent", hover_color=FIELD,
                         text_color=GOLD, height=26, width=20,
                         corner_radius=6)


def segmented(parent, values, variable=None, command=None, **kw):
    return ctk.CTkSegmentedButton(
        parent, values=list(values), variable=variable, command=command,
        font=UI_BOLD, fg_color=FIELD, unselected_color=FIELD,
        unselected_hover_color=LINE, selected_color=GOLD_DEEP,
        selected_hover_color=GOLD_DEEP, text_color=INK,
        text_color_disabled=MUTED, corner_radius=8, border_width=3, **kw)


class NumberField(ctk.CTkFrame):
    """A number with a minus and a plus either side, typed in or stepped.

    The buttons repeat while held; the mouse wheel and the up and down keys
    step too. What is typed is read when the field loses focus, on Enter,
    and once more by `commit()` when the run starts. Thousands are shown
    with spaces, and any spaces typed are ignored.
    """

    REPEAT_AFTER, REPEAT_EVERY = 400, 70

    def __init__(self, parent, var: tk.IntVar, *, step: int, low: int,
                 high: int, width: int = 96, unit: str = "") -> None:
        super().__init__(parent, fg_color=FIELD, corner_radius=8)
        self.var, self.step, self.low, self.high = var, step, low, high
        self.enabled = True
        self._held = None
        self.text = tk.StringVar(value=spaced(var.get()))
        self.minus = self._button("\u2212", -1)
        self.minus.pack(side="left", padx=2, pady=2)
        self.entry = ctk.CTkEntry(self, textvariable=self.text, width=width,
                                  height=28, justify="right", font=UI,
                                  fg_color=FIELD, border_width=0,
                                  text_color=INK)
        self.entry.pack(side="left")
        if unit:
            label(self, unit, font=UI_SMALL, colour=MUTED).pack(
                side="left", padx=(0, 6))
        self.plus = self._button("+", +1)
        self.plus.pack(side="left", padx=2, pady=2)
        for key, sign in (("<Up>", +1), ("<Down>", -1)):
            self.entry.bind(key, lambda _e, d=sign: self.bump(d))
        self.entry.bind("<MouseWheel>",
                        lambda e: self.bump(+1 if e.delta > 0 else -1))
        self.entry.bind("<FocusOut>", lambda _e: self.commit())
        self.entry.bind("<Return>", lambda _e: self.commit())
        var.trace_add("write", lambda *_: self._show())

    def _button(self, text: str, sign: int) -> ctk.CTkButton:
        button = ctk.CTkButton(self, text=text, width=28, height=28,
                               corner_radius=6, fg_color="transparent",
                               hover_color=LINE, text_color=INK,
                               text_color_disabled=LINE, font=UI_SECTION)
        button.bind("<ButtonPress-1>", lambda _e: self._press(sign))
        button.bind("<ButtonRelease-1>", lambda _e: self._release())
        return button

    def _press(self, sign: int) -> None:
        self._release()
        self.bump(sign)
        self._held = self.after(self.REPEAT_AFTER, lambda: self._repeat(sign))

    def _repeat(self, sign: int) -> None:
        self.bump(sign)
        self._held = self.after(self.REPEAT_EVERY, lambda: self._repeat(sign))

    def _release(self) -> None:
        if self._held is not None:
            self.after_cancel(self._held)
            self._held = None

    def _read(self) -> int | None:
        digits = "".join(ch for ch in self.text.get() if ch.isdigit())
        return int(digits) if digits else None

    def _show(self) -> None:
        try:
            self.text.set(spaced(self.var.get()))
        except tk.TclError:
            pass

    def limits(self, *, step: int, low: int, high: int) -> None:
        self.step, self.low, self.high = step, low, high

    def commit(self) -> int | None:
        """Read what is typed, keep it within range; None if it is empty."""
        value = self._read()
        if value is None:
            return None
        value = max(self.low, min(self.high, value))
        self.var.set(value)
        self._show()
        return value

    def bump(self, sign: int) -> str:
        if not self.enabled:
            return "break"
        value = self._read()
        if value is None:
            value = self.var.get()
        value = max(self.low, min(self.high, value + sign * self.step))
        self.var.set(value)
        self._show()
        return "break"

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        self._release()
        for widget in (self.entry, self.minus, self.plus):
            widget.configure(state="normal" if on else "disabled")
        self.entry.configure(text_color=INK if on else MUTED)


class Launcher:
    def __init__(self, root) -> None:
        self.root = root
        root.title("coc-advisor")
        root.configure(fg_color=BG)
        # Sized for the screen it is on: at 125% a 1080p one is only 864
        # tall, taskbar included.
        scale = ctk.ScalingTracker.get_window_scaling(root)
        room = int(root.winfo_screenheight() / scale) - 100
        root.geometry(f"1240x{max(640, min(840, room))}")
        root.minsize(1080, 640)

        self.process: subprocess.Popen | None = None
        self.started_at: float | None = None
        self.stop_at: float | None = None
        self.state = "fermo"
        self.lines: queue.Queue[str] = queue.Queue()
        self.switches: list = []          # greyed out while the bot runs
        self.fields: list[NumberField] = []

        self.village = tk.StringVar(value=HOME)
        self.attack_on = tk.BooleanVar(value=True)
        self.walls_on = tk.BooleanVar(value=True)
        self.coming_soon: list[ctk.CTkSwitch] = []
        self.strategy = tk.StringVar(value="edrag")
        self.builder_strategy = tk.StringVar(value="streghe")
        self.farm_rounds = tk.IntVar(value=FARM_ROUNDS_DEFAULT)
        self.breaks_on = tk.BooleanVar(value=True)
        self.stay_awake = tk.BooleanVar(value=True)
        self.handle_memu = tk.BooleanVar(value=True)
        self.min_gold = tk.IntVar(value=ATTACK_DEFAULT)
        self.min_elixir = tk.IntVar(value=ATTACK_DEFAULT)
        self.min_storage = tk.IntVar(value=KEEP_DEFAULT)
        self.burst_above = tk.IntVar(value=BURST_DEFAULT)
        self.other_device = tk.IntVar(value=OTHER_DEVICE_DEFAULT)
        # The timer's length is remembered, the timer itself is not: a bot
        # that stops at night because of last week's tick is a nasty surprise.
        self.timer_on = tk.BooleanVar(value=False)
        self.timer_hours = tk.IntVar(value=2)
        self.timer_mins = tk.IntVar(value=0)
        self.timer_closes = tk.BooleanVar(value=False)
        self._load()

        self._build()
        self._show_village()
        self._show_state("fermo")
        self._refresh_tally()
        self._drain()
        self._tick()
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    # -- layout -----------------------------------------------------------

    def _build(self) -> None:
        header = ctk.CTkFrame(self.root, fg_color=BG, corner_radius=0)
        header.pack(fill="x", padx=20, pady=(16, 12))
        label(header, "coc-advisor", font=UI_TITLE, height=30).pack(side="left")
        self.countdown = label(header, font=UI_BOLD, colour=GOLD)
        self.countdown.pack(side="right")

        body = ctk.CTkFrame(self.root, fg_color=BG, corner_radius=0)
        body.pack(fill="both", expand=True, padx=20, pady=(0, 20))
        left = ctk.CTkFrame(body, fg_color=PANEL, corner_radius=12, width=430)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        right = ctk.CTkFrame(body, fg_color=BG, corner_radius=0)
        right.pack(side="left", fill="both", expand=True, padx=(20, 0))

        self.tab = tk.StringVar(value="Attacco")
        segmented(left, ("Attacco", "Impostazioni"), self.tab,
                  self._show_page).pack(fill="x", padx=16, pady=(16, 8))
        self._build_controls(left)
        self.pages = {
            "Attacco": ctk.CTkFrame(left, fg_color=PANEL, corner_radius=0),
            "Impostazioni": ctk.CTkScrollableFrame(
                left, fg_color=PANEL, corner_radius=0,
                scrollbar_button_color=LINE,
                scrollbar_button_hover_color=MUTED),
        }
        self._build_attack(self.pages["Attacco"])
        self._build_settings(self.pages["Impostazioni"])
        self._show_page("Attacco")
        self._build_tally(right)
        self._build_log(right)
        self._arrange()

    def _show_page(self, name: str) -> None:
        self.tab.set(name)
        for page in self.pages.values():
            page.pack_forget()
        self.pages[name].pack(fill="both", expand=True, padx=(16, 8), pady=4)

    def _switch(self, parent, text: str, var, note: str = "",
                command=None) -> ctk.CTkSwitch:
        switch = ctk.CTkSwitch(parent, text=text, variable=var, font=UI_BOLD,
                               text_color=INK, text_color_disabled=MUTED,
                               fg_color=LINE, progress_color=GOLD,
                               button_color=INK, button_hover_color="#ffffff",
                               command=command)
        switch.pack(anchor="w", pady=(10, 0))
        self.switches.append(switch)
        if note:
            label(parent, note, font=UI_SMALL, colour=MUTED, wrap=330).pack(
                anchor="w", padx=(46, 0))
        return switch

    def _coming_soon(self, parent, text: str) -> None:
        """An option on show but not written yet: off, and it stays off.

        Not among `switches`, which come back on when the bot stops, and not
        remembered: nothing reads it.
        """
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", padx=(0, 8), pady=(8, 0))
        switch = ctk.CTkSwitch(row, text=text, font=UI_BOLD,
                               text_color=INK, text_color_disabled=MUTED,
                               fg_color=LINE, progress_color=GOLD,
                               button_color=MUTED, state="disabled")
        switch.pack(side="left")
        self.coming_soon.append(switch)
        label(row, "Coming soon", font=UI_SMALL, colour=GOLD).pack(
            side="right")

    def _build_attack(self, page) -> None:
        label(page, "Dove attacca", font=UI_SECTION).pack(anchor="w",
                                                          pady=(8, 6))
        self.village_menu = segmented(page, (HOME, BUILDER), self.village,
                                      lambda _v: self._show_village())
        self.village_menu.pack(fill="x", padx=(0, 8))
        self.switches.append(self.village_menu)

        self.village_pages = {
            HOME: ctk.CTkFrame(page, fg_color=PANEL, corner_radius=0),
            BUILDER: ctk.CTkFrame(page, fg_color=PANEL, corner_radius=0)}
        home, builder = (self.village_pages[v] for v in (HOME, BUILDER))
        self._switch(home, "Attacca", self.attack_on)
        self._strategies(home, HOME_STRATEGIES, self.strategy)
        self._switch(home, "Migliora i muri", self.walls_on,
                     "Un muro a giro, con la risorsa più abbondante.")
        for text in COMING_SOON:
            self._coming_soon(home, text)
        label(builder, "Strategia", font=UI_SECTION).pack(anchor="w",
                                                          pady=(14, 0))
        self._strategies(builder, BUILDER_STRATEGIES, self.builder_strategy)
        self.farm_box = ctk.CTkFrame(builder, fg_color="transparent")
        row = ctk.CTkFrame(self.farm_box, fg_color="transparent")
        row.pack(fill="x", padx=(0, 8))
        label(row, "Quanti giri fare", font=UI_BOLD).pack(side="left")
        field = NumberField(row, self.farm_rounds, step=1, low=1, high=100,
                            width=44, unit="giri")
        field.pack(side="right")
        self.fields.append(field)
        label(self.farm_box, "Più giri fai, più trofei perdi. Finiti i giri "
              "il bot si ferma.", font=UI_SMALL, colour=GOLD,
              wrap=370).pack(anchor="w", pady=(4, 0))
        self.builder_note = label(
            builder, "Qui il bot attacca soltanto: i muri li migliora nel "
            "villaggio principale.", font=UI_SMALL, colour=MUTED, wrap=370)
        self.builder_note.pack(anchor="w", pady=(12, 0))
        self.builder_strategy.trace_add("write",
                                        lambda *_: self._show_farming())
        self._show_farming()

    def farming(self) -> bool:
        return (self.village.get() == BUILDER
                and self.builder_strategy.get() == "elisir")

    def _show_farming(self) -> None:
        """How many rounds to do: asked only for the surrender strategy."""
        if self.builder_strategy.get() == "elisir":
            self.farm_box.pack(fill="x", pady=(12, 0),
                               before=self.builder_note)
        else:
            self.farm_box.pack_forget()

    def _strategies(self, parent, strategies, var) -> None:
        for strategy in strategies:
            row = ctk.CTkFrame(parent, fg_color=FIELD, corner_radius=8)
            row.pack(fill="x", pady=(8, 0), padx=(0, 8))
            words = ctk.CTkFrame(row, fg_color="transparent")
            words.pack(side="left", padx=12, pady=8)
            radio = ctk.CTkRadioButton(
                words, text=strategy.name, value=strategy.key, variable=var,
                font=UI_BOLD, text_color=INK, text_color_disabled=MUTED,
                fg_color=GOLD, hover_color=GOLD_HOVER, border_color=MUTED,
                radiobutton_width=18, radiobutton_height=18, height=22)
            radio.pack(anchor="w")
            if strategy.ready:
                self.switches.append(radio)
            else:
                radio.configure(state="disabled")
            label(words, strategy.summary, font=UI_SMALL, colour=MUTED,
                  wrap=280).pack(anchor="w", padx=(26, 0))
            if strategy.ready:
                ctk.CTkButton(
                    row, text="?", width=30, height=30, corner_radius=15,
                    font=UI_SECTION, fg_color=LINE, hover_color=GOLD,
                    text_color=INK,
                    command=lambda s=strategy: self._explain(s)).pack(
                    side="right", padx=12)

    def _show_village(self) -> None:
        for page in self.village_pages.values():
            page.pack_forget()
        self.village_pages[self.village.get()].pack(fill="x")

    def _explain(self, strategy: Strategy) -> None:
        old = getattr(self, "help", None)
        if old is not None and old.winfo_exists():
            old.destroy()
        self.help = window = ctk.CTkToplevel(self.root, fg_color=PANEL)
        window.title(strategy.name)
        window.resizable(False, False)
        window.transient(self.root)
        label(window, strategy.name, font=UI_TITLE, height=30).pack(
            anchor="w", padx=24, pady=(20, 12))
        # The army first: it is the part nobody can guess from outside.
        army = ctk.CTkFrame(window, fg_color=FIELD, corner_radius=10)
        army.pack(fill="x", padx=24)
        label(army, "Che esercito ti serve", font=UI_SECTION,
              colour=GOLD).pack(anchor="w", padx=16, pady=(12, 4))
        label(army, strategy.army, wrap=440).pack(anchor="w", padx=16,
                                                  pady=(0, 14))
        label(window, "Come funziona", font=UI_SECTION).pack(
            anchor="w", padx=24, pady=(16, 4))
        label(window, strategy.how, wrap=470).pack(anchor="w", padx=24)
        ctk.CTkButton(window, text="Chiudi", command=window.destroy,
                      font=UI_BOLD, fg_color=FIELD, hover_color=LINE,
                      text_color=INK, height=34).pack(anchor="e", padx=24,
                                                      pady=20)
        window.bind("<Escape>", lambda _e: window.destroy())
        window.after(150, window.lift)

    def _number(self, parent, title: str, var, note: str = "",
                **options) -> NumberField:
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=(10, 0))
        label(row, title, font=UI_BOLD).pack(side="left")
        field = NumberField(row, var, **options)
        field.pack(side="right")
        self.fields.append(field)
        if note:
            label(parent, note, font=UI_SMALL, colour=MUTED, wrap=360).pack(
                anchor="w", pady=(2, 0))
        return field

    def _group(self, parent, title: str) -> None:
        label(parent, title, font=UI_SECTION, colour=GOLD).pack(
            anchor="w", pady=(18, 0))
        ctk.CTkFrame(parent, height=1, fg_color=LINE, corner_radius=0).pack(
            fill="x", pady=(6, 0))

    def _build_settings(self, page) -> None:
        money = dict(step=STEP, low=0, high=20_000_000)
        self._group(page, "Villaggio principale")
        self._number(page, "Oro del nemico, almeno", self.min_gold, **money)
        self._number(page, "Elisir del nemico, almeno", self.min_elixir,
                     "Ne basta uno dei due. Dopo 15 villaggi sotto soglia "
                     "attacca comunque.", **money)
        self._number(page, "Risorse da lasciare in cassa", self.min_storage,
                     "Oro ed elisir che il bot non spende mai nei muri.",
                     **money)
        self._number(page, "Raffica di muri sopra", self.burst_above,
                     "Oltre questa cifra migliora un muro dopo l'altro, "
                     "finché non torna alle risorse da lasciare in cassa.",
                     step=STEP, low=1_000_000, high=20_000_000)

        self._group(page, "Villaggio secondario")
        label(page, "Per ora niente da regolare: attacca il primo avversario "
              "che trova.", font=UI_SMALL, colour=MUTED, wrap=360).pack(
            anchor="w", pady=(8, 0))

        self._group(page, "Generali")
        self._switch(page, "Pause automatiche", self.breaks_on,
                     "Ogni 1-3 ore chiude il gioco per 10-25 minuti.")
        self._switch(page, "Tieni sveglio il PC", self.stay_awake,
                     "Niente sospensione mentre il bot gira: lo schermo "
                     "resta acceso. Chiudere il portatile lo sospende comunque.")
        self._switch(page, "Avvia e riavvia MEmu da solo", self.handle_memu,
                     "Lo accende se è spento e lo riavvia a ogni pausa: dopo "
                     "molte ore MEmu si impianta.")
        self._number(page, "Se entra un altro dispositivo", self.other_device,
                     "Quanto aspetta prima di riprendersi il villaggio, se lo "
                     "apri dal telefono o da un altro PC.",
                     step=1, low=1, high=30, width=40, unit="min")
        self.reset_link = link(page, "Ripristina i valori consigliati",
                               self._reset_settings)
        self.reset_link.pack(anchor="w", pady=(16, 12))
        self.switches.append(self.reset_link)

    def _reset_settings(self) -> None:
        for var, value in ((self.min_gold, ATTACK_DEFAULT),
                           (self.min_elixir, ATTACK_DEFAULT),
                           (self.min_storage, KEEP_DEFAULT),
                           (self.burst_above, BURST_DEFAULT),
                           (self.other_device, OTHER_DEVICE_DEFAULT),
                           (self.breaks_on, True), (self.stay_awake, True),
                           (self.handle_memu, True)):
            var.set(value)

    def _build_controls(self, parent) -> None:
        controls = ctk.CTkFrame(parent, fg_color=PANEL, corner_radius=0)
        controls.pack(side="bottom", fill="x", padx=16, pady=(4, 16))
        ctk.CTkFrame(controls, height=1, fg_color=LINE, corner_radius=0).pack(
            fill="x", pady=(0, 4))

        self._switch(controls, "⏱  Spegnimento automatico", self.timer_on,
                     command=self._show_timer)
        # Only there when the timer is on: it is for the odd occasion.
        self.timer_more = ctk.CTkFrame(controls, fg_color="transparent",
                                       height=1)
        self.timer_more.pack(fill="x")
        self.timer_details = ctk.CTkFrame(self.timer_more,
                                          fg_color="transparent")
        row = ctk.CTkFrame(self.timer_details, fg_color="transparent")
        row.pack(fill="x", padx=(46, 0), pady=(6, 0))
        label(row, "dopo").pack(side="left", padx=(0, 8))
        for var, high, step, unit in ((self.timer_hours, 48, 1, "ore"),
                                      (self.timer_mins, 59, 5, "min")):
            field = NumberField(row, var, step=step, low=0, high=high,
                                width=34, unit=unit)
            field.pack(side="left", padx=(0, 8))
            self.fields.append(field)
        label(self.timer_details, "Allo scadere finisce il giro in corso, poi "
              "si ferma.", font=UI_SMALL, colour=MUTED).pack(
            anchor="w", padx=(46, 0), pady=(4, 0))
        self._switch(self.timer_details, "Chiudi anche MEmu",
                     self.timer_closes)

        buttons = ctk.CTkFrame(controls, fg_color="transparent")
        buttons.pack(fill="x", pady=(14, 0))
        self.start_button = ctk.CTkButton(
            buttons, text="Avvia il bot", command=self.start, height=78,
            font=UI_SECTION, corner_radius=8, fg_color=GOLD,
            hover_color=GOLD_HOVER, text_color=ON_GOLD,
            text_color_disabled="#ffffff")
        self.start_button.pack(side="left", fill="x", expand=True)
        side = ctk.CTkFrame(buttons, fg_color="transparent")
        side.pack(side="left", padx=(10, 0))
        self.pause_button = ctk.CTkButton(
            side, text="Pausa", command=self.toggle_pause, height=36,
            width=110, font=UI_BOLD, corner_radius=8, fg_color=FIELD,
            hover_color=BLUE_DEEP, text_color=INK,
            text_color_disabled="#666c77", state="disabled")
        self.pause_button.pack(pady=(0, 6))
        self.stop_button = ctk.CTkButton(
            side, text="Ferma", command=self.stop, height=36, width=110,
            font=UI_BOLD, corner_radius=8, fg_color=FIELD,
            hover_color=RED, text_color=INK, text_color_disabled="#666c77",
            state="disabled")
        self.stop_button.pack()
        self._show_timer()

    def _show_timer(self) -> None:
        if self.timer_on.get():
            self.timer_details.pack(fill="x")
        else:
            self.timer_details.pack_forget()
            self.timer_more.configure(height=1)
        self._show_countdown()

    def timer_minutes(self) -> int:
        """How long the bot may run, in minutes; 0 with the timer off."""
        if not self.timer_on.get():
            return 0
        return self.timer_hours.get() * 60 + self.timer_mins.get()

    def _show_countdown(self) -> None:
        if self.process is None or self.stop_at is None:
            text = ""
        elif time.time() < self.stop_at:
            text = "⏱  si ferma tra " + elapsed(self.stop_at - time.time())
        else:
            text = "⏱  finisce il giro e si ferma"
        self.countdown.configure(text=text)

    def _build_tally(self, parent) -> None:
        self.tally = tally = ctk.CTkFrame(parent, fg_color=PANEL,
                                          corner_radius=12)
        top = ctk.CTkFrame(tally, fg_color="transparent")
        top.pack(fill="x", padx=18, pady=(12, 0))
        label(top, "Oggi", font=UI_SECTION).pack(side="left")
        self.playtime = label(top, font=UI_SMALL, colour=MUTED)
        self.playtime.pack(side="right")

        numbers = ctk.CTkFrame(tally, fg_color="transparent")
        numbers.pack(fill="x", padx=18, pady=(6, 0))
        # Walls per hour of play since Avvia: what the bot gets through now,
        # with this army and these thresholds. Kept as running sums, so
        # midnight (when today's tally starts again from 0) does not break it.
        main = ctk.CTkFrame(numbers, fg_color="transparent")
        main.grid(row=0, column=0, rowspan=2, sticky="nw", padx=(0, 24))
        self.rate = label(main, "—", font=UI_HERO, colour=GOLD, height=44)
        self.rate.pack(anchor="w")
        label(main, "muri all'ora", font=UI_BOLD).pack(anchor="w")
        self.rate_note = label(main, font=UI_SMALL, colour=MUTED, wrap=150)
        self.rate_note.pack(anchor="w")
        self.session_walls = 0
        self.session_seconds = 0.0
        self.last_seen: tuple[int, float] | None = None

        self.tiles: dict[str, ctk.CTkLabel] = {}
        for index, (key, title) in enumerate(TILES):
            tile = ctk.CTkFrame(numbers, fg_color="transparent")
            tile.grid(row=index // 3, column=1 + index % 3, sticky="nw",
                      pady=(0, 8))
            number = label(tile, "0", font=UI_NUMBER, height=28)
            number.pack(anchor="w")
            label(tile, title, font=UI_SMALL, colour=MUTED).pack(anchor="w")
            self.tiles[key] = number
        for column in (1, 2, 3):
            numbers.grid_columnconfigure(column, weight=1, uniform="tile")

        ctk.CTkFrame(numbers, height=1, fg_color=LINE, corner_radius=0).grid(
            row=2, column=0, columnspan=4, sticky="ew", pady=(2, 8))
        title = ctk.CTkFrame(numbers, fg_color="transparent")
        title.grid(row=3, column=0, sticky="nw", padx=(0, 24))
        label(title, "Risorse medie\nd'attacco", font=UI_BOLD,
              height=36).pack(anchor="w")
        self.chart_mark = label(title, "Grafico ▸", font=UI_SMALL,
                                colour=GOLD, cursor="hand2")
        self.chart_mark.pack(anchor="w")
        self.chart = HourPopup(self.chart_mark)
        self.averages: dict[str, ctk.CTkLabel] = {}
        for column, (key, text) in enumerate(AVERAGES, start=1):
            tile = ctk.CTkFrame(numbers, fg_color="transparent")
            tile.grid(row=3, column=column, sticky="nw")
            number = label(tile, "—", font=UI_NUMBER, height=28)
            number.pack(anchor="w")
            label(tile, text, font=UI_SMALL, colour=MUTED).pack(anchor="w")
            self.averages[key] = number
        tile = ctk.CTkFrame(numbers, fg_color="transparent")
        tile.grid(row=3, column=3, sticky="nw")
        label(tile, "Coming soon", font=UI_BOLD, colour=GOLD,
              height=28).pack(anchor="w")
        label(tile, "Miglioramenti famigli / pozioni\ncon elisir nero",
              font=UI_SMALL, colour=MUTED).pack(anchor="w")

        foot = ctk.CTkFrame(tally, fg_color="transparent")
        foot.pack(fill="x", padx=(18, 12), pady=(2, 8))
        self.footnote = label(foot, font=UI_SMALL, colour=MUTED)
        self.footnote.pack(side="left")
        self.history_link = link(foot, "", self._toggle_history)
        self.history_link.pack(side="right")
        self.history = HistoryTable(tally)
        self.history_open = False

    def _build_log(self, parent) -> None:
        self.log_top = top = ctk.CTkFrame(parent, fg_color="transparent")
        self.log_open = True
        self.log_arrow = ctk.CTkButton(
            top, text="", command=self._toggle_log, font=UI_SECTION,
            fg_color="transparent", hover_color=FIELD, text_color=INK,
            height=28, width=20, corner_radius=6)
        self.log_arrow.pack(side="left")
        link(top, "Apri il log di oggi", self._open_log).pack(side="right")
        link(top, "Pulisci", self._clear_log).pack(side="right", padx=4)
        self.log = ctk.CTkTextbox(
            parent, font=MONO, fg_color=LOG_BG, text_color=INK, wrap="word",
            corner_radius=12, scrollbar_button_color=LINE,
            scrollbar_button_hover_color=MUTED, state="disabled")
        for tag, colour in (("time", "#646973"), ("ok", GREEN), ("bad", RED),
                            ("warn", GOLD), ("head", BLUE)):
            self.log.tag_config(tag, foreground=colour)
        self._write("Pronto. Scegli dove attaccare e premi Avvia il bot.\n")
        self._write("Prima di partire il bot riapre il gioco e fa i "
                    "controlli. Per cambiare qualcosa: Ferma, cambia, "
                    "riavvia.\n")

    # -- what the right-hand side shows -----------------------------------

    def _arrange(self) -> None:
        """The history takes the log's place; the log can also just fold."""
        for part in (self.tally, self.history, self.log_top, self.log):
            part.pack_forget()
        self.history_link.configure(
            text="Nascondi lo storico  ▲" if self.history_open
            else "Vedi lo storico  ▼")
        self.log_arrow.configure(
            text=("▼" if self.log_open else "▶") + "  Cosa sta facendo")
        if self.history_open:
            self.tally.pack(fill="both", expand=True)
            self.history.pack(fill="both", expand=True, padx=12, pady=(0, 12))
            return
        self.tally.pack(fill="x", pady=(0, 14))
        self.log_top.pack(fill="x", pady=(0, 6))
        if self.log_open:
            self.log.pack(fill="both", expand=True)
            self.log.see("end")

    def _toggle_history(self) -> None:
        self.history_open = not self.history_open
        if self.history_open:
            self.history.refresh()
        self._arrange()

    def _toggle_log(self) -> None:
        self.log_open = not self.log_open
        self._arrange()

    # -- state ------------------------------------------------------------

    def _show_state(self, state: str) -> None:
        """The big button: "Avvia il bot", or a green sign that it runs."""
        self.state = state
        if self.started_at is None or state == "fermo":
            self.start_button.configure(
                text="Avvia il bot", state="normal", fg_color=GOLD)
            self.stop_button.configure(state="disabled", fg_color=FIELD)
            self.pause_button.configure(text="Pausa", state="disabled",
                                        fg_color=FIELD)
            return
        text, colour = {
            "pausa": ("PAUSA AUTOMATICA", BLUE_DEEP),
            "in arrivo": ("FINISCE E VA IN PAUSA", GOLD_DEEP),
            "sospeso": ("IN PAUSA", BLUE_DEEP),
        }.get(state, ("BOT IN CORSO" if SPEND_FOR_REAL
                      else "PROVA A VUOTO", GREEN_DEEP))
        # The dot blinks once a second: it shows the window is alive too.
        passed = time.time() - self.started_at
        dot = "●" if int(passed) % 2 == 0 else "○"
        self.start_button.configure(
            text=f"{dot}  {text}\nda {elapsed(passed)}", state="disabled",
            fg_color=colour)
        self.stop_button.configure(state="normal", fg_color=RED_DEEP)
        asked = state in ("in arrivo", "sospeso")
        self.pause_button.configure(
            text="Riprendi" if asked else "Pausa",
            state="disabled" if state == "pausa" else "normal",
            fg_color=GREEN_DEEP if asked else FIELD)

    def _tick(self) -> None:
        """Once a second: the running time and what is left on the timer."""
        if self.process is not None:
            self._show_state(self.state)
            self._show_countdown()
        self.root.after(1000, self._tick)

    def _settings_enabled(self, on: bool) -> None:
        for widget in self.switches:
            widget.configure(state="normal" if on else "disabled")
        for field in self.fields:
            field.set_enabled(on)

    # -- remembered between sessions -------------------------------------

    def _remembered(self) -> dict:
        return {"villaggio": self.village,
                "attacca": self.attack_on, "muri": self.walls_on,
                "strategia": self.strategy,
                "strategia_secondario": self.builder_strategy,
                "giri_elisir": self.farm_rounds,
                "pause": self.breaks_on,
                "oro": self.min_gold, "elisir": self.min_elixir,
                "minimo": self.min_storage, "raffica": self.burst_above,
                "attesa_dispositivo": self.other_device,
                "tieni_sveglio": self.stay_awake,
                "gestisci_memu": self.handle_memu,
                "timer_ore": self.timer_hours,
                "timer_minuti": self.timer_mins,
                "timer_chiude_memu": self.timer_closes}

    def _load(self) -> None:
        try:
            saved = json.loads(SAVED.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if saved.get("costruttore") and "villaggio" not in saved:
            # From the window before this one, where picking the second
            # village cleared the two boxes of the first.
            saved.update(villaggio=BUILDER, attacca=True, muri=True)
        for key, allowed in (
                ("villaggio", (HOME, BUILDER)),
                ("strategia", [s.key for s in HOME_STRATEGIES if s.ready]),
                ("strategia_secondario",
                 [s.key for s in BUILDER_STRATEGIES if s.ready])):
            if saved.get(key) not in allowed:
                saved.pop(key, None)
        for key, var in self._remembered().items():
            if key in saved:
                try:
                    var.set(saved[key])
                    var.get()
                except (tk.TclError, ValueError, TypeError):
                    pass

    def _save(self) -> None:
        try:
            SAVED.parent.mkdir(parents=True, exist_ok=True)
            SAVED.write_text(json.dumps(
                {key: var.get() for key, var in self._remembered().items()},
                indent=1), encoding="utf-8")
        except OSError:
            pass

    # -- running ----------------------------------------------------------

    def command(self) -> list[str]:
        """The runner and its arguments, from what the window shows."""
        command = [console_python(), "-u", str(RUNNER)]
        if self.village.get() == BUILDER:
            command += ["--attacca-costruttore", "--strategia-costruttore",
                        self.builder_strategy.get()]
            if self.farming():
                command += ["--giri", str(self.farm_rounds.get())]
        else:
            if self.attack_on.get():
                command += ["--attacca", "--strategia", self.strategy.get()]
            if self.walls_on.get():
                command.append("--muri")
        if self.breaks_on.get():
            command.append("--pause-auto")
        if self.stay_awake.get():
            command.append("--tieni-sveglio")
        if not self.handle_memu.get():
            command.append("--niente-memu")
        if SPEND_FOR_REAL:
            command.append("--yes")
        if self.timer_minutes():
            command += ["--ferma-dopo", str(self.timer_minutes())]
            if self.timer_closes.get():
                command.append("--chiudi-memu")
        return command + [
            "--min-gold", str(self.min_gold.get()),
            "--min-elixir", str(self.min_elixir.get()),
            "--min-storage", str(self.min_storage.get()),
            "--raffica-sopra", str(self.burst_above.get()),
            "--attesa-dispositivo", str(self.other_device.get())]

    def start(self) -> None:
        if self.process is not None:
            return
        at_home = self.village.get() == HOME
        if at_home and not (self.attack_on.get() or self.walls_on.get()):
            self._write("Accendi almeno uno fra Attacca e Migliora i muri.\n")
            self._show_page("Attacco")
            return
        if any(field.commit() is None for field in self.fields):
            self._write("Un numero è vuoto: scrivilo e riprova.\n")
            return
        if self.timer_on.get() and not self.timer_minutes():
            self._write("Lo spegnimento automatico è acceso ma segna zero: "
                        "scrivi ore o minuti, oppure spegnilo.\n")
            return
        if at_home and self.burst_above.get() <= self.min_storage.get():
            self._write("La raffica di muri deve partire sopra le risorse da "
                        "lasciare in cassa: alza \"Raffica di muri sopra\".\n")
            self._show_page("Impostazioni")
            return
        self._save()
        PAUSE_FILE.unlink(missing_ok=True)

        command = self.command()
        self._write("\n$ runner " + " ".join(command[3:]) + "\n")
        try:
            self.process = subprocess.Popen(
                command, cwd=str(HERE), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, bufsize=1,
                encoding="utf-8", errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            self._write(f"non riesco ad avviare il runner: {exc}\n")
            return
        threading.Thread(target=self._pump, daemon=True).start()
        self._settings_enabled(False)
        self.started_at = time.time()
        minutes = self.timer_minutes()
        self.stop_at = self.started_at + minutes * 60 if minutes else None
        self.session_walls, self.session_seconds = 0, 0.0
        today = diario.today()
        self.last_seen = (int(today.get(diario.MURI, 0)),
                          float(today.get(diario.TEMPO) or 0))
        self._show_state("running")
        self._show_countdown()

    def _pump(self) -> None:
        assert self.process and self.process.stdout
        for line in self.process.stdout:
            self.lines.put(line)
        code = self.process.wait()
        self.lines.put(f"\n[il runner e' uscito con codice {code}]\n")
        self.lines.put("\x00fine")

    def toggle_pause(self) -> None:
        """Ask the bot to pause, or let it go on.

        It stops where stopping does no harm, so an attack under way is
        played to the end first; the button says so meanwhile.
        """
        if self.process is None:
            return
        if PAUSE_FILE.exists():
            PAUSE_FILE.unlink(missing_ok=True)
            self._show_state("running")
            return
        PAUSE_FILE.parent.mkdir(parents=True, exist_ok=True)
        PAUSE_FILE.touch()
        self._write("[pausa chiesta: finisco quello che sto facendo]\n")
        self._show_state("in arrivo")

    def stop(self) -> None:
        if self.process is None:
            return
        self._write("\n[fermo il runner]\n")
        # Kill the tree: the runner spawns adb, and a stray adb that holds
        # the recording pipe open would keep the next run waiting.
        subprocess.run(["taskkill", "/T", "/F", "/PID",
                        str(self.process.pid)],
                       capture_output=True, check=False,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW",
                                             0))

    def _finished(self) -> None:
        if self.started_at is not None:
            self._write(f"[il bot e' rimasto avviato per "
                        f"{elapsed(time.time() - self.started_at)}]\n")
        PAUSE_FILE.unlink(missing_ok=True)
        self.process = None
        self.started_at = self.stop_at = None
        self._settings_enabled(True)
        self._show_state("fermo")
        self._show_countdown()

    # -- the window's own heartbeat ---------------------------------------

    def _drain(self) -> None:
        while True:
            try:
                line = self.lines.get_nowait()
            except queue.Empty:
                break
            if line == "\x00fine":
                self._finished()
                continue
            if "pausa automatica: chiudo" in line:
                self._show_state("pausa")
            elif "fine della pausa automatica" in line:
                self._show_state("in arrivo" if PAUSE_FILE.exists()
                                 else "running")
            elif "in pausa: premi Riprendi" in line and PAUSE_FILE.exists():
                self._show_state("sospeso")
            self._write(line)
        self.root.after(150, self._drain)

    def _write(self, text: str) -> None:
        at_bottom = self.log.yview()[1] > 0.995
        self.log.configure(state="normal")
        for piece in text.splitlines(keepends=True):
            if piece.strip():
                self.log.insert("end", time.strftime("%H:%M:%S  "), "time")
            tag = line_tag(piece.strip())
            self.log.insert("end", piece, (tag,) if tag else ())
        extra = int(self.log.index("end-1c").split(".")[0]) - LOG_LINES
        if extra > 0:
            self.log.delete("1.0", f"{extra}.0")
        if at_bottom:
            self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _open_log(self) -> None:
        path = HERE / "stato" / f"log-{time.strftime('%Y-%m-%d')}.txt"
        if not path.exists():
            self._write("Il log di oggi non c'è ancora: si crea al primo "
                        "avvio.\n")
            return
        os.startfile(str(path))          # noqa: S606 -- local file, our own

    def _refresh_tally(self) -> None:
        today = diario.today()
        for key, number in self.tiles.items():
            number.configure(text=spaced(counted(today, key)))
        for key, number in self.averages.items():
            number.configure(text=per_attack(today, key))
        self.footnote.configure(text="   ·   ".join(
            f"{spaced(int(today.get(key, 0)))} {title}"
            for key, title in FOOTNOTE))
        if self.history_open:
            self.history.refresh()
        played = today.get(diario.TEMPO)
        self.playtime.configure(
            text=f"tempo di gioco {diario.duration(played)}")
        self._count_session(int(today.get(diario.MURI, 0)), float(played or 0))
        self.root.after(3000, self._refresh_tally)

    def _count_session(self, walls: int, seconds: float) -> None:
        """Add what changed since the last look to the session's sums.

        The big number is this session's rate; before there is enough of it,
        today's as a whole.
        """
        if self.last_seen is not None and self.process is not None:
            old_walls, old_seconds = self.last_seen
            # A smaller number means a new day: it counts from 0 again.
            self.session_walls += walls - (old_walls if walls >= old_walls else 0)
            self.session_seconds += seconds - (old_seconds if seconds >= old_seconds else 0)
        self.last_seen = (walls, seconds)
        session = diario.per_hour(self.session_walls, self.session_seconds)
        rate = session or diario.per_hour(walls, seconds)
        self.rate.configure(text=rate or "—")
        self.rate_note.configure(
            text="da quando l'hai avviato" if session else
            "media di oggi" if rate else "stima dopo 20 min di gioco")

    def _on_close(self) -> None:
        if self.process is not None:
            self.stop()
        PAUSE_FILE.unlink(missing_ok=True)
        self.root.after(300, self.root.destroy)


HISTORY_COLUMNS = (
    ("giorno", "Giorno", 108, "w"),
    (ATTACCHI_CASA, "Att. princ.", 68, "e"),
    (diario.ATTACCHI_COSTRUTTORE, "Att. second.", 78, "e"),
    (diario.MURI, "Muri", 48, "e"),
    (diario.ORO, "Oro", 88, "e"),
    (diario.ELISIR, "Elisir", 88, "e"),
    (diario.SPESO, "Speso in muri", 98, "e"),
    (diario.TEMPO, "Tempo", 64, "e"),
    ("muri_ora", "Muri/ora", 64, "e"),
)
WEEKDAYS = ("lun", "mar", "mer", "gio", "ven", "sab", "dom")


def day_label(iso: str) -> str:
    """2026-12-17 -> gio 17/12/2026, today and yesterday by name."""
    from datetime import date, timedelta
    try:
        day = date.fromisoformat(iso)
    except ValueError:
        return iso
    today = date.today()
    if day == today:
        return "oggi"
    if day == today - timedelta(days=1):
        return "ieri"
    return f"{WEEKDAYS[day.weekday()]} {day:%d/%m/%Y}"


def history_rows(days: list[tuple[str, dict]]) -> list[tuple[str, list[str]]]:
    """Table rows: the totals first, then one per day, newest first."""
    from datetime import date, timedelta

    def cells(counts: dict) -> list[str]:
        out = []
        for key, _title, _w, _a in HISTORY_COLUMNS[1:]:
            if key == "muri_ora":
                out.append(diario.per_hour(counts.get(
                    "_muri_a_tempo", counts.get(diario.MURI, 0)),
                                           counts.get(diario.TEMPO))
                           or "\u2014")
                continue
            value = counted(counts, key)
            out.append(diario.duration(value) if key == diario.TEMPO
                       else spaced(value))
        return out

    def total(selected) -> dict:
        summed: dict = {}
        for _day, counts in selected:
            for key, value in counts.items():
                summed[key] = summed.get(key, 0) + int(value)
            # Walls per hour only over days whose play time was counted
            # (before 17/12 evening it was not).
            if counts.get(diario.TEMPO):
                summed["_muri_a_tempo"] = (summed.get("_muri_a_tempo", 0)
                                           + int(counts.get(diario.MURI, 0)))
        return summed

    week_start = (date.today() - timedelta(days=6)).isoformat()
    week = [(d, c) for d, c in days if d >= week_start]
    rows = [("Ultimi 7 giorni", cells(total(week))),
            ("Da sempre", cells(total(days)))]
    rows += [(day_label(d), cells(c)) for d, c in days]
    return rows


GOLD_SERIES, ELIXIR_SERIES = "#c98500", "#c264d6"   # told apart by the colour-blind
FEW_ATTACKS = 10                 # under this an hour's average is mostly luck


def axis_steps(low: float, high: float) -> list[int]:
    """Three to six round numbers that hold everything between the two."""
    span = max(high - low, 1)
    step = next(s for s in (50_000, 100_000, 200_000, 250_000, 500_000,
                            1_000_000, 2_000_000, 5_000_000, 10**9)
                if span / s <= 4)
    first = int(low // step) * step
    last = int(-(-high // step)) * step
    return list(range(first, max(last, first + step) + 1, step))


def short(value: int) -> str:
    """750 000 -> "750k", 1 200 000 -> "1,2M": the axis only."""
    if value >= 1_000_000:
        return f"{value / 1_000_000:g}M".replace(".", ",")
    return f"{value // 1000}k" if value else "0"


class HourChart(tk.Canvas):
    """Gold and elixir an attack brings in, one point for each hour."""

    WIDTH, HEIGHT = 540, 178
    LEFT, RIGHT, TOP, BOTTOM = 48, 58, 12, 40

    def __init__(self, parent, scale: float, on_hour) -> None:
        self.k, self.on_hour = scale, on_hour
        super().__init__(parent, width=self.WIDTH * scale,
                         height=self.HEIGHT * scale, bg=PANEL,
                         highlightthickness=0)
        self.columns: list[tuple[float, object]] = []
        self.bind("<Motion>", self._point)
        self.bind("<Leave>", lambda _e: self._point(None))

    def _text(self, x, y, text, colour=MUTED, anchor="center") -> None:
        self.create_text(x * self.k, y * self.k, text=text, fill=colour,
                         anchor=anchor, font=(FACE, -round(11 * self.k)))

    def _line(self, *points, **options) -> None:
        self.create_line(*(p * self.k for p in points), **options)

    def draw(self, hours: list) -> None:
        self.delete("all")
        self.columns = []
        values = [v for h in hours for v in (h.gold, h.elixir) if v is not None]
        if not values:
            self._text(self.WIDTH / 2, self.HEIGHT / 2,
                       "Ancora nessun attacco finito.")
            return
        steps = axis_steps(min(values), max(values))
        left, right = self.LEFT, self.WIDTH - self.RIGHT
        top, bottom = self.TOP, self.HEIGHT - self.BOTTOM

        def height(value):
            share = (value - steps[0]) / (steps[-1] - steps[0])
            return bottom - share * (bottom - top)

        for step in steps:
            self._line(left, height(step), right, height(step), fill=LINE)
            self._text(left - 8, height(step), short(step), anchor="e")
        first, last = hours[0].hour, hours[-1].hour
        gap = (right - left - 24) / max(1, last - first)

        def across(hour):
            return (left + 12 + (hour - first) * gap if last > first
                    else (left + right) / 2)

        for hour in hours:
            x = across(hour.hour)
            self.columns.append((x * self.k, hour))
            self._text(x, bottom + 12, f"{hour.hour % 24}", INK)
            self._text(x, bottom + 26, f"{hour.attacks}")
        self._text(left - 8, bottom + 12, "ora", anchor="e")
        self._text(left - 8, bottom + 26, "attacchi", anchor="e")

        ends = {}
        for name, colour in (("gold", GOLD_SERIES), ("elixir", ELIXIR_SERIES)):
            seen = [(h, across(h.hour), height(getattr(h, name)))
                    for h in hours if getattr(h, name) is not None]
            for (a, ax, ay), (b, bx, by) in zip(seen, seen[1:]):
                if b.hour - a.hour == 1:       # no line over hours not played
                    self._line(ax, ay, bx, by, fill=colour,
                               width=max(2, round(2 * self.k)))
            shape = self.create_oval if name == "gold" else self.create_rectangle
            for h, x, y in seen:
                few = h.attacks < FEW_ATTACKS
                shape(*(v * self.k for v in (x - 4, y - 4, x + 4, y + 4)),
                      fill=PANEL if few else colour,
                      outline=colour if few else PANEL,
                      width=max(2, round(1.5 * self.k)))
            if seen:
                ends[name] = seen[-1][1:]
        # The names at the end of the lines, pushed apart if they touch.
        if len(ends) == 2 and abs(ends["gold"][1] - ends["elixir"][1]) < 14:
            middle = (ends["gold"][1] + ends["elixir"][1]) / 2
            up = 1 if ends["gold"][1] <= ends["elixir"][1] else -1
            ends = {"gold": (ends["gold"][0], middle - 7 * up),
                    "elixir": (ends["elixir"][0], middle + 7 * up)}
        for name, (x, y) in ends.items():
            self._text(x + 10, y, {"gold": "Oro", "elixir": "Elisir"}[name],
                       INK, anchor="w")

    def _point(self, event) -> None:
        """The hour nearest the mouse: a line on it, its numbers above."""
        self.delete("mira")
        if event is None or not self.columns:
            self.on_hour(None)
            return
        x, hour = min(self.columns, key=lambda c: abs(c[0] - event.x))
        self.create_line(x, self.TOP * self.k, x,
                         (self.HEIGHT - self.BOTTOM) * self.k,
                         fill=MUTED, tags="mira")
        self.tag_lower("mira")
        self.on_hour(hour)


def hour_words(hour) -> str:
    def money(value):
        return "?" if value is None else spaced(value)
    at = hour.hour % 24
    return (f"Dalle {at} alle {(at + 1) % 24}:  oro {money(hour.gold)}  ·  "
            f"elisir {money(hour.elixir)}  ·  {hour.attacks} "
            + ("attacco" if hour.attacks == 1 else "attacchi"))


class HourPopup:
    """The two charts, up while the mouse is on the word or on them."""

    HINT = "Passa sul grafico per leggere i valori di un'ora."

    def __init__(self, mark) -> None:
        self.mark, self.window, self.waiting = mark, None, None
        mark.bind("<Enter>", self._enter)
        mark.bind("<Leave>", self._leave)

    def _enter(self, _event=None) -> None:
        if self.waiting is not None:
            self.mark.after_cancel(self.waiting)
            self.waiting = None
        if self.window is None:
            self.show()

    def _leave(self, _event=None) -> None:
        # A moment to cross from the word to the charts.
        if self.waiting is None:
            self.waiting = self.mark.after(250, self._close_if_away)

    def _close_if_away(self) -> None:
        self.waiting = None
        if self.window is None:
            return
        x, y = self.mark.winfo_pointerxy()
        for part in (self.window, self.mark):
            left, top = part.winfo_rootx(), part.winfo_rooty()
            if (left <= x < left + part.winfo_width()
                    and top <= y < top + part.winfo_height()):
                self.waiting = self.mark.after(250, self._close_if_away)
                return
        self.hide()

    def show(self) -> None:
        scale = ctk.ScalingTracker.get_window_scaling(
            self.mark.winfo_toplevel())
        self.window = window = tk.Toplevel(self.mark, bg=LINE)
        window.withdraw()
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        box = ctk.CTkFrame(window, fg_color=PANEL, corner_radius=0)
        box.pack(padx=1, pady=1)
        top = ctk.CTkFrame(box, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(12, 0))
        label(top, "Risorse medie d'attacco, ora per ora",
              font=UI_SECTION).pack(side="left")
        for mark, name, colour in (("■", "Elisir", ELIXIR_SERIES),
                                   ("●", "Oro", GOLD_SERIES)):
            label(top, name, font=UI_SMALL).pack(side="right", padx=(4, 0))
            label(top, mark, font=UI_SMALL, colour=colour).pack(
                side="right", padx=(14, 0))
        words = label(box, self.HINT, font=UI_SMALL, colour=MUTED)
        words.pack(anchor="w", padx=16, pady=(2, 0))

        def say(hour):
            words.configure(text=hour_words(hour) if hour else self.HINT,
                            text_color=INK if hour else MUTED)

        self.charts = []
        for title, hours in (("Dall'ultimo avvio", medie.last_run()),
                             ("Tutti i giorni insieme", medie.every_day())):
            label(box, title, font=UI_BOLD).pack(anchor="w", padx=16,
                                                 pady=(10, 0))
            chart = HourChart(box, scale, say)
            chart.pack(padx=8)
            chart.draw(hours)
            self.charts.append(chart)
        label(box, f"Punto vuoto: meno di {FEW_ATTACKS} attacchi in "
              "quell'ora, media poco affidabile.", font=UI_SMALL,
              colour=MUTED).pack(anchor="w", padx=16, pady=(0, 12))
        window.update_idletasks()
        # Under the word, or as far up as the screen asks for.
        width, height = window.winfo_reqwidth(), window.winfo_reqheight()
        x = self.mark.winfo_rootx()
        y = self.mark.winfo_rooty() + self.mark.winfo_height() + 4
        if y + height > window.winfo_screenheight() - 50:
            # Beside it, so the popup never covers the word it hangs from.
            x += self.mark.winfo_width() + 8
            y = max(0, window.winfo_screenheight() - 50 - height)
        x = min(x, window.winfo_screenwidth() - width - 8)
        window.geometry(f"+{max(0, x)}+{y}")
        window.deiconify()
        self._leave()                   # from here on it watches the mouse

    def hide(self) -> None:
        if self.window is not None:
            self.window.destroy()
            self.window = None


class HistoryTable(ctk.CTkFrame):
    """The tally of every day so far, with two totals on top."""

    def __init__(self, parent) -> None:
        super().__init__(parent, fg_color="transparent")
        self.shown: list | None = None
        # Plain ttk: customtkinter has no table. It does not know about the
        # window's scaling, so sizes are worked out here.
        scale = ctk.ScalingTracker.get_window_scaling(self)
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("History.Treeview", rowheight=int(30 * scale),
                        font=(FACE, 10), background=PANEL, foreground=INK,
                        fieldbackground=PANEL, borderwidth=0,
                        bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL)
        style.configure("History.Treeview.Heading", font=(FACE, 9),
                        background=PANEL, foreground=MUTED, relief="flat",
                        borderwidth=0, padding=(4, 6))
        style.map("History.Treeview.Heading", background=[("active", PANEL)])
        style.map("History.Treeview", background=[("selected", LINE)],
                  foreground=[("selected", INK)])
        self.table = ttk.Treeview(
            self, style="History.Treeview", show="headings", height=4,
            columns=[key for key, *_ in HISTORY_COLUMNS])
        for key, title, width, anchor in HISTORY_COLUMNS:
            self.table.heading(key, text=title, anchor=anchor)
            self.table.column(key, width=int(width * scale), minwidth=30,
                              anchor=anchor, stretch=True)
        bar = ctk.CTkScrollbar(self, command=self.table.yview, width=12,
                               button_color=LINE, button_hover_color=MUTED)
        self.table.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.table.pack(side="left", fill="both", expand=True)
        self.table.tag_configure("total", font=(FACE, 10, "bold"),
                                 foreground=GOLD)
        self.table.tag_configure("odd", background="#23262c")

    def refresh(self) -> None:
        rows = history_rows(diario.days())
        if rows == self.shown:           # keeps the scroll where it is
            return
        top = self.table.yview()[0]
        self.table.delete(*self.table.get_children())
        for index, (day, cells) in enumerate(rows):
            tag = "total" if index < 2 else "odd" if index % 2 == 0 else ""
            self.table.insert("", "end", values=[day, *cells],
                              tags=(tag,) if tag else ())
        self.table.yview_moveto(top)
        self.shown = rows


def main() -> int:
    diario.recover_builder_attacks()
    ctk.set_appearance_mode("dark")
    root = ctk.CTk()
    app = Launcher(root)
    if "--avvia" in sys.argv[1:]:
        # Start straight away with the saved settings: used to restart the
        # bot without a click.
        root.after(500, app.start)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
