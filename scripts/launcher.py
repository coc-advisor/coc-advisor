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

import ctypes
import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from datetime import date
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
LOG_LINES = 1500
FARM_ROUNDS_DEFAULT = 10
PAUSE_FILE = HERE / "stato" / "pausa"      # see pause_point in runner.py

# There used to be a "Spendi davvero" box. A bot like this is meant to
# spend, so it left the window (the user's call, 20/12) and pressing Avvia is
# the go-ahead. Set this to False to have it stop before every paying click.
SPEND_FOR_REAL = True

HOME, BUILDER = "Villaggio principale", "Villaggio secondario"
VILLAGE_SHORT = {HOME: "Principale", BUILDER: "Secondario"}
DASHBOARD, SETTINGS = "Dashboard", "Impostazioni"
PAGES = ((DASHBOARD, "\uf246"), (HOME, "\ue80f"), (BUILDER, "\ue90f"),
         (SETTINGS, "\ue713"))             # name and icon, top to bottom
STRATEGY_TITLE = "Strategia di attacco"
START, PAUSE, STOP = "▶  Avvia il bot", "❙❙  Pausa", "■  Ferma"
RESUME = "▶  Riprendi"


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

# Dark grey and gold, the user's favourite; the layout is newer (23/12).
BG = "#131519"
SIDE = "#1a1d22"
PANEL = "#1e2126"
FIELD = "#292d34"
LINE = "#3a404a"
INK = "#eceae4"
MUTED = "#a2a6ae"
DIM = "#6b717c"
GOLD = "#e3b04b"
GOLD_HOVER = "#f0c264"
ON_GOLD = "#201a0c"             # what is written on gold
GOLD_DEEP = "#7a5c1c"            # these four go behind light text
GREEN_DEEP = "#1f8a4c"
BLUE_DEEP = "#2f5f9e"
RED_DEEP = "#a83a34"
GREEN = "#5fc489"
RED = "#e5736b"
BLUE = "#84aee6"
ELIXIR = "#c264d6"
LOG_BG = "#101215"

FACE = "Segoe UI"
UI = (FACE, 13)
UI_SMALL = (FACE, 12)
UI_BOLD = (FACE, 13, "bold")
UI_SECTION = (FACE, 14, "bold")
UI_TITLE = (FACE, 20, "bold")
UI_NUMBER = (FACE, 21, "bold")
UI_BIG = (FACE, 26, "bold")
UI_HERO = (FACE, 36, "bold")
UI_TILE = (FACE, 11)
UI_TINY = (FACE, 11)
UI_BRAND = ("Segoe UI Black", 23, "italic")
UI_PAGE = ("Segoe UI Black", 27, "italic")
# Windows' own icon font: on every Windows 10 and 11.
ICONS = ("Segoe MDL2 Assets", 16)
ICONS_SMALL = ("Segoe MDL2 Assets", 14)
MONO = ("Consolas", 12)

ATTACCHI_CASA = "attacchi_casa"      # worked out, not on file: see counted()

RATE = "muri_ora"                    # a tile that is not a plain count
DASHBOARD_TILES = (
    (RATE, "Muri all'ora", "\ue823", GREEN),
    (diario.MURI, "Muri", "\ue80a", GREEN, "migliorati oggi"),
    (ATTACCHI_CASA, "Attacchi", "\ue80f", GOLD, "villaggio principale"),
    (diario.ATTACCHI_COSTRUTTORE, "Attacchi", "\ue90f", BLUE,
     "villaggio secondario"),
    (diario.TEMPO, "Tempo di gioco", "\ue916", GOLD),
)
# Worth having at hand when something looks off, not worth a tile.
FOOTNOTE = (
    (diario.RIAVVII, "riavvii del gioco"),
    (diario.RECUPERI, "recuperi"),
)
HOME_TILES = (
    (RATE, "Muri all'ora", "\ue823", GREEN),
    (diario.MURI, "Muri migliorati", "\ue80a", GREEN),
    (diario.SPESO, "Speso nei muri", "\ue80a", GOLD),
    (ATTACCHI_CASA, "Attacchi", "\ue7c1", RED),
    (diario.SCARTATI, "Villaggi scartati", "\ue893", MUTED),
    (diario.NERO_SPESO, "Elisir nero speso", "\ueb42", MUTED,
     "famigli, truppe e pozioni"),
    (diario.ORO, "Oro guadagnato", "\uea3b", GOLD),
    (diario.ELISIR, "Elisir guadagnato", "\ueb42", ELIXIR),
    (diario.NERO, "Elisir nero guadagnato", "\ueb42", MUTED),
)
# What an attack brings in on average (user, 23/12).
AVERAGES = (
    (diario.ORO, "Oro ad attacco", GOLD),
    (diario.ELISIR, "Elisir ad attacco", ELIXIR),
    (diario.NERO, "Elisir nero ad attacco", MUTED),
)
TODAY, EVER = "Oggi", "Da sempre"
CHART_HINT = "Passa sul grafico per leggere i valori di un'ora."


def counted(counts: dict, key: str) -> int:
    """One number of a day's tally, the main village's attacks included."""
    if key == ATTACCHI_CASA:
        return diario.home_attacks(counts)
    return int(counts.get(key, 0))


def shown(counts: dict, key: str) -> str:
    """The same number, as the window writes it."""
    if key == diario.TEMPO:
        return diario.duration(counts.get(key))
    return spaced(counted(counts, key))


def ever() -> dict:
    """Every day on file added up."""
    total: dict = {}
    for _day, counts in diario.days():
        for key, value in counts.items():
            total[key] = total.get(key, 0) + value
    return total


def per_attack(counts: dict, key: str) -> str:
    """Gold or elixir over the attacks that brought it, or a dash without any.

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


class Words(ctk.CTkLabel):
    """A label without the canvas customtkinter draws behind it.

    That canvas is for a rounded, coloured background, which no text here
    has, and Windows repainted all hundred and thirty of them on every
    scroll and every page: a few frames a second on a slow PC (24/12).
    """

    def _create_grid(self) -> None:
        super()._create_grid()
        self._canvas.grid_forget()
        # The canvas also held the height.
        self.grid_rowconfigure(
            0, minsize=self._apply_widget_scaling(self._desired_height))

    def _set_scaling(self, *args, **kwargs) -> None:
        super()._set_scaling(*args, **kwargs)
        self._create_grid()         # another monitor, another height


class Box(ctk.CTkFrame):
    """A see-through frame, only there to hold others: no canvas either."""

    def __init__(self, parent, **options) -> None:
        super().__init__(parent, fg_color="transparent", **options)
        self._canvas.place_forget()


class Curtain:
    """Shows only finished pictures of the window while it is being redrawn.

    Every label and button is a window of its own to Windows, painted one
    after the other. On a big screen that is seen: in a friend's video
    (24/12) a new page came up in pieces over the old one for 130 ms, and
    scrolling left the old words on top of the new. So a second window, that
    lets clicks through, lies over the first with the last whole picture on
    it; underneath the widgets repaint in peace, and then the result is
    copied up in one go. WS_EX_COMPOSITED would be the usual way, but Tk
    never stops repainting with it.

    Where any of it is not possible, nothing covers anything.
    """

    STYLE = 0x80000 | 0x20 | 0x80 | 0x8000000   # layered, click-through,
    POPUP = 0x80000000                          # no taskbar, no focus

    def __init__(self, root) -> None:
        self.root, self.window, self.up = root, None, False
        self.busy, self.shown = False, 0.0
        if sys.platform != "win32":
            return
        self.user = ctypes.WinDLL("user32")
        self.gdi = ctypes.WinDLL("gdi32")
        handle, number = ctypes.c_void_p, ctypes.c_int
        for call, result, takes in (
                (self.user.GetAncestor, handle, (handle, number)),
                (self.user.GetDC, handle, (handle,)),
                (self.user.ReleaseDC, number, (handle, handle)),
                (self.user.ShowWindow, number, (handle, number)),
                (self.user.CreateWindowExW, handle, (
                    ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_wchar_p,
                    ctypes.c_uint32, number, number, number, number,
                    handle, handle, handle, handle)),
                (self.user.UpdateLayeredWindow, number, (
                    handle, handle, handle, handle, handle, handle,
                    ctypes.c_uint32, handle, ctypes.c_uint32)),
                (self.gdi.CreateCompatibleDC, handle, (handle,)),
                (self.gdi.CreateCompatibleBitmap, handle,
                 (handle, number, number)),
                (self.gdi.SelectObject, handle, (handle, handle)),
                (self.gdi.DeleteObject, number, (handle,)),
                (self.gdi.DeleteDC, number, (handle,)),
                (self.gdi.BitBlt, number, (
                    handle, number, number, number, number, handle, number,
                    number, ctypes.c_uint32))):
            call.restype, call.argtypes = result, takes

    def _copy(self) -> bool:
        """Put the window, as it is now, on the curtain."""
        self.shown = time.time()
        wide, high = self.root.winfo_width(), self.root.winfo_height()
        inner = self.root.winfo_id()
        if self.window is None:
            self.window = self.user.CreateWindowExW(
                self.STYLE, "Static", None, self.POPUP, 0, 0, 1, 1,
                self.user.GetAncestor(inner, 2), None, None, None)
            if not self.window:
                return False
        source = self.user.GetDC(inner)
        memory = self.gdi.CreateCompatibleDC(source)
        picture = self.gdi.CreateCompatibleBitmap(source, wide, high)
        before = self.gdi.SelectObject(memory, picture)
        pair = ctypes.c_long * 2
        done = self.gdi.BitBlt(memory, 0, 0, wide, high, source, 0, 0,
                               0x00CC0020)
        done = done and self.user.UpdateLayeredWindow(
            self.window, None,
            pair(self.root.winfo_rootx(), self.root.winfo_rooty()),
            pair(wide, high), memory, pair(0, 0), 0, None, 4)
        self.gdi.SelectObject(memory, before)
        self.gdi.DeleteObject(picture)
        self.gdi.DeleteDC(memory)
        self.user.ReleaseDC(inner, source)
        return bool(done)

    def close(self) -> None:
        """Cover the window with what it shows now."""
        if self.up or sys.platform != "win32" \
                or not self.root.winfo_viewable() \
                or self.root.state() == "iconic":
            return
        if self._copy():
            self.user.ShowWindow(self.window, 8)        # without focus
            self.up = True

    def _settle(self) -> None:
        """Let everything underneath repaint."""
        self.busy = True
        try:
            self.root.update()
        finally:
            self.busy = False

    def show(self) -> None:
        """A step is ready underneath: copy it up, whole."""
        if self.up and not self.busy:
            self._settle()
            if self.up:
                self._copy()

    def open(self) -> None:
        """All done: uncover the window, already repainted."""
        if not self.up:
            return
        if not self.busy:
            self._settle()
        if self.up:
            self.user.ShowWindow(self.window, 0)
            self.up = False

    def check(self) -> None:
        """Once a second: never leave an old picture over a live window."""
        if self.up and not self.busy and time.time() - self.shown > 1:
            self.open()


class Scroller(ctk.CTkScrollableFrame):
    """The wheel glides instead of jumping.

    customtkinter moves 20 pixels in one go at every notch, which looks like
    a few frames a second whatever the PC. Here a notch sets where to arrive
    and the page gets there over a moment. It goes by the clock, not by
    steps: a slow PC draws fewer of them and arrives at the same time.
    """

    NOTCH, GLIDE = 90, 0.06      # pixels; seconds to cover two thirds of it

    def __init__(self, parent, curtain: Curtain, **options) -> None:
        super().__init__(parent, **options)
        self.curtain = curtain
        self._resting = None
        self._scrollbar.configure(command=self._dragged)
        self._goal, self._moving, self._last = 0.0, None, 0.0

    def _dragged(self, *where) -> None:
        """The bar on the right, pulled: whole pictures here too."""
        self.curtain.close()
        self._parent_canvas.yview(*where)
        self.curtain.show()
        if self._resting is not None:
            self.after_cancel(self._resting)
        self._resting = self.after(150, self._rested)

    def _rested(self) -> None:
        self._resting = None
        if self._moving is None:
            self.curtain.open()

    def _height(self) -> float:
        box = self._parent_canvas.bbox("all")
        return float(box[3] - box[1]) if box else 1.0

    def _mouse_wheel_all(self, event) -> None:
        if not self._check_if_valid_scroll(event.widget):
            return
        top, bottom = self._parent_canvas.yview()
        if (top, bottom) == (0.0, 1.0):
            return
        tall = self._height()
        here = top * tall
        if self._moving is None:
            self._goal, self._last = here, time.perf_counter()
        step = event.delta / 120 * self.NOTCH * self._get_widget_scaling()
        self._goal = min(max(0.0, self._goal - step),
                         (1.0 - bottom + top) * tall)
        if self._moving is None:
            self.curtain.close()
            self._glide()

    def _glide(self) -> None:
        now = time.perf_counter()
        share = 1 - math.exp(-max(0.012, now - self._last) / self.GLIDE)
        self._last = now
        tall = self._height()
        here = self._parent_canvas.yview()[0] * tall
        left = self._goal - here
        if abs(left) < 2:
            self._parent_canvas.yview_moveto(self._goal / tall)
            self._moving = None
            self.curtain.open()
            return
        move = left * share
        if abs(move) < 1:
            move = math.copysign(1, left)
        self._parent_canvas.yview_moveto((here + move) / tall)
        self._moving = "now"        # a notch arriving meanwhile only adds up
        self.curtain.show()
        self._moving = self.after(4, self._glide)


def write(widget, **options) -> None:
    """`configure`, but only for what is different: the rest is a repaint."""
    new = {k: v for k, v in options.items() if widget.cget(k) != v}
    if new:
        widget.configure(**new)


def label(parent, text: str = "", *, font=UI, colour=INK, wrap: int = 0,
          **kw) -> ctk.CTkLabel:
    return Words(parent, text=text, font=font, text_color=colour,
                 fg_color="transparent", justify="left", anchor="w",
                 wraplength=wrap, height=kw.pop("height", 20), **kw)


def link(parent, text: str, command) -> ctk.CTkButton:
    return ctk.CTkButton(parent, text=text, command=command, font=UI_SMALL,
                         fg_color="transparent", hover_color=FIELD,
                         text_color=GOLD, height=26, width=20,
                         corner_radius=6)


class Choice(ctk.CTkFrame):
    """One of a few, side by side: the one picked is full gold.

    customtkinter's own has a single text colour for all its buttons, and
    light text does not read on gold.
    """

    def __init__(self, parent, values, command) -> None:
        super().__init__(parent, fg_color=FIELD, corner_radius=8)
        self.command, self.value = command, ""
        self.buttons = {}
        for column, value in enumerate(values):
            button = ctk.CTkButton(
                self, text=value, height=30, width=20, corner_radius=6,
                font=UI_BOLD, command=lambda v=value: self.pick(v))
            button.grid(row=0, column=column, sticky="ew", padx=3, pady=3)
            self.grid_columnconfigure(column, weight=1, uniform="choice")
            self.buttons[value] = button

    def pick(self, value: str) -> None:
        self.set(value)
        self.command(value)

    def get(self) -> str:
        return self.value

    def set(self, value: str) -> None:
        self.value = value
        for name, button in self.buttons.items():
            on = name == value
            button.configure(
                fg_color=GOLD if on else FIELD,
                hover_color=GOLD if on else LINE,
                text_color=ON_GOLD if on else INK,
                text_color_disabled=ON_GOLD if on else DIM)

    def configure(self, **options) -> None:
        state = options.pop("state", None)
        if state:
            for button in self.buttons.values():
                button.configure(state=state)
        if options:
            super().configure(**options)


class NavItem(ctk.CTkFrame):
    """One line of the menu: icon, name, a red edge on the page on show."""

    def __init__(self, parent, icon: str, text: str, command) -> None:
        super().__init__(parent, fg_color="transparent", corner_radius=8,
                         height=44)
        self.pack_propagate(False)
        self.chosen = False
        self.edge = ctk.CTkFrame(self, width=4, height=24, corner_radius=2,
                                 fg_color="transparent")
        self.edge.pack(side="left", padx=(4, 8))
        self.icon = label(self, icon, font=ICONS, colour=MUTED)
        self.icon.pack(side="left", padx=(0, 12))
        self.text = label(self, text, font=UI_SECTION, colour=MUTED)
        self.text.pack(side="left")
        for part in (self, self.edge, self.icon, self.text):
            part.bind("<Button-1>", lambda _e: command())
            part.bind("<Enter>", lambda _e: self._paint(True))
            part.bind("<Leave>", lambda _e: self._paint(False))
            part.configure(cursor="hand2")

    def choose(self, on: bool) -> None:
        self.chosen = on
        self._paint(False)

    def _paint(self, under_mouse: bool) -> None:
        lit = self.chosen or under_mouse
        self.configure(fg_color=FIELD if lit else "transparent")
        self.edge.configure(fg_color=GOLD if self.chosen else
                            FIELD if lit else "transparent")
        for part in (self.icon, self.text):
            part.configure(text_color=INK if lit else MUTED)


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
        # Set by `between`: limits that follow another number, and what to
        # say, in red in place of the note, when one of them stops a value.
        self.bounds = None
        self.note, self.note_text = None, ""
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

    def between(self, bounds) -> None:
        """`bounds()` gives (low, high, why), read afresh at every change."""
        self.bounds = bounds

    def _fit(self, value: int) -> int:
        """Keep it within range, and say so when another number is why."""
        fitted = max(self.low, min(self.high, value))
        why = ""
        if self.bounds is not None:
            low, high, words = self.bounds()
            allowed = max(low, min(high, fitted))
            why = words if allowed != fitted else ""
            fitted = allowed
        # Leaving the field reads it again: that must not wipe the warning.
        if self.note is not None and (why or fitted != self.var.get()):
            self.note.configure(text=why or self.note_text,
                                text_color=RED if why else MUTED)
        return fitted

    def commit(self) -> int | None:
        """Read what is typed, keep it within range; None if it is empty."""
        value = self._read()
        if value is None:
            return None
        value = self._fit(value)
        self.var.set(value)
        self._show()
        return value

    def bump(self, sign: int) -> str:
        if not self.enabled:
            return "break"
        value = self._read()
        if value is None:
            value = self.var.get()
        value = self._fit(value + sign * self.step)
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
        self.curtain = Curtain(root)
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
        self.tiles: list[tuple[str, ctk.CTkLabel]] = []
        self.rates: list[tuple[ctk.CTkLabel, ctk.CTkLabel]] = []
        # Walls per hour of play since Avvia. Kept as running sums, so
        # midnight (when today's tally starts again from 0) does not break it.
        self.session_walls = 0
        self.session_seconds = 0.0
        self.last_seen: tuple[int, float] | None = None

        self.village = tk.StringVar(value=HOME)
        self.attack_on = tk.BooleanVar(value=True)
        self.builder_attack_on = tk.BooleanVar(value=True)
        self.walls_on = tk.BooleanVar(value=True)
        self.pets_on = tk.BooleanVar(value=False)
        self.lab_on = tk.BooleanVar(value=False)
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
        side = ctk.CTkFrame(self.root, fg_color=SIDE, corner_radius=0,
                            width=272)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        ctk.CTkFrame(self.root, fg_color=LINE, corner_radius=0,
                     width=1).pack(side="left", fill="y")
        self.main = ctk.CTkFrame(self.root, fg_color=BG, corner_radius=0)
        self.main.pack(side="left", fill="both", expand=True,
                       padx=(28, 16), pady=(20, 16))

        brand = Box(side)
        brand.pack(anchor="w", padx=18, pady=(20, 18))
        for text, colour in (("COC", INK), (" ADVISOR", GOLD)):
            label(brand, text, font=UI_BRAND, colour=colour,
                  height=34).pack(side="left")
        self.nav = {}
        for name, icon in PAGES:
            item = NavItem(side, icon, name,
                           lambda n=name: self._show_page(n))
            item.pack(fill="x", padx=12, pady=2)
            self.nav[name] = item
        self._build_controls(side)

        self.pages, self.subtitles = {}, {}
        for name, build in ((DASHBOARD, self._build_dashboard),
                            (HOME, self._build_home),
                            (BUILDER, self._build_builder),
                            (SETTINGS, self._build_settings)):
            page = ctk.CTkFrame(self.main, fg_color=BG, corner_radius=0)
            self.pages[name] = page
            # All of them stay in place, one on top of the other: showing a
            # page is only raising it. Taking one away and putting the next
            # in had every widget laid out again, 125 ms against 50.
            page.place(relx=0, rely=0, relwidth=1, relheight=1)
            build(page)
        self._show_page(DASHBOARD)

    def _show_page(self, name: str) -> None:
        self.page = name
        self.curtain.close()
        try:
            self._raise_page(name)
        finally:
            self.curtain.open()

    def _raise_page(self, name: str) -> None:
        self.pages[name].lift()
        self.root.focus_set()        # not on a field that is now covered
        for other, item in self.nav.items():
            item.choose(other == name)
        if name == HOME:
            self._refresh_charts()

    def _heading(self, page, name: str, subtitle: str = ""):
        """The big title of a page; what comes back has room on its right."""
        top = Box(page)
        top.pack(fill="x", padx=(0, 12), pady=(0, 14))
        words = Box(top)
        words.pack(side="left")
        label(words, name.upper(), font=UI_PAGE, height=38).pack(anchor="w")
        self.subtitles[name] = label(words, subtitle, colour=MUTED)
        self.subtitles[name].pack(anchor="w")
        return top

    def _scrolling(self, page):
        body = Scroller(
            page, self.curtain, fg_color=BG, corner_radius=0, scrollbar_button_color=LINE,
            scrollbar_button_hover_color=MUTED)
        body.pack(fill="both", expand=True)
        return body

    def _card(self, parent, title: str = "", note: str = ""):
        """A framed box; what goes inside it goes in what comes back."""
        card = ctk.CTkFrame(parent, fg_color=PANEL, corner_radius=12,
                            border_width=1, border_color=LINE)
        card.pack(fill="x", padx=(0, 8), pady=(0, 14))
        inside = Box(card)
        inside.pack(fill="both", expand=True, padx=20, pady=16)
        if title:
            label(inside, title, font=UI_SECTION).pack(anchor="w")
        if note:
            label(inside, note, font=UI_SMALL, colour=MUTED,
                  wrap=760).pack(anchor="w", pady=(2, 0))
        return inside

    def _tiles(self, parent, tiles, columns: int) -> None:
        """A grid of numbers. `self.tiles` keeps their labels, by key."""
        grid = Box(parent)
        grid.pack(fill="x", padx=(0, 8), pady=(0, 14))
        for column in range(columns):
            grid.grid_columnconfigure(column, weight=1, uniform="tile")
        for index, tile in enumerate(tiles):
            row, column = divmod(index, columns)
            self._tile(grid, *tile).grid(
                row=row, column=column, sticky="nsew",
                padx=(0 if column == 0 else 5,
                      0 if column == columns - 1 else 5),
                pady=(0 if row == 0 else 10, 0))

    def _top_row(self, parent) -> None:
        """The dashboard's numbers: one row, the play time larger."""
        grid = Box(parent)
        grid.pack(fill="x", padx=(0, 8))
        last = len(DASHBOARD_TILES) - 1
        for column, tile in enumerate(DASHBOARD_TILES):
            grid.grid_columnconfigure(column, uniform="tile",
                                      weight=5 if column < last else 6)
            self._tile(grid, *tile, number=UI_BIG if column < last
                       else UI_HERO, title=UI_SMALL, pad=14).grid(
                row=0, column=column, sticky="nsew",
                padx=(0 if column == 0 else 5, 0 if column == last else 5))
        self.footnote = label(parent, font=UI_SMALL, colour=DIM)
        self.footnote.pack(anchor="w", padx=4, pady=(6, 10))

    def _tile(self, grid, key: str, text: str, icon: str, colour: str,
              under: str = "", *, number=UI_NUMBER, title=UI_TILE, pad: int = 12):
        tile = ctk.CTkFrame(grid, fg_color=FIELD, corner_radius=12,
                            border_width=1, border_color=LINE)
        top = Box(tile)
        top.pack(anchor="w", padx=pad + 2, pady=(pad, 0))
        label(top, icon, font=ICONS_SMALL, colour=colour).pack(
            side="left", padx=(0, 7))
        label(top, text.upper(), font=title, colour=MUTED).pack(side="left")
        value = label(tile, "—", font=number, height=number[1] + 11)
        value.pack(anchor="w", padx=pad + 2, pady=(2, 0))
        note = label(tile, under, font=UI_TINY, colour=MUTED, height=16)
        note.pack(anchor="w", padx=pad + 2, pady=(0, pad - 4))
        if key == RATE:
            self.rates.append((value, note))
        else:
            self.tiles.append((key, value))
        return tile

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
            label(parent, note, font=UI_SMALL, colour=MUTED, wrap=720).pack(
                anchor="w", padx=(46, 0))
        return switch

    # -- the four pages ---------------------------------------------------

    def _build_dashboard(self, page) -> None:
        top = self._heading(page, DASHBOARD)
        self.history_link = link(top, "", self._toggle_history)
        self.history_link.pack(side="right", anchor="s")
        self._top_row(page)
        self.history = HistoryTable(page)
        self.history_open = False
        self._build_log(page)
        self._arrange()

    def _build_home(self, page) -> None:
        self._heading(page, HOME)
        body = self._scrolling(page)
        label(body, "Oggi", font=UI_SECTION).pack(anchor="w", pady=(0, 8))
        self._tiles(body, HOME_TILES, 3)
        self._build_averages(body)

        attack = self._card(body, STRATEGY_TITLE)
        self._switch(attack, "Attacca", self.attack_on)
        self._strategies(attack, HOME_STRATEGIES, self.strategy)
        upgrades = self._card(body, "Miglioramenti")
        self._switch(upgrades, "Migliora i muri", self.walls_on,
                     "Un muro a giro, con la risorsa più abbondante.")
        self._switch(upgrades, "Migliora i famigli (elisir nero)", self.pets_on,
                     "Il primo della lista, quando c'è un posto libero e "
                     "l'elisir nero basta. Controlla a ogni riavvio del gioco.")
        self._switch(upgrades, "Migliora truppe e incantesimi (elisir nero)",
                     self.lab_on,
                     "La truppa / incantesimo disponibile che costa di più, "
                     "quando il laboratorio è libero. Controlla a ogni riavvio "
                     "del gioco.")
        self._build_charts(body)            # last: looked at now and then

    def _build_averages(self, parent) -> None:
        card = self._card(parent, "Risorse medie d'attacco")
        table = Box(card)
        table.pack(fill="x", pady=(8, 0))
        heads = [text for _key, text, _colour in AVERAGES] + ["Attacchi"]
        for column, text in enumerate(heads, start=1):
            label(table, text, font=UI_SMALL, colour=MUTED).grid(
                row=0, column=column, sticky="w")
        for column in range(len(heads) + 1):
            table.grid_columnconfigure(column, weight=1, uniform="average")
        self.averages: dict[tuple[str, str], ctk.CTkLabel] = {}
        for row, when in enumerate((TODAY, EVER), start=1):
            label(table, when, font=UI_BOLD).grid(row=row, column=0,
                                                  sticky="w", pady=4)
            keys = [key for key, *_ in AVERAGES] + [ATTACCHI_CASA]
            for column, key in enumerate(keys, start=1):
                number = label(table, "—", font=UI_NUMBER, height=30)
                number.grid(row=row, column=column, sticky="w", pady=4)
                self.averages[when, key] = number

    def _build_charts(self, parent) -> None:
        card = self._card(parent)
        top = Box(card)
        top.pack(fill="x")
        label(top, "Risorse medie d'attacco, ora per ora", font=UI_SECTION).pack(side="left")
        for mark, name, colour in (("◆", "Elisir nero", DARK_SERIES),
                                   ("■", "Elisir", ELIXIR_SERIES),
                                   ("●", "Oro", GOLD_SERIES)):
            label(top, name, font=UI_SMALL).pack(side="right", padx=(4, 0))
            label(top, mark, font=UI_SMALL, colour=colour).pack(
                side="right", padx=(14, 0))
        self.chart_words = label(card, CHART_HINT, font=UI_SMALL,
                                 colour=MUTED)
        self.chart_words.pack(anchor="w", pady=(2, 0))
        scale = ctk.ScalingTracker.get_window_scaling(self.root)
        self.charts = []
        for title, hours in (("Dall'ultimo avvio", medie.last_run),
                             ("Tutti i giorni insieme", medie.every_day)):
            label(card, title, font=UI_BOLD).pack(anchor="w", pady=(10, 0))
            chart = HourChart(card, scale, self._say_hour)
            chart.pack(fill="x")
            self.charts.append((chart, hours))
        label(card, f"Punto vuoto: meno di {FEW_ATTACKS} attacchi in "
              "quell'ora, media poco affidabile.", font=UI_SMALL,
              colour=MUTED).pack(anchor="w")

    def _say_hour(self, hour) -> None:
        self.chart_words.configure(
            text=hour_words(hour) if hour else CHART_HINT,
            text_color=INK if hour else MUTED)

    def _refresh_charts(self) -> None:
        for chart, hours in self.charts:
            chart.show(hours())

    def _build_builder(self, page) -> None:
        self._heading(page, BUILDER)
        builder = self._card(
            self._scrolling(page), STRATEGY_TITLE,
            "Qui il bot attacca soltanto: i muri li migliora nel villaggio "
            "principale.")
        self._switch(builder, "Attacca", self.builder_attack_on)
        self._strategies(builder, BUILDER_STRATEGIES, self.builder_strategy)
        self.farm_box = Box(builder)
        self._number(self.farm_box, "Quanti giri fare",
                             self.farm_rounds, step=1, low=1, high=100,
                             width=44, unit="giri")
        label(self.farm_box, "Più giri fai, più trofei perdi. Finiti i giri "
              "il bot si ferma.", font=UI_SMALL, colour=GOLD,
              wrap=720).pack(anchor="w", pady=(4, 0))
        self.builder_strategy.trace_add("write",
                                        lambda *_: self._show_farming())
        self._show_farming()

    def farming(self) -> bool:
        return (self.village.get() == BUILDER
                and self.builder_strategy.get() == "elisir")

    def _show_farming(self) -> None:
        """How many rounds to do: asked only for the surrender strategy."""
        if self.builder_strategy.get() == "elisir":
            self.farm_box.pack(fill="x", pady=(6, 0))
        else:
            self.farm_box.pack_forget()

    def _strategies(self, parent, strategies, var) -> None:
        for strategy in strategies:
            row = ctk.CTkFrame(parent, fg_color=FIELD, corner_radius=8)
            row.pack(fill="x", pady=(10, 0))
            words = Box(row)
            words.pack(side="left", padx=14, pady=10)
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
                  wrap=600).pack(anchor="w", padx=(26, 0))
            if strategy.ready:
                ctk.CTkButton(
                    row, text="?", width=30, height=30, corner_radius=15,
                    font=UI_SECTION, fg_color=LINE, hover_color=GOLD,
                    text_color=INK,
                    command=lambda s=strategy: self._explain(s)).pack(
                    side="right", padx=14)

    def _show_village(self) -> None:
        """Each village's page says whether the bot is going to work there."""
        chosen = self.village.get()
        for name in (HOME, BUILDER):
            self.subtitles[name].configure(
                text="Il bot attacca qui." if name == chosen else
                "Il bot adesso attacca nell'altro villaggio: lo cambi in "
                "basso a sinistra.",
                text_color=MUTED if name == chosen else GOLD)
        self.subtitles[DASHBOARD].configure(
            text=f"I numeri di oggi. Attacca nel {chosen.lower()}.")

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
        row = Box(parent)
        row.pack(fill="x", pady=(12, 0))
        field = NumberField(row, var, **options)
        field.pack(side="right", padx=(16, 0))
        self.fields.append(field)
        words = Box(row)
        words.pack(side="left")
        label(words, title, font=UI_BOLD).pack(anchor="w")
        if note:
            field.note = label(words, note, font=UI_SMALL, colour=MUTED,
                               wrap=520)
            field.note.pack(anchor="w")
            field.note_text = note
        return field

    def _build_settings(self, page) -> None:
        self._heading(page, SETTINGS, "Si cambiano a bot fermo e valgono dal "
                      "prossimo avvio.")
        body = self._scrolling(page)
        money = dict(step=STEP, low=0, high=20_000_000)
        home = self._card(body, HOME)
        self._number(home, "Oro del nemico, almeno", self.min_gold, **money)
        self._number(home, "Elisir del nemico, almeno", self.min_elixir,
                     "Ne basta uno dei due. Dopo 15 villaggi sotto soglia "
                     "attacca comunque.", **money)
        self.keep_field = self._number(
            home, "Risorse da lasciare in cassa", self.min_storage,
            "Oro ed elisir che il bot non spende mai nei muri.", **money)
        self.burst_field = self._number(
            home, "Raffica di muri sopra", self.burst_above,
            "Oltre questa cifra migliora un muro dopo l'altro, "
            "finché non torna alle risorse da lasciare in cassa.",
            step=STEP, low=1_000_000, high=20_000_000)
        # The floor stays at least one step under the burst, from either side.
        self.keep_field.between(lambda: (
            0, self.burst_above.get() - STEP,
            f"Al massimo {spaced(self.burst_above.get() - STEP)}: deve "
            f"restare sotto la raffica di muri."))
        self.burst_field.between(lambda: (
            self.min_storage.get() + STEP, 20_000_000,
            f"Almeno {spaced(self.min_storage.get() + STEP)}: deve restare "
            f"sopra le risorse da lasciare in cassa."))

        self._card(body, BUILDER, "Per ora niente da regolare: attacca il "
                   "primo avversario che trova.")

        general = self._card(body, "Generali")
        self._switch(general, "Pause automatiche", self.breaks_on,
                     "Ogni 1-3 ore chiude il gioco per 10-25 minuti.")
        self._switch(general, "Tieni sveglio il PC", self.stay_awake,
                     "Niente sospensione mentre il bot gira: lo schermo "
                     "resta acceso. Chiudere il portatile lo sospende comunque.")
        self._switch(general, "Avvia e riavvia MEmu da solo",
                     self.handle_memu,
                     "Lo accende se è spento e lo riavvia a ogni pausa: dopo "
                     "molte ore MEmu si impianta.")
        self._number(general, "Se entra un altro dispositivo",
                     self.other_device,
                     "Quanto aspetta prima di riprendersi il villaggio, se lo "
                     "apri dal telefono o da un altro PC.",
                     step=1, low=1, high=30, width=40, unit="min")
        self.reset_link = link(body, "Ripristina i valori consigliati",
                               self._reset_settings)
        self.reset_link.pack(anchor="w", pady=(0, 12))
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
        for field in (self.keep_field, self.burst_field):
            field.note.configure(text=field.note_text, text_color=MUTED)

    # -- bottom left: in reach from every page ----------------------------

    def _build_controls(self, parent) -> None:
        controls = Box(parent)
        controls.pack(side="bottom", fill="x", padx=16, pady=(4, 16))

        label(controls, "Dove attacca", font=UI_SMALL, colour=MUTED).pack(
            anchor="w", pady=(0, 4))
        self.village_menu = Choice(
            controls, VILLAGE_SHORT.values(),
            lambda short: self.village.set(
                next(v for v, s in VILLAGE_SHORT.items() if s == short)))
        self.village_menu.pack(fill="x")
        self.switches.append(self.village_menu)

        def follow(*_):
            self.village_menu.set(VILLAGE_SHORT[self.village.get()])
            self._show_village()
        self.village.trace_add("write", follow)
        self.village_menu.set(VILLAGE_SHORT[self.village.get()])

        self._switch(controls, "Spegnimento automatico", self.timer_on,
                     command=self._show_timer)
        # Only there when the timer is on: it is for the odd occasion.
        self.timer_more = Box(controls, height=1)
        self.timer_more.pack(fill="x")
        self.timer_details = Box(self.timer_more)
        row = Box(self.timer_details)
        row.pack(fill="x", pady=(6, 0))
        for var, high, step, unit in ((self.timer_hours, 48, 1, "ore"),
                                      (self.timer_mins, 59, 5, "min")):
            field = NumberField(row, var, step=step, low=0, high=high,
                                width=30, unit=unit)
            field.pack(side="left", padx=(0, 6))
            self.fields.append(field)
        label(self.timer_details, "Allo scadere finisce il giro in corso, "
              "poi si ferma.", font=UI_SMALL, colour=MUTED, wrap=236).pack(
            anchor="w", pady=(4, 0))
        self._switch(self.timer_details, "Chiudi anche MEmu",
                     self.timer_closes)

        # Why Avvia did nothing: the log may be on a page not on show.
        self.notice = label(controls, font=UI_SMALL, colour=GOLD, wrap=236)
        self.start_button = ctk.CTkButton(
            controls, text=START, command=self.start, height=52,
            font=UI_SECTION, corner_radius=10, fg_color=GOLD,
            hover_color=GOLD_HOVER, text_color=ON_GOLD,
            text_color_disabled="#ffffff")
        self.start_button.pack(fill="x", pady=(14, 0))
        buttons = Box(controls)
        buttons.pack(fill="x", pady=(8, 0))
        look = dict(height=38, width=100, font=UI_BOLD, corner_radius=10,
                    fg_color=SIDE, border_width=1, border_color=LINE,
                    text_color=INK, text_color_disabled=DIM,
                    state="disabled")
        self.pause_button = ctk.CTkButton(
            buttons, text=PAUSE, command=self.toggle_pause,
            hover_color=BLUE_DEEP, **look)
        self.pause_button.pack(side="left", fill="x", expand=True,
                               padx=(0, 8))
        self.stop_button = ctk.CTkButton(
            buttons, text=STOP, command=self.stop, hover_color=RED_DEEP,
            **look)
        self.stop_button.pack(side="left", fill="x", expand=True)
        self.countdown = label(controls, font=UI_SMALL, colour=GOLD)
        self._show_timer()

    def _notify(self, text: str) -> None:
        """Say it above the button, and in the log; empty takes it away."""
        self.notice.configure(text=text)
        if text:
            self._write(text + "\n")
            self.notice.pack(anchor="w", pady=(12, 0),
                             before=self.start_button)
        else:
            self.notice.pack_forget()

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
            self.countdown.pack_forget()
            return
        left = self.stop_at - time.time()
        self.countdown.configure(
            text=f"Si ferma tra {elapsed(left)}" if left > 0
            else "Finisce il giro e si ferma")
        self.countdown.pack(anchor="w", pady=(8, 0))

    def _build_log(self, parent) -> None:
        self.log_top = top = Box(parent)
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
            corner_radius=12, border_width=1, border_color=LINE,
            scrollbar_button_color=LINE,
            scrollbar_button_hover_color=MUTED, state="disabled")
        for tag, colour in (("time", DIM), ("ok", GREEN), ("bad", RED),
                            ("warn", GOLD), ("head", BLUE)):
            self.log.tag_config(tag, foreground=colour)
        self._write("Pronto. Scegli dove attaccare e premi Avvia il bot.\n")
        self._write("Prima di partire il bot riapre il gioco e fa i "
                    "controlli. Per cambiare qualcosa: Ferma, cambia, "
                    "riavvia.\n")

    def _arrange(self) -> None:
        """The history takes the log's place; the log can also just fold."""
        for part in (self.history, self.log_top, self.log):
            part.pack_forget()
        self.history_link.configure(
            text="Torna al log" if self.history_open
            else "Storico dei giorni")
        self.log_arrow.configure(
            text=("▼" if self.log_open else "▶") + "  Cosa sta facendo")
        if self.history_open:
            self.history.pack(fill="both", expand=True, padx=(0, 8))
            return
        self.log_top.pack(fill="x", padx=(0, 8), pady=(0, 6))
        if self.log_open:
            self.log.pack(fill="both", expand=True, padx=(0, 8))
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
                text=START, state="normal", fg_color=GOLD)
            self.stop_button.configure(state="disabled", fg_color=SIDE,
                                       border_color=LINE)
            self.pause_button.configure(text=PAUSE, state="disabled",
                                        fg_color=SIDE)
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
        self.stop_button.configure(state="normal", fg_color=SIDE,
                                   border_color=RED)
        asked = state in ("in arrivo", "sospeso")
        self.pause_button.configure(
            text=RESUME if asked else PAUSE,
            state="disabled" if state == "pausa" else "normal",
            fg_color=GREEN_DEEP if asked else SIDE)

    def _tick(self) -> None:
        """Once a second: the running time and what is left on the timer."""
        self.curtain.check()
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
                "famigli": self.pets_on,
                "laboratorio": self.lab_on,
                "strategia": self.strategy,
                "attacca_secondario": self.builder_attack_on,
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
        # Saved before the two were tied together: move the burst, never
        # the floor, so that nothing more gets spent than was asked for.
        self.min_storage.set(min(self.min_storage.get(), 20_000_000 - STEP))
        if self.burst_above.get() < self.min_storage.get() + STEP:
            self.burst_above.set(self.min_storage.get() + STEP)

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
            if self.pets_on.get():
                command.append("--famigli")
            if self.lab_on.get():
                command.append("--laboratorio")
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
            self._notify("Accendi almeno uno fra Attacca e Migliora i muri.")
            self._show_page(HOME)
            return
        if not at_home and not self.builder_attack_on.get():
            # Attacking is all it can do there: with that off, nothing is left.
            self._notify("Nel villaggio secondario Attacca è spento: "
                         "accendilo, oppure scegli il principale.")
            self._show_page(BUILDER)
            return
        # Before the numbers are read for good: reading them would quietly
        # lower the floor, and the bot would spend more than was typed.
        keep, burst = self.keep_field._read(), self.burst_field._read()
        if None not in (keep, burst) and burst < keep + STEP:
            self._notify("Le risorse da lasciare in cassa devono restare "
                         "sotto la raffica di muri: abbassale, oppure alza "
                         "la raffica.")
            self._show_page(SETTINGS)
            return
        if any(field.commit() is None for field in self.fields):
            self._notify("Un numero è vuoto: scrivilo e riprova.")
            return
        if self.timer_on.get() and not self.timer_minutes():
            self._notify("Lo spegnimento automatico è acceso ma segna zero: "
                         "scrivi ore o minuti, oppure spegnilo.")
            return
        self._notify("")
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
            self._notify(f"non riesco ad avviare il runner: {exc}")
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
        for key, number in self.tiles:
            write(number, text=shown(today, key))
        write(self.footnote, text="   ·   ".join(
            f"{shown(today, key)} {text}" for key, text in FOOTNOTE))
        for when, counts in ((TODAY, today), (EVER, ever())):
            for key, *_ in AVERAGES:
                if key == diario.NERO:
                    dark = medie.dark_average(
                        date.today() if when == TODAY else None)
                    text = "—" if dark is None else spaced(dark)
                else:
                    text = per_attack(counts, key)
                write(self.averages[when, key], text=text)
            write(self.averages[when, ATTACCHI_CASA],
                  text=shown(counts, ATTACCHI_CASA))
        if self.history_open:
            self.history.refresh()
        if self.page == HOME:
            self._refresh_charts()
        played = today.get(diario.TEMPO)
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
        for number, note in self.rates:
            write(number, text=rate or "—")
            write(
                note, text="dall'ultimo avvio" if session else
                "media di oggi" if rate else "dopo 20 min di gioco")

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


DARK_SERIES = MUTED                     # the same grey as its drop
GOLD_SERIES, ELIXIR_SERIES = "#c98500", "#c264d6"   # told apart by the colour-blind
FEW_ATTACKS = 10                 # under this an hour's average is mostly luck


def axis_steps(low: float, high: float, least: int = 50_000) -> list[int]:
    """Three to six round numbers that hold everything between the two."""
    span = max(high - low, 1)
    step = next(s for s in (1_000, 2_000, 5_000, 10_000, 20_000, 50_000, 100_000, 200_000, 250_000, 500_000,
                            1_000_000, 2_000_000, 5_000_000, 10**9)
                if s >= least and span / s <= 4)
    first = int(low // step) * step
    last = int(-(-high // step)) * step
    return list(range(first, max(last, first + step) + 1, step))


def short(value: int) -> str:
    """750 000 -> "750k", 1 200 000 -> "1,2M": the axis only."""
    if value >= 1_000_000:
        return f"{value / 1_000_000:g}M".replace(".", ",")
    return f"{value // 1000}k" if value else "0"


class HourChart(tk.Canvas):
    """What an attack brings in, one point for each hour.

    Dark elixir comes by the thousand and the others by the hundred
    thousand: on their scale it would be a flat line on the floor. So it has
    a strip of its own underneath, with its own scale and the same hours.
    """

    WIDTH, HEIGHT = 540, 190                # the width follows the window
    GAP, STRIP = 24, 54                     # what the dark elixir adds
    LEFT, RIGHT, TOP, BOTTOM = 48, 58, 12, 40

    def __init__(self, parent, scale: float, on_hour) -> None:
        self.k, self.on_hour = scale, on_hour
        self.wide, self.hours = self.WIDTH, []
        super().__init__(parent, width=self.WIDTH * scale,
                         height=self.HEIGHT * scale, bg=PANEL,
                         highlightthickness=0)
        self.high = self.HEIGHT
        self.columns: list[tuple[float, object]] = []
        self.bind("<Configure>", self._resized)
        self.bind("<Motion>", self._point)
        self.bind("<Leave>", lambda _e: self._point(None))

    def _text(self, x, y, text, colour=MUTED, anchor="center") -> None:
        self.create_text(x * self.k, y * self.k, text=text, fill=colour,
                         anchor=anchor, font=(FACE, -round(11 * self.k)))

    def _line(self, *points, **options) -> None:
        self.create_line(*(p * self.k for p in points), **options)

    def _resized(self, event) -> None:
        if abs(event.width / self.k - self.wide) > 1:
            self.wide = event.width / self.k
            self.draw()

    def show(self, hours: list) -> None:
        """Draw these, unless they are already up: the mouse may be on it."""
        if hours != self.hours or not self.find_all():
            self.hours = hours
            self.draw()

    def draw(self) -> None:
        hours = self.hours
        self.delete("all")
        self.columns = []
        darks = [h.dark for h in hours if h.dark is not None]
        high = self.HEIGHT + (self.GAP + self.STRIP if darks else 0)
        if high != self.high:
            self.high = high
            self.configure(height=high * self.k)
        values = [v for h in hours for v in (h.gold, h.elixir) if v is not None]
        if not values:
            self._text(self.wide / 2, self.high / 2,
                       "Ancora nessun attacco finito.")
            return
        steps = axis_steps(min(values), max(values))
        left, right = self.LEFT, self.wide - self.RIGHT
        top, bottom = self.TOP, self.HEIGHT - self.BOTTOM

        def scale(steps, top, bottom, marks):
            """Draw this scale; returns where on it a value goes."""
            def height(value):
                share = (value - steps[0]) / (steps[-1] - steps[0])
                return bottom - share * (bottom - top)
            for step in marks:
                self._line(left, height(step), right, height(step), fill=LINE)
                self._text(left - 8, height(step), short(step), anchor="e")
            return height

        height = scale(steps, top, bottom, steps)
        series = [("gold", GOLD_SERIES, height),
                  ("elixir", ELIXIR_SERIES, height)]
        if darks:
            steps = axis_steps(min(darks), max(darks), 1_000)
            top, bottom = bottom + self.GAP, bottom + self.GAP + self.STRIP
            series.append(("dark", DARK_SERIES, scale(
                steps, top, bottom, (steps[0], steps[-1]))))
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
        for name, colour, height in series:
            seen = [(h, across(h.hour), height(getattr(h, name)))
                    for h in hours if getattr(h, name) is not None]
            for (a, ax, ay), (b, bx, by) in zip(seen, seen[1:]):
                if b.hour - a.hour == 1:       # no line over hours not played
                    self._line(ax, ay, bx, by, fill=colour,
                               width=max(2, round(2 * self.k)))
            shape = {"gold": self.create_oval, "elixir": self.create_rectangle,
                     "dark": self.create_polygon}[name]
            for h, x, y in seen:
                few = (h.dark_attacks if name == "dark"
                       else h.attacks) < FEW_ATTACKS
                box = ((x, y - 5, x + 5, y, x, y + 5, x - 5, y)
                       if name == "dark" else (x - 4, y - 4, x + 4, y + 4))
                shape(*(v * self.k for v in box),
                      fill=PANEL if few else colour,
                      outline=colour if few else PANEL,
                      width=max(2, round(1.5 * self.k)))
            if seen:
                ends[name] = seen[-1][1:]
        # The names at the end of the lines, pushed apart if they touch.
        if {"gold", "elixir"} <= set(ends) and abs(ends["gold"][1] - ends["elixir"][1]) < 14:
            middle = (ends["gold"][1] + ends["elixir"][1]) / 2
            up = 1 if ends["gold"][1] <= ends["elixir"][1] else -1
            ends["gold"] = (ends["gold"][0], middle - 7 * up)
            ends["elixir"] = (ends["elixir"][0], middle + 7 * up)
        for name, (x, y) in ends.items():
            self._text(x + 10, y, {"gold": "Oro", "elixir": "Elisir",
                                    "dark": "Nero"}[name],
                       INK, anchor="w")

    def _point(self, event) -> None:
        """The hour nearest the mouse: a line on it, its numbers above."""
        self.delete("mira")
        if event is None or not self.columns:
            self.on_hour(None)
            return
        x, hour = min(self.columns, key=lambda c: abs(c[0] - event.x))
        self.create_line(x, self.TOP * self.k, x,
                         (self.high - self.BOTTOM) * self.k,
                         fill=MUTED, tags="mira")
        self.tag_lower("mira")
        self.on_hour(hour)


def hour_words(hour) -> str:
    def money(value):
        return "?" if value is None else spaced(value)
    at = hour.hour % 24
    return (f"Dalle {at} alle {(at + 1) % 24}:  oro {money(hour.gold)}  ·  "
            f"elisir {money(hour.elixir)}  ·  "
            + (f"nero {money(hour.dark)}  ·  " if hour.dark is not None else "")
            + f"{hour.attacks} "
            + ("attacco" if hour.attacks == 1 else "attacchi"))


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
        self.table.tag_configure("odd", background=FIELD)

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


def ahead_of_the_emulator() -> None:
    """Let the window go first when MEmu has the processor busy.

    It needs very little, but it needs it now. The bot started from here
    keeps the normal priority: Windows does not hand this one down.
    """
    if sys.platform != "win32":
        return
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.SetPriorityClass(ctypes.c_void_p(kernel.GetCurrentProcess()),
                            0x8000)             # ABOVE_NORMAL


def main() -> int:
    ahead_of_the_emulator()
    diario.recover_builder_attacks()
    diario.recover_skipped()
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
