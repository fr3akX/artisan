#
# ABOUT
# Tests for making a plan from a recorded roast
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

from dataclasses import replace
from typing import Any

import pytest

from artisanlib.roastplan.make import RecordedRoast, make_plan
from artisanlib.roastplan.plan import Move, PlanError, check_plan

AIR, DRUM, POWER = 0, 1, 3
LOADED = 30  # index, and seconds after START
CRACK_S = 270
DROP_S = 342


def bean_reading(t: float) -> float:
    """Falls from 189 to 109 in 30 s, reaches 190 at first crack and 200.8 at the drop."""
    if t <= 0:
        return 189.0
    if t <= 30:
        return 189.0 - 80.0 * t / 30
    if t <= CRACK_S:
        return 109.0 + 81.0 * (t - 30) / (CRACK_S - 30)
    if t <= DROP_S:
        return 190.0 + 10.8 * (t - CRACK_S) / (DROP_S - CRACK_S)
    return 200.8 - 0.5 * (t - DROP_S)


def a_roast(moves: tuple[tuple[float, int, int], ...] = (), **changes: Any) -> RecordedRoast:
    """One reading a second; the moves are given in seconds after loading."""
    seconds = range(-LOADED, 400)
    moves = moves or ((0, POWER, 50), (0, AIR, 60), (14, AIR, 70), (180, POWER, 45), (271, POWER, 0))
    return replace(
        RecordedRoast(
            title='Plan A',
            roast_uuid='0123456789abcdef0123456789abcdef',
            coffee=None,
            bean_lot='Lot 1',
            green_g=200,
            times=tuple(float(t + LOADED) for t in seconds),
            bt=tuple(bean_reading(t) for t in seconds),
            et=tuple(243.3 for _ in seconds),
            charge=LOADED,
            crack=LOADED + CRACK_S,
            drop=LOADED + DROP_S,
            controls=tuple((t + LOADED, slider, value) for t, slider, value in moves),
        ),
        **changes,
    )


def without(values: tuple[float | None, ...], first_s: int, count: int) -> tuple[float | None, ...]:
    """The readings of 'count' seconds, from 'first_s' after loading on, are missing."""
    start = LOADED + first_s
    return values[:start] + (None,) * count + values[start + count :]


def test_makes_the_plan() -> None:
    plan = make_plan(a_roast(), name='Morning', warmup_target_c=195.0)
    check_plan(plan)
    assert (plan.name, plan.coffee, plan.bean_lot, plan.green_g) == ('Morning', None, 'Lot 1', 200)
    assert plan.source_roast == '0123456789abcdef0123456789abcdef'
    assert (plan.start_bt_c, plan.start_et_c, plan.warmup_target_c) == (189.0, 243.3, 195.0)
    assert (plan.crack_s, plan.crack_bt_c) == (270.0, 190.0)
    assert (plan.development_s, plan.max_drop_bt_c) == (72, 204.8)
    assert plan.power == (Move(0, 50), Move(180, 45))
    assert plan.power_after == (Move(1, 0),)
    assert plan.air == (Move(0, 60), Move(14, 70))
    assert plan.air_after == ()
    assert plan.band == 10


def test_the_curve_has_a_point_every_second_up_to_the_drop() -> None:
    plan = make_plan(a_roast(), name='A', warmup_target_c=195.0)
    assert [t for t, _ in plan.curve] == list(range(DROP_S + 1))
    for t in (100, 200, 300):
        assert plan.bt_at(t) == pytest.approx(bean_reading(t), abs=0.01)


def test_the_curve_is_the_mean_over_5_s() -> None:
    bt = list(a_roast().bt)
    bt[LOADED + 150] = bean_reading(150) + 5.0
    plan = make_plan(a_roast(bt=tuple(bt)), name='A', warmup_target_c=195.0)
    raised = [round(plan.bt_at(t) - bean_reading(t), 1) for t in range(146, 155)]
    assert raised == [0, 0, 1, 1, 1, 1, 1, 0, 0]


def test_readings_between_the_seconds() -> None:
    """Artisan samples about once a second, never exactly."""
    whole = make_plan(a_roast(), name='A', warmup_target_c=195.0)
    times = tuple(i * 1.03 for i in range(420))
    roast = a_roast(
        times=times,
        bt=tuple(bean_reading(t - 30.9) for t in times),
        et=(243.3,) * 420,
        charge=30,
        crack=292,
        drop=362,
        controls=((30.9, POWER, 50), (30.9, AIR, 60)),
    )
    plan = make_plan(roast, name='A', warmup_target_c=195.0)
    assert plan.crack_s == 269.9
    assert plan.development_s == 72
    assert all(plan.bt_at(t) == pytest.approx(whole.bt_at(t), abs=0.1) for t in range(40, 260))


def test_jitter_and_echo_are_cleaned() -> None:
    power = ((0, 44), (1, 41), (2, 50), (11, 55), (12, 60), (246, 0), (248, 1))
    moves = (*((t, POWER, value) for t, value in power), (0, AIR, 60))
    plan = make_plan(a_roast(moves, crack=LOADED + 245), name='A', warmup_target_c=195.0)
    assert plan.power == (Move(0, 50), Move(12, 60))
    assert plan.power_after == (Move(1, 0),)


def test_a_move_counts_from_when_it_was_made_not_from_its_echo() -> None:
    # a slider drawn from 50 over 55 to 60; the X3 repeats both two seconds later
    power = ((0, 50), (12, 55), (13, 60), (14, 55), (15, 60))
    moves = (*((t, POWER, value) for t, value in power), (0, AIR, 60))
    assert make_plan(a_roast(moves), name='A', warmup_target_c=195.0).power == (Move(0, 50), Move(13, 60))


def test_a_move_there_and_back_leaves_nothing() -> None:
    moves = ((0, POWER, 50), (100, POWER, 55), (101, POWER, 50), (0, AIR, 60))
    assert make_plan(a_roast(moves), name='A', warmup_target_c=195.0).power == (Move(0, 50),)


def test_the_value_in_force_at_loading_opens_the_plan() -> None:
    moves = ((-25, POWER, 30), (-9, POWER, 35), (6, POWER, 50), (-28, AIR, 60))
    plan = make_plan(a_roast(moves), name='A', warmup_target_c=195.0)
    assert plan.power == (Move(0, 35), Move(6, 50))
    assert plan.air == (Move(0, 60),)


def test_a_first_move_just_after_loading_opens_the_plan() -> None:
    plan = make_plan(a_roast(((15, POWER, 50), (3, AIR, 60))), name='A', warmup_target_c=195.0)
    assert plan.power == (Move(0, 50),)
    assert plan.air == (Move(0, 60),)


@pytest.mark.parametrize(
    ('moves', 'word'),
    [
        (((16, POWER, 50), (0, AIR, 60)), 'power'),
        (((0, POWER, 50), (100, AIR, 60)), 'air'),
        (((0, POWER, 50),), 'air'),
        (((0, AIR, 60),), 'power'),
    ],
)
def test_refuses_when_the_opening_value_is_unknown(moves: tuple[tuple[float, int, int], ...], word: str) -> None:
    with pytest.raises(PlanError, match=f'{word} at loading'):
        make_plan(a_roast(moves), name='A', warmup_target_c=195.0)


def test_cut_just_before_the_crack_belongs_to_it() -> None:
    moves = ((0, AIR, 60), (0, POWER, 50), (CRACK_S - 4, POWER, 20), (CRACK_S - 2, AIR, 80), (CRACK_S - 1, POWER, 0))
    plan = make_plan(a_roast(moves), name='A', warmup_target_c=195.0)
    assert plan.power == (Move(0, 50), Move(CRACK_S - 4, 20))
    assert plan.power_after == (Move(0, 0),)
    assert plan.air_after == (Move(0, 80),)


def test_two_cuts_just_before_the_crack_become_one() -> None:
    moves = ((0, AIR, 60), (0, POWER, 50), (CRACK_S - 2.9, POWER, 20), (CRACK_S - 0.5, POWER, 0))
    assert make_plan(a_roast(moves), name='A', warmup_target_c=195.0).power_after == (Move(0, 0),)


def test_moves_after_the_drop_are_left_out() -> None:
    # the owner sets up the next batch
    moves = ((0, AIR, 60), (0, POWER, 50), (DROP_S - 1, POWER, 0), (DROP_S + 0.5, POWER, 60), (DROP_S + 9, AIR, 100))
    plan = make_plan(a_roast(moves), name='A', warmup_target_c=195.0)
    assert plan.power_after == (Move(DROP_S - 1 - CRACK_S, 0),)
    assert plan.air_after == ()


def test_drum_is_left_out() -> None:
    moves = ((0, AIR, 60), (0, POWER, 50), (0, DRUM, 45), (100, DRUM, 70))
    plan = make_plan(a_roast(moves), name='A', warmup_target_c=195.0)
    assert plan.power == (Move(0, 50),)
    assert plan.air == (Move(0, 60),)


@pytest.mark.parametrize(
    ('missing', 'told'),
    [
        ({'charge': None}, ['CHARGE']),
        ({'crack': None}, ['FC START']),
        ({'drop': None}, ['DROP']),
        ({'charge': None, 'crack': None, 'drop': None}, ['CHARGE', 'FC START', 'DROP']),
    ],
)
def test_names_all_missing_marks(missing: dict[str, Any], told: list[str]) -> None:
    with pytest.raises(PlanError) as refusal:
        make_plan(a_roast(**missing), name='A', warmup_target_c=195.0)
    assert [mark for mark in ('CHARGE', 'FC START', 'DROP') if mark in str(refusal.value)] == told


@pytest.mark.parametrize('marks', [{'crack': LOADED - 5}, {'crack': LOADED + DROP_S + 5}, {'drop': 3}])
def test_refuses_marks_out_of_order(marks: dict[str, Any]) -> None:
    with pytest.raises(PlanError, match='order'):
        make_plan(a_roast(**marks), name='A', warmup_target_c=195.0)


@pytest.mark.parametrize('first_s', [0, 100, DROP_S - 5])
def test_refuses_a_hole_in_the_readings(first_s: int) -> None:
    roast = a_roast()
    with pytest.raises(PlanError, match='bean'):
        make_plan(replace(roast, bt=without(roast.bt, first_s, 6)), name='A', warmup_target_c=195.0)


def test_a_short_hole_is_bridged() -> None:
    roast = a_roast()
    plan = make_plan(replace(roast, bt=without(roast.bt, 100, 4)), name='A', warmup_target_c=195.0)
    assert plan.bt_at(102) == pytest.approx(bean_reading(102), abs=0.01)


def test_a_missing_reading_at_a_mark_is_filled_in() -> None:
    roast = a_roast()
    holes = without(without(without(roast.bt, 0, 1), CRACK_S, 1), DROP_S, 1)
    plan = make_plan(replace(roast, bt=holes, et=without(roast.et, 0, 1)), name='A', warmup_target_c=195.0)
    assert plan.start_et_c == 243.3
    assert plan.crack_bt_c == pytest.approx(190.0, abs=0.2)


def test_refuses_without_the_environment_temperature() -> None:
    roast = a_roast()
    with pytest.raises(PlanError, match='environment'):
        make_plan(replace(roast, et=(None,) * len(roast.et)), name='A', warmup_target_c=195.0)


def test_own_values_win() -> None:
    plan = make_plan(a_roast(), name='A', warmup_target_c=195.0, development_s=65, max_drop_bt_c=203.0)
    assert (plan.development_s, plan.max_drop_bt_c) == (65, 203.0)


def test_a_dark_roast_stays_under_the_guards_limit() -> None:
    bt = tuple(value + 11.0 if value > 150 else value for value in map(bean_reading, range(-LOADED, 400)))
    plan = make_plan(a_roast(bt=bt), name='A', warmup_target_c=195.0)
    assert plan.max_drop_bt_c == 214.0


@pytest.mark.parametrize(
    ('own', 'word'),
    [
        ({'development_s': 5}, 'development'),
        ({'max_drop_bt_c': 215.0}, 'drop'),
        ({'warmup_target_c': 20.0}, 'warm-up'),
        ({'name': ''}, 'name'),
    ],
)
def test_the_result_is_checked(own: dict[str, Any], word: str) -> None:
    with pytest.raises(PlanError, match=word):
        options: dict[str, Any] = {'name': 'A', 'warmup_target_c': 195.0, **own}
        make_plan(a_roast(), **options)


@pytest.mark.parametrize('bad', [
    {'drop': 999}, {'charge': -1}, {'bt': ()}, {'et': ()},
])
def test_bad_marks_or_incomplete_arrays_are_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(PlanError):
        make_plan(a_roast(**bad), name='Plan A', warmup_target_c=195)


@pytest.mark.parametrize('bad_time', [float('inf'), float('nan'), 0.0])
def test_invalid_sample_times_are_refused(bad_time: float) -> None:
    roast = a_roast()
    times = list(roast.times)
    times[LOADED + 50] = bad_time
    with pytest.raises(PlanError, match='time'):
        make_plan(replace(roast, times=tuple(times)), name='Plan A', warmup_target_c=195)


def test_one_missing_series_in_a_short_recording_is_refused() -> None:
    with pytest.raises(PlanError):
        make_plan(a_roast(bt=(None,) * 430, crack=31, drop=32), name='Plan A', warmup_target_c=195)
