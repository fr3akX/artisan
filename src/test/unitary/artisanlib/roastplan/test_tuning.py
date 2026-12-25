#
# ABOUT
# Tests for power response measurement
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

"""Pairs of tuning batches on the pretend roaster, whose true answer to power is known."""

from __future__ import annotations

from dataclasses import replace
from random import Random
from typing import Any

import pytest

from artisanlib.roastplan.follower import Follower
from artisanlib.roastplan.plan import Plan, PlanError
from artisanlib.roastplan.tuning import STEPS_1, STEPS_2, measure

from .pretend import PretendRoaster, base_plan, roast

# °C in 60 s for one lasting point of power, by the pretend roaster's gain
TRUE_EFFECT = {1.2: 0.101, 2.0: 0.168}


def batches(first: PretendRoaster, second: PretendRoaster) -> tuple[list[float], list[float]]:
    """The bean readings of tuning batches 1 and 2, by second after loading."""
    plan = base_plan()
    return (
        roast(plan, first, Follower(plan, steps=STEPS_1, corrections=False)).bt,
        roast(plan, second, Follower(plan, steps=STEPS_2, corrections=False)).bt,
    )


def ordinary_roaster(chance: Random) -> PretendRoaster:
    """A roaster as different from batch to batch as the recorded roasts are."""
    return PretendRoaster(
        et0=chance.gauss(243.3, 3.0),
        bt0=chance.gauss(189.0, 1.5),
        k=0.0037 * (1 + chance.gauss(0, 0.015)),
        noise=0.1,
        seed=chance.randrange(10**6),
    )


def test_steps_keep_the_heat_the_same() -> None:
    for steps in (STEPS_1, STEPS_2):
        assert sum((step.to_s - step.from_s) * step.points for step in steps) == 0
        assert [(step.from_s, step.to_s) for step in steps] == [(80, 110), (130, 160)]
    assert [step.points for step in STEPS_1] == [10, -10]
    assert [step.points for step in STEPS_2] == [-10, 10]


@pytest.mark.parametrize('gain', [1.2, 2.0])
def test_finds_the_response(gain: float) -> None:
    response = measure(*batches(PretendRoaster(gain=gain), PretendRoaster(gain=gain)))
    assert response.usable
    assert response.effect60 == pytest.approx(TRUE_EFFECT[gain], rel=0.15)
    assert response.strength == pytest.approx(0.25 / response.effect60)
    assert response.band == 10


def test_seconds_is_when_half_of_the_effect_is_felt() -> None:
    # one more point for 60 s on the pretend roaster reaches half of its effect after 42 s
    response = measure(*batches(PretendRoaster(), PretendRoaster()))
    assert response.seconds == pytest.approx(42, abs=4)


def test_ordinary_differences_between_batches() -> None:
    chance = Random(1)
    found = [measure(*batches(ordinary_roaster(chance), ordinary_roaster(chance))) for _ in range(20)]
    assert all(response.usable for response in found)
    assert sum(abs(response.effect60 / TRUE_EFFECT[2.0] - 1) <= 0.3 for response in found) >= 16


def cautious(bt_1: list[float], bt_2: list[float]) -> bool:
    response = measure(bt_1, bt_2)
    return (response.usable, response.strength, response.band) == (False, 1.5, 5)


def test_unusable_when_power_does_nothing() -> None:
    assert cautious(*batches(PretendRoaster(gain=0, noise=0.1, seed=1), PretendRoaster(gain=0, noise=0.1, seed=2)))


def test_unusable_when_a_batch_went_wrong() -> None:
    bt_1, bt_2 = batches(PretendRoaster(noise=0.1, seed=1), PretendRoaster(noise=0.1, seed=2))
    assert cautious(bt_1, [bt + (6 if t >= 150 else 0) for t, bt in enumerate(bt_2)])


def test_unusable_when_the_batches_were_swapped() -> None:
    bt_1, bt_2 = batches(PretendRoaster(), PretendRoaster())
    assert cautious(bt_2, bt_1)


def test_unusable_when_both_batches_are_the_same_roast() -> None:
    bt_1, _ = batches(PretendRoaster(), PretendRoaster())
    assert cautious(bt_1, bt_1)


@pytest.mark.parametrize('length', [0, 150, 229])
def test_refuses_batches_that_end_too_early(length: int) -> None:
    bt_1, bt_2 = batches(PretendRoaster(), PretendRoaster())
    measure(bt_1[:230], bt_2[:230])
    for pair in ((bt_1[:length], bt_2), (bt_1, bt_2[:length])):
        with pytest.raises(PlanError, match='3:50'):
            measure(*pair)


@pytest.mark.parametrize('bad', [float('nan'), None, 'missing', 1e200])
def test_refuses_readings_that_are_not_numbers(bad: Any) -> None:
    bt_1, bt_2 = batches(PretendRoaster(), PretendRoaster())
    bt_2[100] = bad
    with pytest.raises(PlanError, match='[Bb]ean'):
        measure(bt_1, bt_2)


def weak_roaster_plan(gain: float) -> Plan:
    run = roast(None, PretendRoaster(gain=gain))
    curve = tuple((float(t), bt) for t, bt in enumerate(run.bt))
    return replace(base_plan(), curve=curve, crack_s=float(run.crack_s))


@pytest.mark.parametrize('et0', [237.3, 249.3])
def test_tuned_following(et0: float) -> None:
    gain = 1.2
    response = measure(*batches(PretendRoaster(gain=gain), PretendRoaster(gain=gain)))
    plan = weak_roaster_plan(gain)
    follower = Follower(plan, strength=response.strength, band=response.band)
    run = roast(plan, PretendRoaster(et0=et0, gain=gain, noise=0.1, seed=1), follower)
    assert abs(run.crack_s - plan.crack_s) <= 6
