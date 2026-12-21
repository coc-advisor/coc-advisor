"""Command line entry point.

Step 1 commands:
  coc doctor   inspect the machine: find the game window, test every capture
               backend, report which one returns real pixels
  coc windows  dump every candidate window (use when doctor finds nothing)
  coc shot     save a screenshot to captures/
  coc launch   start the game via its Start Menu shortcut
"""

from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .device import capture as capture_mod
from .device import game as game_mod
from .device.winapi import IS_WINDOWS

app = typer.Typer(
    add_completion=False,
    help="Clash of Clans village advisor (Google Play Games on PC).",
    no_args_is_help=True,
)
console = Console()

CAPTURES_DIR = Path("captures")


def _require_windows_or_exit() -> None:
    if not IS_WINDOWS:
        console.print(
            "[bold red]This command only runs on Windows[/] — Google Play Games "
            f"is Windows-only, and this machine reports {sys.platform!r}."
        )
        raise typer.Exit(code=2)


@app.command()
def windows(
    all_windows: bool = typer.Option(
        False, "--all", help="Include tiny and untitled windows too."
    ),
) -> None:
    """List candidate windows, so we can learn what the game is really called."""
    _require_windows_or_exit()
    from .device.winapi import list_windows

    infos = list_windows() if all_windows else game_mod.candidate_windows()
    table = Table(title=f"{len(infos)} windows", show_lines=False)
    table.add_column("hwnd", style="dim")
    table.add_column("size")
    table.add_column("class")
    table.add_column("title")
    for info in infos:
        table.add_row(
            f"0x{info.hwnd:08X}",
            f"{info.width}x{info.height}",
            info.class_name,
            info.title or "[dim]<untitled>[/]",
        )
    console.print(table)


@app.command()
def doctor(
    title: str = typer.Option(
        None,
        "--title",
        help="Regex for the game window title. Defaults to 'clash of clans'.",
    ),
    save: bool = typer.Option(
        True, "--save/--no-save", help="Write each probe's frame to captures/."
    ),
) -> None:
    """Check the machine and find a capture backend that works.

    This is the command to run first. Everything else depends on its verdict.
    """
    _require_windows_or_exit()

    pattern = re.compile(title, re.IGNORECASE) if title else game_mod.GAME_TITLE_PATTERN
    console.print(Panel.fit("Step 1 — environment check", style="bold cyan"))

    # 1. Is the game window there?
    found = game_mod.find_game(pattern)
    if found is None:
        console.print(f"[yellow]No window matched[/] {pattern.pattern!r}.")
        launcher = game_mod.find_launcher()
        if launcher:
            console.print(
                f"  Google Play Games itself is open: {launcher.describe()}\n"
                "  Open Clash of Clans inside it, then run this again."
            )
        else:
            console.print("  Google Play Games does not look open either.")
        shortcuts = game_mod.find_shortcuts(pattern)
        if shortcuts:
            console.print("  Shortcuts found, so [bold]coc launch[/] should work:")
            for path in shortcuts:
                console.print(f"    {path}")
        console.print(
            "\n  If the game [bold]is[/] running, its window has a different "
            "title than we guessed.\n  Run [bold]coc windows[/] and tell me what "
            "you see, or retry with --title."
        )
        raise typer.Exit(code=1)

    window = found.window
    console.print(f"[green]Found the game window.[/]\n  {window.describe()}")
    console.print(f"  matched on: {found.matched_on}")
    console.print(f"  foreground: {found.is_foreground()}")
    if found.children:
        console.print(f"  {len(found.children)} child window(s):")
        for child in found.children[:8]:
            console.print(f"    {child.describe()}")
        if len(found.children) > 8:
            console.print(f"    [dim]... and {len(found.children) - 8} more[/]")

    if window.width < 800 or window.height < 500:
        console.print(
            f"\n[yellow]The client area is only {window.width}x{window.height}.[/] "
            "Vision gets much harder below ~1280x720 — consider enlarging the window."
        )

    # 2. Which capture backend returns real pixels?
    console.print(Panel.fit("Capture backends", style="bold cyan"))
    if save:
        CAPTURES_DIR.mkdir(parents=True, exist_ok=True)

    table = Table(show_lines=False)
    table.add_column("backend")
    table.add_column("result")
    table.add_column("size")
    table.add_column("ms", justify="right")
    table.add_column("brightness", justify="right")
    table.add_column("colors", justify="right")
    table.add_column("notes")

    working: list[str] = []
    for name in capture_mod.PROBE_ORDER:
        result = capture_mod.probe(name, window)
        if not result.ok:
            table.add_row(
                name, "[red]failed[/]", "-", f"{result.seconds * 1000:.0f}",
                "-", "-", result.detail,
            )
            continue
        if result.looks_blank:
            verdict, note = "[yellow]blank[/]", "captured, but the frame has no image"
        else:
            verdict, note = "[green]works[/]", ""
            working.append(name)
        table.add_row(
            name,
            verdict,
            f"{result.width}x{result.height}",
            f"{result.seconds * 1000:.0f}",
            f"{result.mean_brightness:.1f}",
            str(result.unique_colors),
            note,
        )
        if save:
            _save_probe_frame(name, window)

    console.print(table)

    # 3. Verdict
    if working:
        best = working[0]
        console.print(
            Panel.fit(
                f"Use [bold green]{best}[/].\n"
                f"Next: [bold]coc shot --backend {best}[/] and check captures/.",
                style="green",
            )
        )
    else:
        console.print(
            Panel.fit(
                "[bold red]No backend returned a usable frame.[/]\n"
                "If 'wgc' errored on a missing dependency, try:\n"
                "  pip install windows-capture\n"
                "If every backend came back blank, Hyper-V is hiding the surface "
                "and we will need a different approach.\n"
                "Send me this table either way.",
                style="red",
            )
        )
        raise typer.Exit(code=1)


def _save_probe_frame(name: str, window) -> None:
    """Re-grab and write a frame so you can eyeball what each backend saw."""
    import cv2

    backend = None
    try:
        backend = capture_mod.make_backend(name)
        frame = backend.grab(window)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = CAPTURES_DIR / f"doctor-{name}-{stamp}.png"
        cv2.imwrite(str(path), frame)
        console.print(f"  [dim]wrote {path}[/]")
    except Exception as exc:
        console.print(f"  [dim]could not save {name} frame: {exc}[/]")
    finally:
        if backend is not None:
            backend.close()


@app.command()
def shot(
    backend: str = typer.Option("printwindow", "--backend", "-b"),
    title: str = typer.Option(None, "--title"),
    count: int = typer.Option(1, "--count", "-n", help="How many frames to grab."),
    interval: float = typer.Option(1.0, "--interval", help="Seconds between frames."),
    delay: float = typer.Option(
        0.0,
        "--delay",
        "-d",
        help="Seconds to wait before the first frame, to set the game up first.",
    ),
    label: str = typer.Option(
        None, "--label", "-l", help="Tag added to the filename, e.g. 'walls'."
    ),
) -> None:
    """Save screenshots to captures/ — the raw material for template matching."""
    _require_windows_or_exit()
    import time

    import cv2

    pattern = re.compile(title, re.IGNORECASE) if title else game_mod.GAME_TITLE_PATTERN
    found = game_mod.find_game(pattern)
    if found is None:
        console.print("[red]Game window not found.[/] Run [bold]coc doctor[/] first.")
        raise typer.Exit(code=1)

    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)

    if delay > 0:
        console.print(
            f"Waiting {delay:.0f}s — switch to the game and set up the screen you want."
        )
        for remaining in range(int(delay), 0, -1):
            console.print(f"  {remaining}...", end="\r")
            time.sleep(1.0)
        console.print(" " * 20, end="\r")

    slug = f"-{re.sub(r'[^a-z0-9]+', '-', label.lower()).strip('-')}" if label else ""
    device = game_mod.WindowDevice(found, capture_mod.make_backend(backend))
    try:
        for index in range(count):
            frame = device.screenshot()
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
            path = CAPTURES_DIR / f"shot{slug}-{stamp}.png"
            cv2.imwrite(str(path), frame)
            console.print(f"[green]{path}[/]  {frame.shape[1]}x{frame.shape[0]}")
            if index + 1 < count:
                time.sleep(interval)
    finally:
        device.close()


@app.command()
def launch(
    wait: float = typer.Option(
        60.0, "--wait", help="Seconds to wait for the game window to appear."
    ),
) -> None:
    """Start Clash of Clans through its Start Menu shortcut."""
    _require_windows_or_exit()
    import time

    existing = game_mod.find_game()
    if existing is not None:
        console.print("[green]Already running.[/]")
        console.print(f"  {existing.window.describe()}")
        return

    shortcut = game_mod.launch()
    console.print(f"Launched [bold]{shortcut.name}[/], waiting for the window...")

    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        found = game_mod.find_game()
        if found is not None:
            console.print(f"[green]Up.[/] {found.window.describe()}")
            return
        time.sleep(1.0)

    console.print(
        f"[yellow]No matching window after {wait:.0f}s.[/] "
        "The game may still be loading, or the window has an unexpected title — "
        "try [bold]coc windows[/]."
    )
    raise typer.Exit(code=1)


def _bank():
    from pathlib import Path as _Path

    from .vision.digits import DigitBank

    path = _Path(__file__).parent / "vision" / "digits.npz"
    if not path.exists():
        console.print(f"[red]Digit templates missing:[/] {path}")
        raise typer.Exit(code=1)
    return DigitBank.load(path)


def _report(frame, source: str) -> None:
    """Print everything the vision layer can currently read from one frame."""
    from .vision.panel import read_rows
    from .vision.resources import read_counters

    from .vision.panel import find_panel

    bank = _bank()
    console.print(Panel.fit(f"{source}  {frame.shape[1]}x{frame.shape[0]}", style="cyan"))

    # Find the panel first: when it is open the counters move left to clear it.
    panel_x = find_panel(frame)
    counters = read_counters(frame, bank, right_limit=panel_x)
    table = Table(title="Resources", show_lines=False)
    table.add_column("resource")
    table.add_column("amount", justify="right")
    table.add_column("confidence", justify="right")
    for reading in counters:
        amount = f"{reading.amount:,}".replace(",", " ") if reading.amount is not None else "?"
        style = "" if reading.confidence >= 0.8 else "yellow"
        table.add_row(reading.resource, amount, f"{reading.confidence:.2f}", style=style)
    console.print(table if counters else "[yellow]No resource counters found.[/]")

    panel_x, rows = read_rows(frame, bank, panel_x=panel_x)
    if panel_x is None:
        console.print(
            "[dim]Upgrade panel not open — open 'Edifici ed eroi' to read upgrades.[/]"
        )
        return
    table = Table(title=f"Upgrade panel (left edge x={panel_x})")
    table.add_column("#", justify="right")
    table.add_column("y", justify="right")
    table.add_column("pays in")
    table.add_column("cost", justify="right")
    table.add_column("confidence", justify="right")
    for i, row in enumerate(rows, 1):
        cost = f"{row.cost:,}".replace(",", " ") if row.cost is not None else "?"
        style = "" if row.confidence >= 0.8 else "yellow"
        table.add_row(str(i), str(row.y), row.resource, cost, f"{row.confidence:.2f}",
                      style=style)
    console.print(table)
    console.print(
        "[dim]Building names and level badges are not read yet — "
        "the badge digits are 6 px tall and need lossless captures.[/]"
    )


@app.command()
def analyze(
    path: str = typer.Argument(..., help="A PNG saved by `coc shot`."),
) -> None:
    """Read a saved screenshot. Works without the game running."""
    import cv2

    frame = cv2.imread(path)
    if frame is None:
        console.print(f"[red]Could not read[/] {path}")
        raise typer.Exit(code=1)
    _report(frame, path)


@app.command()
def read(
    backend: str = typer.Option("printwindow", "--backend", "-b"),
    title: str = typer.Option(None, "--title"),
    save: bool = typer.Option(False, "--save", help="Also keep the frame in captures/."),
) -> None:
    """Capture the game now and read what the vision layer understands."""
    _require_windows_or_exit()
    import cv2

    pattern = re.compile(title, re.IGNORECASE) if title else game_mod.GAME_TITLE_PATTERN
    found = game_mod.find_game(pattern)
    if found is None:
        console.print("[red]Game window not found.[/] Run [bold]coc doctor[/] first.")
        raise typer.Exit(code=1)

    device = game_mod.WindowDevice(found, capture_mod.make_backend(backend))
    try:
        frame = device.screenshot()
    finally:
        device.close()

    if save:
        CAPTURES_DIR.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        path = CAPTURES_DIR / f"read-{stamp}.png"
        cv2.imwrite(str(path), frame)
        console.print(f"[dim]saved {path}[/]")

    _report(frame, "live capture")


if __name__ == "__main__":
    app()
