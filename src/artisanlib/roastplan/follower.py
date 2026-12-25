#
# ABOUT
# Follow planned power and air with small corrections
#
# COPYRIGHT (C) 2010-2026 The Artisan team and all contributors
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

from artisanlib.roastplan.plan import Plan, value_at

STRENGTH: Final = 1.5
LOOK_AHEAD_S: Final = 20.0
SLOPE_S: Final = 15.0
TAP_WINDOW_S: Final = 25.0
HALF_CUT_S: Final = 10.0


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

        self._crack: Crack | None = None
        self._ask = False
        self._marked = False
        self._last_power = plan.power_at(0)
        self._last_base_power = self._last_power
        # An early crack can overtake moves still due on the loading clock.
        # Start development with the settings at the plan's own first crack.
        self._power_at_crack = plan.power_at(plan.crack_s)
        self._air_at_crack = plan.air_at(plan.crack_s)
        self._half_power = 0
        self._played_power_s: float | None = None
        self._played_air_s = 0.0
        self._late_tap_limit: int | None = None
        self._temperature_due: float | None = None
        self._drop_at: float | None = None

    @property
    def crack(self) -> Crack | None:
        return self._crack

    @property
    def total_s(self) -> float:
        if self._drop_at is not None:
            return self._drop_at
        if self._crack is None:
            return self._plan.total_s
        due = self._crack.at_s + self._plan.development_s
        return due if self._temperature_due is None else min(due, self._temperature_due)

    def drop_in(self, t: float) -> float | None:
        return None if self._crack is None else self.total_s - t

    def crack_tapped(self, t: float) -> None:
        if self._crack is not None:
            if self._crack.heard or self._marked or t > self._crack.at_s + TAP_WINDOW_S:
                return
            # Rewinding the development clock must not undo an earlier power cut.
            if self._played_power_s is not None:
                self._late_tap_limit = self._last_power
        self._begin_development(Crack(t, heard=True))

    def _begin_development(self, crack: Crack) -> None:
        if self._crack is None and self._last_power < self._last_base_power:
            # Ending a downward correction or tuning step must not add heat
            # before the first development move.
            self._power_at_crack = min(self._last_power, self._power_at_crack)
        self._crack = crack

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

        start, previous = self._samples[0]
        if start < t - SLOPE_S:
            # Samples need not fall exactly on a second.
            next_t, next_bt = self._samples[1]
            previous += (next_bt - previous) * ((t - SLOPE_S - start) / (next_t - start))
            start = t - SLOPE_S
        slope = (bt - previous) / (t - start) if t > start else 0.0
        if self._turning_s is not None and bt >= self._plan.crack_bt_c - 5:
            self._ask = True
            if self._crack is None and bt >= self._plan.crack_bt_c:
                self._begin_development(Crack(t, heard=False))
                target = value_at(self._plan.power_after, 0, self._power_at_crack)
                self._half_power = (self._last_power + target + 1) // 2

        if self._crack is not None:
            self._temperature_due = None
            if slope > 0.02:
                self._temperature_due = t + max(0.0, self._plan.max_drop_bt_c - bt) / slope
            return
        self._correct(t, bt, start, previous)

    def _correct(self, t: float, bt: float, start: float, previous: float) -> None:
        difference = bt - self._plan.bt_at(t)
        if abs(difference) <= 8:
            self._off_since = self._off_plan_c = None
        elif self._off_since is None:
            self._off_since = t
        elif t - self._off_since >= 20:
            self._off_plan_c = difference

        if (t <= start or self._turning_s is None or t < self._turning_s + 20
                or t - self._changed_at < 5 or not self._band):
            return
        # The slope of the difference equals the difference of the two slopes.
        old_difference = previous - self._plan.bt_at(start)
        error = difference + LOOK_AHEAD_S * (difference - old_difference) / (t - start)
        wanted = round(max(-self._band, min(self._band, -self._strength * error)))
        if abs(wanted - self._correction) >= 2:
            self._correction = wanted
            self._changed_at = t

    def _development(self, t: float, bt: float | None, crack: Crack) -> Want:
        elapsed = t - crack.at_s
        if self._drop_at is None:
            due = crack.at_s + self._plan.development_s
            if t >= due:
                self._drop_at = due
            elif self._temperature_due is not None and t >= self._temperature_due:
                # also when the readings stopped before the beans got there
                self._drop_at = self._temperature_due
            elif bt is not None and bt >= self._plan.max_drop_bt_c:
                self._drop_at = t

        ask = not crack.heard and elapsed < TAP_WINDOW_S and self._drop_at is None
        mark = None
        if not ask and not self._marked:
            self._marked = True
            mark = crack

        # A tap can move the clock back. Retime future moves without undoing
        # or replaying past ones. Air starts at prediction, power at the full cut.
        self._played_air_s = max(self._played_air_s, elapsed)
        air = value_at(self._plan.air_after, self._played_air_s, self._air_at_crack)
        power = self._half_power
        if crack.heard or elapsed >= HALF_CUT_S:
            self._played_power_s = max(self._played_power_s or 0.0, elapsed)
            power = value_at(self._plan.power_after, self._played_power_s, self._power_at_crack)
            if self._late_tap_limit is not None:
                power = min(power, self._late_tap_limit)
                self._late_tap_limit = power
        return Want(power, air, power, 0, None, ask, mark, self._drop_at is not None)

    def sample(self, reading: Reading) -> Want:
        t = reading.t
        if reading.bt is not None and isfinite(reading.bt):
            self._observe(t, reading.bt)
        if self._crack is not None:
            want = self._development(t, reading.bt, self._crack)
            self._last_power = want.power
            return want
        self._last_base_power = self._plan.power_at(t)
        planned = self._last_base_power
        for step in self._steps:
            if step.from_s <= t < step.to_s:
                planned = min(100, max(0, planned + step.points))
        power = max(0, min(max(70, planned), planned + self._correction))
        self._last_power = power
        return Want(power, self._plan.air_at(t), planned, power - planned, self._off_plan_c,
                    ask_for_crack=self._ask, mark_crack=None, drop_now=False)
