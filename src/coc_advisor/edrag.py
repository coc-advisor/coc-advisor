"""Electro Dragons + Balloons ("E-Drag Loon"), after the Clash Rekt bot.

The plan, as that bot's attack/edragon.py runs it (read 16/12):

1. pick the side of the base nearest the Town Hall, and on it the point
   nearest the Town Hall;
2. the Electro Dragons in a line 320 px wide centred there;
3. the Balloons on the same line, right behind them;
4. whatever the game refused, again at once, a little further out;
5. heroes and the siege machine at the point nearest the Town Hall;
6. Rage spells on the way in: two at 160 px towards the Town Hall, three
   at 300 px; anything else (Earthquake) on the Town Hall itself;
7. hero abilities a few seconds later, then anything still in hand.

The side lines are that bot's, measured at 1600x900 on a fully zoomed-out
base, and checked against our own captures. It leaves the bottom-left side
out, where the End Battle / Surrender button sits.

Every tap is a deployment, so the module is only ever called on the attack
screen, after the search: troops cost nothing to train since the winter
update, and no resource is spent here.
"""

from __future__ import annotations

import math
import time

from . import battlectl
from .safety import NullSwitch
from .vision import army

# (one end, other end) of each side the line may go on, frame pixels.
SIDES = {
    "in basso a destra": ((1123, 711), (1451, 460)),
    "in alto a destra": ((1444, 398), (949, 26)),
    "in alto a sinistra": ((658, 22), (167, 392)),
}
BASE_CENTRE = (805, 366)
ISO_SQUASH = 0.755             # screen height per ground width, from the sides       # middle of the diamond, for "outwards"
TH_FALLBACK = (800, 380)       # aimed at when the Town Hall is not found

LINE_WIDTH = 320               # the dragon line
OUTWARDS = 16                  # px outside the red border, so taps are not refused
RETRY_OUTWARDS = 45            # and further out for the ones that were
HERO_PRIORITY = ("hero_queen", "hero_king", "hero_warden", "hero_prince",
                 "hero_rc", "hero_duke")

RAGE_FORWARD = (160, 300)      # along the way to the Town Hall
RAGE_SIDEWAYS = ((-70, 70), (-90, 50, 190))

TAP_PAUSE = 0.12               # between dragons in the line
AFTER_LINE = 0.6
REFUSED_CHECK = 1.5
ABILITY_DELAY = 7.0

# The bar of the last attack, so the next one can check it in under a second
# instead of reading it from scratch (army.read_bar_again). Forgotten when
# the bot restarts.
_last_bar: list = []


# ----- geometry -------------------------------------------------------

def _unit(dx: float, dy: float) -> tuple[float, float]:
    length = math.hypot(dx, dy) or 1.0
    return dx / length, dy / length


def _outwards(point, side, distance: float) -> tuple[int, int]:
    """`point` moved `distance` px off `side`, away from the base."""
    (x1, y1), (x2, y2) = side
    ux, uy = _unit(x2 - x1, y2 - y1)
    nx, ny = -uy, ux
    cx, cy = BASE_CENTRE
    if (point[0] - cx) * nx + (point[1] - cy) * ny < 0:
        nx, ny = -nx, -ny
    x = point[0] + nx * distance
    y = point[1] + ny * distance
    return int(min(1590, max(10, x))), int(min(715, max(10, y)))


def nearest_side(target) -> str:
    def midpoint_distance(name):
        (x1, y1), (x2, y2) = SIDES[name]
        return math.hypot((x1 + x2) / 2 - target[0], (y1 + y2) / 2 - target[1])
    return min(SIDES, key=midpoint_distance)


def point_on_side(target, side, margin: float) -> tuple[int, int]:
    """The point of `side` nearest `target`, kept `margin` px from its ends.

    "Nearest" on the ground, not on the screen. The base is drawn squashed
    (every side climbs 0.755 px per px across), and measured on the screen
    the nearest point to a Town Hall in the middle came out at one end of
    the side instead of its middle. Unsquashed first, it is the middle.
    """
    (x1, y1), (x2, y2) = side
    k = ISO_SQUASH
    ax, ay, bx, by = x1, y1 / k, x2, y2 / k
    length = math.hypot(bx - ax, by - ay)
    ux, uy = (bx - ax) / length, (by - ay) / length
    t = (target[0] - ax) * ux + (target[1] / k - ay) * uy
    # The margin is in screen pixels along the side.
    screen_len = math.hypot(x2 - x1, y2 - y1)
    m = margin * length / screen_len
    t = min(max(t, m), length - m)
    return int(ax + ux * t), int((ay + uy * t) * k)


def line_points(side, centre, count: int, *, width: float = LINE_WIDTH,
                out: float = OUTWARDS) -> list[tuple[int, int]]:
    """`count` points spread over `width` px of `side`, centred on `centre`."""
    if count <= 0:
        return []
    (x1, y1), (x2, y2) = side
    ux, uy = _unit(x2 - x1, y2 - y1)
    if count == 1:
        offsets = [0.0]
    else:
        step = width / (count - 1)
        offsets = [-width / 2 + step * i for i in range(count)]
    return [_outwards((centre[0] + ux * o, centre[1] + uy * o), side, out)
            for o in offsets]


def rage_points(entry, townhall) -> list[tuple[int, int]]:
    fx, fy = _unit(townhall[0] - entry[0], townhall[1] - entry[1])
    sx, sy = -fy, fx
    points = []
    for forward, sideways in zip(RAGE_FORWARD, RAGE_SIDEWAYS):
        for s in sideways:
            points.append((int(entry[0] + fx * forward + sx * s),
                           int(entry[1] + fy * forward + sy * s)))
    return points


def plan(townhall) -> dict:
    """Where everything goes, for a Town Hall at `townhall`."""
    name = nearest_side(townhall)
    side = SIDES[name]
    centre = point_on_side(townhall, side, LINE_WIDTH / 2)
    hero = _outwards(point_on_side(townhall, side, 0), side, OUTWARDS)
    return {"side_name": name, "side": side, "centre": centre, "hero": hero,
            "rage": rage_points(centre, townhall)}


# ----- the attack -----------------------------------------------------

def _first(cards, *names):
    for name in names:
        for card in cards:
            if card.name == name:
                return card
    return None


def run(device, bank, *, kill=None, log=print, save=None) -> dict:
    """Deploy the whole army the E-Drag Loon way. Returns what was done."""
    global _last_bar
    kill = kill or NullSwitch()
    save = save or (lambda frame, label: None)
    done = {"carte": 0, "lato": None, "municipio": None}

    zoom = getattr(device, "zoom_out", None)
    if callable(zoom):
        zoom(log=log)

    frame = device.screenshot()
    if battlectl.clear_event_menu(device, log=log, frame=frame):
        kill.sleep(1.5)
        frame = device.screenshot()
    cards = army.read_bar_again(frame, _last_bar)
    same = bool(cards)
    if not same:
        cards = army.read_bar(frame)
    _last_bar = cards or []
    if not cards:
        log("   barra delle truppe non riconosciuta: nessuna carta nota")
        return done
    counts = {c.name: army.read_count(frame, c, bank) for c in cards}
    log("   barra: " + ", ".join(
        f"{c.name.split('_', 1)[1]}" + (f" x{counts[c.name]}" if counts[c.name] else "")
        for c in cards)
        + ("  (uguale all'attacco prima)" if same else "  (letta tutta)"))

    townhall = army.find_townhall(frame)
    done["municipio"] = townhall
    if townhall is None:
        log("   municipio non trovato: miro al centro della base")
        townhall = TH_FALLBACK
    else:
        log(f"   municipio a {townhall}")
    where = plan(townhall)
    side, centre = where["side"], where["centre"]
    done["lato"] = where["side_name"]
    log(f"   lato {where['side_name']}, centro della fila {centre}")

    def deploy_line(card, count, out=OUTWARDS):
        device.press(*card.tap)
        kill.sleep(0.15)
        device.taps(line_points(side, centre, count, out=out), pause=TAP_PAUSE)

    # 1-2) the line: Electro Dragons, then Balloons on the same line. A
    # Dragon army without Electro Dragons goes the same way.
    line_cards = [c for c in (_first(cards, "troop_edragon", "troop_dragon"),
                              _first(cards, "troop_dragon_rider"),
                              _first(cards, "troop_balloon", "troop_rocket_balloon"))
                  if c is not None]
    if not line_cards:
        log("   niente draghi ne' mongolfiere in barra")
    for card in line_cards:
        kill.check("schieramento")
        count = counts.get(card.name) or 8
        deploy_line(card, count)
        log(f"   {card.name.split('_', 1)[1]}: {count} in fila")
        done["carte"] += 1
        kill.sleep(AFTER_LINE)
    save(device.screenshot(), "fila")

    # 3) what the game refused, again, further out.
    kill.sleep(REFUSED_CHECK)
    frame = device.screenshot()
    for card in line_cards:
        if army.is_full(frame, card):
            left = army.read_count(frame, card, bank) or 3
            log(f"   {card.name.split('_', 1)[1]}: {left} rifiutati, li rimetto piu' fuori")
            deploy_line(card, left, out=RETRY_OUTWARDS)
            kill.sleep(0.6)

    # 4) heroes and the siege machine at the point nearest the Town Hall.
    heroes = sorted((c for c in cards if c.kind == "hero"),
                    key=lambda c: HERO_PRIORITY.index(c.name)
                    if c.name in HERO_PRIORITY else 99)
    for card in heroes + [c for c in cards if c.kind == "siege"]:
        kill.check("schieramento")
        device.press(*card.tap)
        kill.sleep(0.15)
        device.press(*where["hero"])
        kill.sleep(0.25)
        done["carte"] += 1
    if heroes:
        log(f"   eroi e assedio in {where['hero']}")

    # 5) spells: Rage along the way in, everything else on the Town Hall.
    rage = _first(cards, "spell_rage")
    if rage is not None:
        n = counts.get(rage.name) or len(where["rage"])
        points = where["rage"][:n]
        device.press(*rage.tap)
        kill.sleep(0.15)
        device.taps(points, pause=0.2)
        log(f"   furia: {len(points)} sul percorso")
        done["carte"] += 1
    for card in cards:
        if card.kind == "spell" and card.name != "spell_rage":
            n = counts.get(card.name) or 1
            device.press(*card.tap)
            kill.sleep(0.15)
            device.taps([townhall] * n, pause=0.3)
            log(f"   {card.name.split('_', 1)[1]}: {n} sul municipio")
            done["carte"] += 1
    save(device.screenshot(), "pozioni")

    # No "refused" check on heroes or siege machines: their cards stay
    # coloured once they are out -- a hero's with a health bar over it, a
    # siege machine's for as long as the machine is alive -- and the only
    # thing a second tap does is set them off. On a hero that fires the
    # ability, and the first real attack fired two of them that way,
    # seconds early. On a Stone Slammer it makes the balloon drop its load
    # then and there: users saw it crash halfway across the base, about
    # ten seconds in, which is exactly when this pass runs. Both are
    # deployed in step 4 and neither needs a second chance here.

    # 6) abilities.
    kill.sleep(ABILITY_DELAY)
    battlectl.clear_event_menu(device, log=log)
    for card in heroes:
        device.press(*card.tap)
        kill.sleep(0.2)
    if heroes:
        log("   abilita' degli eroi attivate")

    # 7) anything still in hand: troops on the line, spells on the Town Hall.
    kill.sleep(1.0)
    frame = device.screenshot()
    if battlectl.clear_event_menu(device, log=log, frame=frame):
        kill.sleep(1.5)
        frame = device.screenshot()
    for card in cards:
        if card.kind in ("hero", "siege") or not army.is_full(frame, card):
            continue
        n = army.read_count(frame, card, bank) or 2
        device.press(*card.tap)
        kill.sleep(0.15)
        if card.kind == "spell":
            device.taps([townhall] * n, pause=0.3)
        else:
            device.taps(line_points(side, centre, n, out=RETRY_OUTWARDS), pause=TAP_PAUSE)
        log(f"   avanzava {card.name.split('_', 1)[1]} x{n}: schierato")
    save(device.screenshot(), "abilita")
    return done
