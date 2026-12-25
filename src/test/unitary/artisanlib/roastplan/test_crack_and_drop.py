#
# ABOUT
# First crack and drop during a planned roast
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

import pytest

from artisanlib.roastplan.follower import Crack, Follower, PowerStep, Reading, Want
from artisanlib.roastplan.make import AIR, POWER, RecordedRoast, make_plan
from artisanlib.roastplan.plan import Move, Plan

from .pretend import PretendRoaster, base_plan, roast
from .test_plan import a_plan


def sample(follower: Follower, t: float, bt: float | None = 190.0) -> Want:
    return follower.sample(Reading(t, bt, None))


def approaching(plan: Plan | None = None) -> Follower:
    follower = Follower(plan or a_plan(), corrections=False)
    sample(follower, 0, 191)
    sample(follower, 30, 109)
    sample(follower, 50, 115)
    sample(follower, 255, 188)
    return follower


def test_ask_for_crack() -> None:
    follower = Follower(a_plan())
    assert not sample(follower, 0, 191).ask_for_crack
    assert follower.crack is None
    assert follower.drop_in(0) is None
    assert follower.total_s == pytest.approx(342.5)
    sample(follower, 30, 109)
    assert not sample(follower, 250, 184.9).ask_for_crack
    assert sample(follower, 255, 185).ask_for_crack
    assert sample(follower, 260, 184.8).ask_for_crack
    assert sample(follower, 270).ask_for_crack
    assert sample(follower, 294).ask_for_crack
    assert not sample(follower, 295).ask_for_crack


def test_prediction_cuts_halfway_then_fully() -> None:
    follower = approaching(a_plan(air_after=(Move(0, 90), Move(5, 95))))
    assert sample(follower, 269, 189).power == 35
    for t in range(270, 280):
        want = sample(follower, t)
        assert want.power == 18
        assert want.air == (90 if t < 275 else 95)
        assert want.correction == 0
    assert sample(follower, 280).power == 0
    assert follower.crack == Crack(270, False)


def test_tap_cuts_fully_and_wins() -> None:
    follower = approaching()
    sample(follower, 270)
    follower.crack_tapped(276)
    assert follower.crack == Crack(276, True)
    assert follower.drop_in(276) == pytest.approx(72)
    want = sample(follower, 276)
    assert want.power == 0
    assert not want.ask_for_crack


def test_early_tap() -> None:
    plan = a_plan()
    follower = Follower(plan)
    for t in range(262):
        sample(follower, t, plan.bt_at(t) - 5)
    follower.crack_tapped(262)
    assert sample(follower, 262, 187).power == 0
    assert follower.crack == Crack(262, True)
    assert sample(follower, 280, 189).correction == 0


@pytest.mark.parametrize(('lead_s', 'ahead_c'), [(6, 1), (10, 2)])
@pytest.mark.parametrize('tap_delay', [None, 0, 4, 16])
def test_early_crack_keeps_the_recorded_cut_and_air(
        lead_s: int, ahead_c: int, tap_delay: int | None) -> None:
    run = roast(None, PretendRoaster())
    cut = run.crack_s - lead_s
    recorded = RecordedRoast(
        title='Plan A', roast_uuid=None, coffee=None, bean_lot=None, green_g=200,
        times=tuple(map(float, range(len(run.bt)))), bt=tuple(run.bt), et=tuple(run.et),
        charge=0, crack=run.crack_s, drop=run.drop_s,
        controls=((0, POWER, 35), (0, AIR, 70), (cut, POWER, 0), (cut, AIR, 90)),
    )
    plan = make_plan(recorded, name='Plan A', warmup_target_c=190.0)
    assert not plan.power_after and not plan.air_after
    crack = next(t for t in range(run.turning_s, cut) if plan.bt_at(t) + ahead_c >= plan.crack_bt_c)

    follower = Follower(plan)
    before = sample(follower, 0, plan.bt_at(0) + ahead_c)
    for t in range(1, crack):
        before = sample(follower, t, plan.bt_at(t) + ahead_c)
    assert before.correction < 0 and before.power > 0 and before.air == 70
    half = (before.power + 1) // 2
    full_at = min(10, tap_delay) if tap_delay is not None else 10
    drop = plan.development_s + (tap_delay or 0)
    for elapsed in range(drop + 1):
        t = crack + elapsed
        if elapsed == tap_delay:
            follower.crack_tapped(t)
        want = sample(follower, t, plan.bt_at(t) + ahead_c)
        assert (want.power, want.air) == (half if elapsed < full_at else 0, 90)
        assert want.correction == 0
        assert want.drop_now == (elapsed == drop)
    assert follower.crack == Crack(crack + (tap_delay or 0), tap_delay is not None)


def test_early_tap_takes_only_the_final_settings_at_the_planned_crack() -> None:
    plan = a_plan(power=(Move(0, 35), Move(262, 25), Move(267, 40)),
                  air=(Move(0, 70), Move(260, 90), Move(265, 55)),
                  power_after=(Move(14, 0),), air_after=(Move(8, 95),))
    follower = approaching(plan)
    follower.crack_tapped(257)
    for t in range(257, 273):
        want = sample(follower, t)
        assert want.power == (40 if t < 271 else 0)
        assert want.air == (55 if t < 265 else 95)


def test_a_late_crack_does_not_repeat_a_cut() -> None:
    plan = a_plan(power=(Move(0, 35), Move(264, 0)), air=(Move(0, 70), Move(264, 90)), power_after=())
    follower = approaching(plan)
    assert sample(follower, 263, 188).power == 35
    for t in range(264, 300):
        want = sample(follower, t, 189 if t < 280 else 190)
        assert (want.power, want.air) == (0, 90)
    assert follower.crack == Crack(280, False)


def test_tap_does_not_replay_air_or_skip_power_held_until_the_tap() -> None:
    follower = approaching(a_plan(power_after=(Move(0, 15), Move(5, 0)),
                                  air_after=(Move(4, 95), Move(12, 75))))
    assert sample(follower, 260).power == 25
    assert sample(follower, 264).air == 95
    follower.crack_tapped(267)
    for t in range(267, 282):
        want = sample(follower, t)
        assert want.air == (95 if t < 279 else 75)
        assert want.power == (15 if t < 272 else 0)


def test_late_tap_moves_the_drop_but_not_the_power() -> None:
    follower = approaching(a_plan(power_after=(Move(0, 20), Move(5, 0))))
    sample(follower, 270)
    assert sample(follower, 280).power == 0
    follower.crack_tapped(290)
    assert follower.drop_in(290) == pytest.approx(72)
    assert all(sample(follower, t).power == 0 for t in range(290, 300))


def test_late_tap_does_not_repeat_a_power_move_already_played() -> None:
    follower = approaching(a_plan(power_after=(Move(0, 20), Move(10, 5), Move(13, 10), Move(22, 0))))
    sample(follower, 260)
    assert sample(follower, 270).power == 5
    assert sample(follower, 273).power == 10
    follower.crack_tapped(275)
    assert all(sample(follower, t).power == 10 for t in range(275, 297))
    assert sample(follower, 297).power == 0


def test_tap_after_25_s_is_ignored() -> None:
    follower = approaching()
    sample(follower, 270)
    follower.crack_tapped(295.1)
    assert follower.crack == Crack(270, False)


def test_second_tap_is_ignored() -> None:
    follower = approaching()
    sample(follower, 270)
    follower.crack_tapped(295)
    follower.crack_tapped(296)
    assert follower.crack == Crack(295, True)


@pytest.mark.parametrize(('tap', 'development', 'marked_at'), [(276, 72, 276), (None, 72, 295), (None, 10, 280)])
def test_mark_is_given_once(tap: int | None, development: int, marked_at: int) -> None:
    follower = approaching(a_plan(development_s=development))
    marks = []
    for t in range(270, 310):
        if tap == t:
            follower.crack_tapped(t)
        mark = sample(follower, t).mark_crack
        if mark is not None:
            marks.append((t, mark))
    assert marks == [(marked_at, Crack(tap or 270, tap is not None))]


def test_temperature_can_come_first() -> None:
    follower = approaching(a_plan(max_drop_bt_c=202.4))
    for t in range(256, 283):
        sample(follower, t, 190 + (t - 270) * 0.2)
    assert follower.drop_in(282) == pytest.approx(50, abs=1)
    assert follower.total_s == pytest.approx(332, abs=1)
    assert sample(follower, 332, 202.4).drop_now
    assert sample(follower, 334, 200).drop_now
    assert follower.drop_in(334) == pytest.approx(-2)


def test_drop_now_after_a_gap() -> None:
    follower = approaching()
    sample(follower, 270)
    assert not sample(follower, 335, 195).drop_now
    assert sample(follower, 350, None).drop_now
    assert follower.drop_in(350) == pytest.approx(-8)


def test_tap_cannot_retract_drop_now() -> None:
    follower = approaching(a_plan(development_s=10))
    sample(follower, 270)
    assert sample(follower, 280).drop_now
    follower.crack_tapped(285)
    assert sample(follower, 285).drop_now
    assert follower.drop_in(285) == pytest.approx(-5)


def test_whole_roast_on_the_pretend_roaster() -> None:
    plan = base_plan()
    first = roast(plan, PretendRoaster(et0=249.3), Follower(plan))
    run = roast(plan, PretendRoaster(et0=249.3), Follower(plan), tap_at=first.crack_s)
    assert run.drop_s - run.crack_s == pytest.approx(72, abs=1)


def test_prediction_cut_is_not_a_correction() -> None:
    plan = base_plan()
    follower = Follower(plan, corrections=False)
    sample(follower, 30, 109)
    assert sample(follower, 364, 189.68).power == 35
    want = sample(follower, 365, 190.11)
    assert follower.crack == Crack(365, False)
    assert want.power == 18
    assert want.correction == 0


@pytest.mark.parametrize('tapped', [True, False])
def test_the_end_of_a_downward_correction_adds_no_heat(tapped: bool) -> None:
    # the plan cuts 8 s after the crack; this roast runs 6 °C hot and cracks early
    plan = a_plan(power_after=(Move(8, 0),))
    follower = Follower(plan)
    t = 0
    before = sample(follower, t, plan.bt_at(t) + 6)
    while t < 60 or plan.bt_at(t + 1) + 6 < 190:
        t += 1
        before = sample(follower, t, plan.bt_at(t) + 6)
    t += 1
    assert before.correction < 0
    assert before.power < plan.power_at(t)
    if tapped:
        follower.crack_tapped(t)
    assert sample(follower, t).power <= before.power
    assert sample(follower, t + 7).power <= before.power
    assert sample(follower, t + 10).power == 0


def test_the_end_of_an_upward_correction_takes_it_away() -> None:
    plan = a_plan(power_after=(Move(8, 0),))
    follower = Follower(plan)
    before = sample(follower, 0, plan.bt_at(0) - 5)
    for t in range(1, 262):
        before = sample(follower, t, plan.bt_at(t) - 5)
    assert before.correction > 0
    follower.crack_tapped(262)
    assert sample(follower, 262, 187).power == 35


def test_ending_a_downward_tuning_step_at_crack_adds_no_heat() -> None:
    plan = a_plan(crack_s=150, power=(Move(0, 35),), power_after=(Move(8, 0),))
    follower = Follower(plan, corrections=False, steps=(PowerStep(130, 160, -10),))
    assert sample(follower, 149, 189).power == 25
    follower.crack_tapped(150)
    assert sample(follower, 150).power == 25
    assert sample(follower, 158).power == 0


def test_the_temperature_limit_is_kept_when_the_readings_stop() -> None:
    follower = approaching(a_plan(max_drop_bt_c=202.4))
    for t in range(256, 323):
        assert not sample(follower, t, 190 + (t - 270) * 0.2).drop_now
    assert not sample(follower, 331, None).drop_now
    assert sample(follower, 333, None).drop_now
    assert follower.drop_in(333) == pytest.approx(-1, abs=0.1)


def test_a_tap_after_the_predicted_crack_was_marked_is_ignored() -> None:
    follower = approaching()
    sample(follower, 270)
    assert sample(follower, 295).mark_crack == Crack(270, False)
    follower.crack_tapped(295)
    assert follower.crack == Crack(270, False)
