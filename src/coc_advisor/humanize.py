"""Timing and coordinate randomisation for the action layer.

Two independent reasons this exists:

1. Robustness. A clicker with fixed sleeps and pixel-exact targets desyncs the
   moment the game stutters or an animation runs long. Variance absorbs that.
2. The click stream does not look like a metronome.

Nothing here is cryptographic and none of it is a guarantee of anything -- it
just means the inter-click interval distribution has a realistic shape instead
of being a delta function.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass

_rng = random.Random()


def seed(value: int | None) -> None:
    """Pin the RNG for reproducible test runs. None re-seeds from the OS."""
    global _rng
    _rng = random.Random(value)


# --------------------------------------------------------------------------
# Delays
# --------------------------------------------------------------------------

def delay(mean: float, spread: float = 0.35) -> float:
    """A positive, right-skewed delay centred near `mean` seconds.

    Human reaction times are log-normal, not Gaussian: mostly quick, with an
    occasional long tail when attention wanders. `spread` is sigma in log space
    -- 0.35 gives roughly a 2x slowest/fastest ratio over typical draws.
    """
    if mean <= 0:
        return 0.0
    mu = math.log(mean) - (spread ** 2) / 2  # so E[X] == mean
    return _rng.lognormvariate(mu, spread)


def sleep(mean: float, spread: float = 0.35) -> float:
    """delay() plus the actual wait. Returns how long it slept."""
    seconds = delay(mean, spread)
    time.sleep(seconds)
    return seconds


def micro_break(probability: float = 0.04, mean: float = 7.0) -> float:
    """Occasionally pause much longer, the way a person gets distracted.

    Call this between logical steps, not inside tight loops.
    """
    if _rng.random() >= probability:
        return 0.0
    return sleep(mean, spread=0.6)


# --------------------------------------------------------------------------
# Coordinates
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Target:
    """A clickable region: centre plus the radius we may safely wander within."""

    x: int
    y: int
    radius: int = 6

    def sample(self) -> tuple[int, int]:
        """A point near the centre, biased towards it.

        Gaussian on the radius rather than uniform-in-disc: a person aims at
        the middle of a button and misses by a little, they do not scatter
        evenly across it. Clamped so we never leave the safe radius.
        """
        if self.radius <= 0:
            return self.x, self.y
        angle = _rng.uniform(0, 2 * math.pi)
        # sigma = radius/2.5 puts ~99% of draws inside the radius before clamping
        distance = abs(_rng.gauss(0, self.radius / 2.5))
        # Clamp half a pixel short so that rounding below cannot push the point
        # outside the radius -- callers treat it as a hard safety bound.
        distance = min(distance, max(self.radius - 0.5, 0.0))
        return (
            int(round(self.x + distance * math.cos(angle))),
            int(round(self.y + distance * math.sin(angle))),
        )


def bezier_path(
    start: tuple[int, int],
    end: tuple[int, int],
    steps: int | None = None,
) -> list[tuple[int, int]]:
    """Points along a cubic Bezier from start to end, with random control points.

    A straight teleport of the cursor is the clearest script signature there is,
    and it is also cheap to avoid. The control points are offset perpendicular
    to the travel direction so the curve bows to one side like a real hand
    movement rather than wobbling around the straight line.
    """
    x0, y0 = start
    x1, y1 = end
    distance = math.hypot(x1 - x0, y1 - y0)
    if distance < 2:
        return [end]

    if steps is None:
        # More points for longer travel, but capped: every point is a SendInput
        # call, and past ~60 the cost outweighs the realism.
        steps = max(8, min(60, int(distance / 12)))

    # Unit vector perpendicular to the direction of travel.
    px, py = -(y1 - y0) / distance, (x1 - x0) / distance
    bow = _rng.uniform(0.05, 0.18) * distance * _rng.choice((-1, 1))
    jitter = distance * 0.04

    c1 = (
        x0 + (x1 - x0) * 0.3 + px * bow + _rng.gauss(0, jitter),
        y0 + (y1 - y0) * 0.3 + py * bow + _rng.gauss(0, jitter),
    )
    c2 = (
        x0 + (x1 - x0) * 0.7 + px * bow + _rng.gauss(0, jitter),
        y0 + (y1 - y0) * 0.7 + py * bow + _rng.gauss(0, jitter),
    )

    points: list[tuple[int, int]] = []
    for i in range(1, steps + 1):
        t = i / steps
        # Ease in/out: slow at the start, fast in the middle, decelerating onto
        # the target. Linear t would give constant velocity, which no hand does.
        t = t * t * (3 - 2 * t)
        inv = 1 - t
        x = (
            inv ** 3 * x0
            + 3 * inv ** 2 * t * c1[0]
            + 3 * inv * t ** 2 * c2[0]
            + t ** 3 * x1
        )
        y = (
            inv ** 3 * y0
            + 3 * inv ** 2 * t * c1[1]
            + 3 * inv * t ** 2 * c2[1]
            + t ** 3 * y1
        )
        points.append((int(round(x)), int(round(y))))

    points[-1] = (x1, y1)
    return points


def hold_time() -> float:
    """How long to keep the button down for one click."""
    return max(0.02, _rng.gauss(0.075, 0.025))
