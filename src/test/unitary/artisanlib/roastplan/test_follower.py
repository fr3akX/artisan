#
# ABOUT
# Power corrections against the simulated roaster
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

from dataclasses import replace
from itertools import pairwise

import pytest

from artisanlib.roastplan.follower import Follower, PowerStep, Reading
from artisanlib.roastplan.plan import Plan

from .pretend import PretendRoaster, base_plan, roast


def test_pretend_roaster() -> None:
    run = roast(None, PretendRoaster())
    assert run.crack_s == pytest.approx(287, abs=1)
    assert run.turning_s == pytest.approx(31, abs=1)
    assert [run.bt[t] for t in (30, 60, 120, 180)] == pytest.approx([108.6, 118.1, 145.9, 168.0], abs=0.5)


def test_no_correction_when_all_is_as_planned() -> None:
    plan = base_plan()
    run = roast(plan, PretendRoaster(), Follower(plan))
    for t in range(run.crack_s):
        assert run.power[t] == plan.power_at(t)
        assert run.air[t] == plan.air_at(t)


@pytest.mark.parametrize('et0', [233.3, 237.3, 249.3, 253.3])
def test_hot_and_cold_starts_come_back(et0: float) -> None:
    plan = base_plan()
    plain = roast(plan, PretendRoaster(et0=et0, noise=0.1, seed=1))
    assert abs(plain.crack_s - plan.crack_s) >= 8
    run = roast(plan, PretendRoaster(et0=et0, noise=0.1, seed=1), Follower(plan))
    assert abs(run.crack_s - plan.crack_s) <= 6
    assert max(abs(run.bt[t] - plan.bt_at(t)) for t in range(90, run.crack_s + 1)) <= 3.5
    assert sum(a != b for a, b in pairwise(run.power[:run.crack_s])) <= 16


@pytest.mark.parametrize('factor', [1.03, 0.97])
def test_faster_and_slower_beans(factor: float) -> None:
    plan = base_plan()
    run = roast(plan, PretendRoaster(k=0.0037 * factor, noise=0.1, seed=1), Follower(plan))
    assert abs(run.crack_s - plan.crack_s) <= 12


def corrections_for_cold_start(plan: Plan, follower: Follower) -> list[int]:
    run = roast(plan, PretendRoaster(et0=200, noise=0.1, seed=1), follower)
    assert max(run.power) <= 70
    # Probe noise can trigger the planned half-cut before the physical crack.
    # Corrections stop at the prediction, even when it comes late.
    assert follower.crack is not None
    return [power - plan.power_at(t) for t, power in enumerate(run.power[:int(follower.crack.at_s)])]


def test_limits() -> None:
    plan = base_plan()
    corrections = corrections_for_cold_start(plan, Follower(plan))
    assert max(map(abs, corrections)) == 10
    changes = [t for t, (a, b) in enumerate(pairwise(corrections), 1) if a != b]
    assert changes[0] >= 20
    assert all(b - a >= 5 for a, b in pairwise(changes))
    assert all(abs(a - b) != 1 for a, b in pairwise(corrections))


def test_band_and_strength_are_used() -> None:
    plan = base_plan()
    assert max(map(abs, corrections_for_cold_start(plan, Follower(plan, band=5)))) == 5
    assert max(map(abs, corrections_for_cold_start(plan, Follower(replace(plan, band=4))))) == 4
    assert not any(corrections_for_cold_start(plan, Follower(plan, corrections=False)))
    assert not any(corrections_for_cold_start(plan, Follower(plan, strength=0)))


def test_missing_readings_hold_the_correction() -> None:
    plan = base_plan()
    follower = Follower(plan)
    for t in range(100):
        follower.sample(Reading(t, plan.bt_at(t) - 5, None))
    before = follower.sample(Reading(100, plan.bt_at(100) - 5, None))
    assert before.correction > 0
    for t in range(101, 105):
        assert follower.sample(Reading(t, None, None)) == before


def test_off_plan_is_said_after_20_s() -> None:
    plan = base_plan()
    follower = Follower(plan)
    for t in range(120):
        bt = plan.bt_at(t) + (9 if t >= 100 else 0)
        assert follower.sample(Reading(t, bt, None)).off_plan_c is None
    assert follower.sample(Reading(120, plan.bt_at(120) + 9, None)).off_plan_c == pytest.approx(9, abs=0.5)
    assert follower.sample(Reading(121, plan.bt_at(121) + 7, None)).off_plan_c is None


def test_steps_are_added() -> None:
    plan = base_plan()
    follower = Follower(plan, steps=(PowerStep(80, 110, 10),), corrections=False)
    assert follower.sample(Reading(85, 140, None)).power == 70
    assert follower.sample(Reading(110, 145, None)).power == 60


def test_corrections_wait_for_the_turn_plus_twenty_seconds() -> None:
    plan = base_plan()
    follower = Follower(plan)
    first = min(plan.curve, key=lambda point: point[1])[0] + 20
    for t in range(int(first)):
        assert follower.sample(Reading(t, plan.bt_at(t) - 6, None)).correction == 0
    assert follower.sample(Reading(first, plan.bt_at(first) - 6, None)).correction == 9


def test_a_correction_cannot_raise_high_planned_power() -> None:
    plan = base_plan()
    plan = replace(plan, power=(replace(plan.power[0], value=75),))
    follower = Follower(plan)
    for t in range(100):
        want = follower.sample(Reading(t, plan.bt_at(t) - 6, None))
        assert want.power == 75
        assert want.correction == 0


def test_a_rise_before_the_beans_cool_the_probe_is_not_the_turning_point() -> None:
    # loading marked by hand 10 s early, in a roaster that is still getting hotter
    plan = base_plan()
    follower = Follower(plan)
    early = 10
    for t in range(early):
        assert follower.sample(Reading(t, 187 + 0.4 * t, None)).correction == 0
    turning_s = min(plan.curve, key=lambda point: point[1])[0] + early
    for t in range(early, int(turning_s) + 20):
        assert follower.sample(Reading(t, plan.bt_at(t - early), None)).correction == 0
    assert follower.sample(Reading(turning_s + 20, plan.bt_at(turning_s + 20 - early), None)).correction != 0
