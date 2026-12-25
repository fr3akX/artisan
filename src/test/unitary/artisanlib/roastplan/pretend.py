#
# ABOUT
# Deterministic roast simulation for plan tests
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

from __future__ import annotations

from dataclasses import dataclass
from random import Random
from typing import TYPE_CHECKING

from artisanlib.roastplan.make import RecordedRoast, make_plan
from artisanlib.roastplan.plan import Plan, value_at

from .test_plan import a_plan

if TYPE_CHECKING:
    from artisanlib.roastplan.follower import Follower


@dataclass
class RoastRun:
    bt: list[float]
    et: list[float]
    power: list[int]
    air: list[int]
    crack_s: int
    turning_s: int
    drop_s: int


class PretendRoaster:
    """One second per step. Only the probe readings have noise."""

    def __init__(self, et0: float = 243.3, bt0: float = 189.0, gain: float = 2.0,
                 k: float = 0.0037, noise: float = 0.0, seed: int = 0) -> None:
        self.heater = self.air = et0
        self.probe = bt0
        self.beans = 25.0
        self.gain = gain
        self.k = k
        self.noise = noise
        self._random = Random(seed)

    def read(self) -> tuple[float, float]:
        return self.probe + self._random.gauss(0, self.noise), self.air + self._random.gauss(0, self.noise)

    def step(self, power: int, air: int) -> None:
        target = 253 + self.gain * (power - 55) - 0.5 * (air - 70)
        self.heater += (target - self.heater) / 100
        self.air += (self.heater - self.air) / 25
        probe = self.beans + 0.3 * (self.air - self.beans)
        self.beans += self.k * (self.air - self.beans) + (0.1 if probe > 190 else 0)
        self.probe += ((self.beans + 0.3 * (self.air - self.beans)) - self.probe) / 12


def roast(plan: Plan | None, roaster: PretendRoaster, follower: Follower | None = None,
          tap_at: float | None = None) -> RoastRun:
    plan = plan or a_plan()
    run = RoastRun([], [], [], [], -1, 0, -1)
    lowest = roaster.probe
    tap = getattr(follower, 'crack_tapped', None)
    power, air = plan.power_at(0), plan.air_at(0)
    for t in range(1801):
        # Reading t is at the end of one simulated second. The follower's
        # response to that reading takes effect in the next second.
        if follower is None and run.crack_s < 0:
            power, air = plan.power_at(t), plan.air_at(t)
        roaster.step(power, air)
        bt, et = roaster.read()
        run.bt.append(bt)
        run.et.append(et)
        if roaster.probe < lowest:
            lowest = roaster.probe
            run.turning_s = t
        if run.crack_s < 0 and lowest < 190 <= roaster.probe:
            run.crack_s = t
        drop = run.crack_s >= 0 and t >= run.crack_s + plan.development_s
        if follower is None:
            power, air = plan.power_at(t), plan.air_at(t)
            if run.crack_s >= 0:
                power = value_at(plan.power_after, t - run.crack_s, power)
                air = value_at(plan.air_after, t - run.crack_s, air)
        else:
            from artisanlib.roastplan.follower import Reading

            if tap_at is not None and t >= tap_at:
                assert tap is not None
                tap(tap_at)
                tap_at = None
            want = follower.sample(Reading(t, bt, et))
            power, air = want.power, want.air
            if tap is not None:
                drop = want.drop_now
        run.power.append(power)
        run.air.append(air)
        if drop:
            run.drop_s = t
            return run
    raise AssertionError('The simulated roast did not finish.')


def base_plan() -> Plan:
    run = roast(None, PretendRoaster())
    controls = tuple(
        (float(t), slider, value)
        for slider, values in ((0, run.air), (3, run.power))
        for t, value in enumerate(values) if not t or value != values[t - 1]
    )
    recorded = RecordedRoast(
        title='Plan A', roast_uuid=None, coffee=None, bean_lot=None, green_g=200,
        times=tuple(map(float, range(len(run.bt)))), bt=tuple(run.bt), et=tuple(run.et),
        charge=0, crack=run.crack_s, drop=run.drop_s, controls=controls,
    )
    return make_plan(recorded, name='Plan A', warmup_target_c=190.0)
