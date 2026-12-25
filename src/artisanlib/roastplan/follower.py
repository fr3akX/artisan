#
# ABOUT
# Follow planned power and air with small corrections
#
# COPYRIGHT (C) 2010-2026 The Artisan team represented by
#   Marko Luther <marko.luther@gmx.net> (maintainer) and all contributors
#
# LICENSE
# This program or module is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# MAINTAINER
# Marko Luther, 2026
#
# AUTHOR
# Claude (Anthropic), 2026

"""What power and air should be now, by a plan.

The planned moves are played by the clock. The power is nudged by how far the
beans are off the planned curve and how fast that grows: "strength" points per
°C, looking ahead, within a band. The follower only answers; it sends nothing.
"""

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from typing import Final

from artisanlib.roastplan.plan import Plan

STRENGTH: Final = 1.5
LOOK_AHEAD_S: Final = 20.0
SLOPE_S: Final = 15.0


@dataclass(frozen=True, slots=True)
class Reading:
    t: float
    bt: float | None
    et: float | None


@dataclass(frozen=True, slots=True)
class PowerStep:
    from_s: float
    to_s: float
    points: int


@dataclass(frozen=True, slots=True)
class Crack:
    at_s: float
    heard: bool


@dataclass(frozen=True, slots=True)
class Want:
    power: int
    air: int
    planned_power: int
    correction: int
    off_plan_c: float | None
    ask_for_crack: bool
    mark_crack: Crack | None
    drop_now: bool


class Follower:
    """Calculate desired settings from one new sample at a time, without sending them."""

    def __init__(self, plan: Plan, *, strength: float = STRENGTH, band: int = 10,
                 steps: Sequence[PowerStep] = (), corrections: bool = True) -> None:
        self._plan = plan
        self._strength = strength
        self._band = max(0, min(band, plan.band, 10)) if corrections else 0
        self._steps = tuple(steps)
        # The probe has met the beans once it is halfway to the plan's lowest reading. Before
        # that, a small rise is a roaster still getting hotter, not the turning point.
        self._met_beans_c = (plan.bt_at(0) + min(bt for _, bt in plan.curve)) / 2
        self._low = float('inf')
        self._low_at = 0.0
        self._turning_s: float | None = None
        self._samples: deque[tuple[float, float]] = deque()
        self._correction = 0
        self._changed_at = float('-inf')
        self._off_since: float | None = None
        self._off_plan_c: float | None = None

    def _observe(self, t: float, bt: float) -> None:
        if self._turning_s is None:
            if bt < self._low:
                self._low = bt
                self._low_at = t
            elif bt >= self._low + 1 and self._low < self._met_beans_c:
                self._turning_s = self._low_at

        self._samples.append((t, bt))
        while len(self._samples) > 1 and self._samples[1][0] <= t - SLOPE_S:
            self._samples.popleft()

        difference = bt - self._plan.bt_at(t)
        if abs(difference) <= 8:
            self._off_since = self._off_plan_c = None
        elif self._off_since is None:
            self._off_since = t
        elif t - self._off_since >= 20:
            self._off_plan_c = difference

        if (self._turning_s is None or t < self._turning_s + 20
                or t - self._changed_at < 5 or not self._band):
            return
        start, previous = self._samples[0]
        if t <= start:
            return
        if start < t - SLOPE_S:
            # Samples need not fall exactly on a second.
            next_t, next_bt = self._samples[1]
            previous += (next_bt - previous) * ((t - SLOPE_S - start) / (next_t - start))
            start = t - SLOPE_S
        # The slope of the difference equals the difference of the two slopes.
        old_difference = previous - self._plan.bt_at(start)
        error = difference + LOOK_AHEAD_S * (difference - old_difference) / (t - start)
        wanted = round(max(-self._band, min(self._band, -self._strength * error)))
        if abs(wanted - self._correction) >= 2:
            self._correction = wanted
            self._changed_at = t

    def sample(self, reading: Reading) -> Want:
        t = reading.t
        if reading.bt is not None and isfinite(reading.bt):
            self._observe(t, reading.bt)
        planned = self._plan.power_at(t)
        for step in self._steps:
            if step.from_s <= t < step.to_s:
                planned = min(100, max(0, planned + step.points))
        power = max(0, min(max(70, planned), planned + self._correction))
        return Want(power, self._plan.air_at(t), planned, power - planned, self._off_plan_c,
                    ask_for_crack=False, mark_crack=None, drop_now=False)
