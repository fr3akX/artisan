#
# ABOUT
# Tests for the roast guard and warm-up watch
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

import pytest

from artisanlib.roastplan.guard import Alarm, Guard, Verdict, WarmupStep, WarmupWatch

LOADED_AT = 1000.0
TOTAL_S = 343.0
QUIET = Verdict(heat_off=False, alarms=frozenset())


class Watched:
    """A guard that is asked every second. Times are seconds after loading."""

    def __init__(self) -> None:
        self.guard = Guard(TOTAL_S, LOADED_AT)
        self.t = 0
        self.follower_alive = True
        self.connected = True
        self.bt: float | None = 150.0
        self.bt_age_s: float | None = 0.5

    def until(self, t: int) -> Verdict:
        verdict = QUIET
        while self.t < t:
            self.t += 1
            if self.follower_alive:
                self.guard.follower_alive(LOADED_AT + self.t)
            verdict = self.guard.check(
                LOADED_AT + self.t, bt=self.bt, bt_age_s=self.bt_age_s, connected=self.connected
            )
        return verdict

    def next(self) -> Verdict:
        return self.until(self.t + 1)

    def call_drop(self) -> None:
        self.guard.drop_called(LOADED_AT + self.t)


def alarms(*which: Alarm) -> frozenset[Alarm]:
    return frozenset(which)


# The guard: beans too hot


def test_nothing_happens_in_a_good_roast() -> None:
    roast = Watched()
    assert all(roast.next() == QUIET for _ in range(343))
    roast.call_drop()
    assert all(roast.next() == QUIET for _ in range(29))


def test_beans_too_hot_cut_the_heat() -> None:
    roast = Watched()
    roast.until(200)
    roast.bt = 214.9
    assert roast.next() == QUIET
    roast.bt = 215.0
    assert roast.next() == Verdict(True, alarms(Alarm.TOO_HOT))


def test_heat_off_stays_when_the_beans_cool() -> None:
    roast = Watched()
    roast.bt = 216.0
    roast.next()
    roast.bt = 190.0
    assert roast.next() == Verdict(True, frozenset())


# The guard: nobody drops


def test_late_drop_cuts_the_heat_30_s_after_drop_now() -> None:
    roast = Watched()
    roast.until(343)
    roast.call_drop()
    assert roast.until(372) == QUIET
    assert roast.until(373) == Verdict(True, alarms(Alarm.LATE_DROP))


def test_only_the_first_drop_now_counts() -> None:
    roast = Watched()
    roast.until(343)
    roast.call_drop()
    roast.until(360)
    roast.call_drop()
    assert roast.until(373).heat_off


# The guard: the follower


def test_a_silent_follower_is_noticed_after_5_s_and_leaves_the_heat() -> None:
    roast = Watched()
    roast.until(100)
    roast.follower_alive = False
    assert roast.until(104) == QUIET
    assert roast.until(105) == Verdict(False, alarms(Alarm.FOLLOWER_FAILED))


def test_a_follower_that_returns_ends_its_alarm() -> None:
    roast = Watched()
    roast.follower_alive = False
    roast.until(10)
    roast.follower_alive = True
    assert roast.next() == QUIET


def test_without_the_follower_the_heat_goes_off_60_s_after_the_plans_end() -> None:
    roast = Watched()
    roast.follower_alive = False
    assert roast.until(402) == Verdict(False, alarms(Alarm.FOLLOWER_FAILED))
    assert roast.until(403) == Verdict(True, alarms(Alarm.FOLLOWER_FAILED, Alarm.LATE_DROP))


def test_a_roast_without_first_crack_ends_a_minute_after_the_plan() -> None:
    roast = Watched()
    assert roast.until(372) == QUIET
    assert roast.until(373) == Verdict(False, alarms(Alarm.OVERDUE))
    assert roast.until(402) == Verdict(False, alarms(Alarm.OVERDUE))
    assert roast.until(403) == Verdict(True, alarms(Alarm.LATE_DROP))


def test_a_late_first_crack_moves_the_end() -> None:
    roast = Watched()
    assert roast.until(380) == Verdict(False, alarms(Alarm.OVERDUE))
    roast.guard.drop_due(LOADED_AT + 455)
    assert roast.until(455) == QUIET
    roast.call_drop()
    assert roast.until(484) == QUIET
    assert roast.until(485) == Verdict(True, alarms(Alarm.LATE_DROP))


def test_the_owner_still_gets_the_warning_without_a_heat_cut() -> None:
    roast = Watched()
    roast.until(100)
    roast.guard.owner_took_over()
    assert roast.until(373) == Verdict(False, alarms(Alarm.OVERDUE))
    assert roast.until(403) == Verdict(False, alarms(Alarm.LATE_DROP))


def test_a_drop_called_before_the_follower_failed_still_counts() -> None:
    roast = Watched()
    roast.until(320)
    roast.call_drop()
    roast.follower_alive = False
    assert not roast.until(349).heat_off
    assert roast.until(350) == Verdict(True, alarms(Alarm.FOLLOWER_FAILED, Alarm.LATE_DROP))


def test_a_late_drop_that_was_called_keeps_its_30_s_without_the_follower() -> None:
    roast = Watched()
    roast.until(395)
    roast.call_drop()
    roast.follower_alive = False
    assert roast.until(424) == Verdict(False, alarms(Alarm.FOLLOWER_FAILED))
    assert roast.until(425) == Verdict(True, alarms(Alarm.FOLLOWER_FAILED, Alarm.LATE_DROP))


def test_guard_works_without_the_follower() -> None:
    roast = Watched()
    roast.follower_alive = False
    roast.until(200)
    roast.bt = 215.0
    assert roast.next().heat_off


# The guard: no reading


def test_an_old_reading_is_told_after_5_s_and_cuts_the_heat_after_15_s() -> None:
    guard = Guard(TOTAL_S, LOADED_AT)
    found = {}
    for age in (4, 5, 14, 15):
        now = LOADED_AT + 100 + age
        guard.follower_alive(now)
        found[age] = guard.check(now, bt=150.0, bt_age_s=float(age), connected=True)
    assert found == {
        4: QUIET,
        5: Verdict(False, alarms(Alarm.NO_READING)),
        14: Verdict(False, alarms(Alarm.NO_READING)),
        15: Verdict(True, alarms(Alarm.NO_READING)),
    }


@pytest.mark.parametrize(
    ('bt', 'bt_age_s'),
    [(None, None), (None, 0.5), (150.0, None), (float('nan'), 0.5), (150.0, float('nan')), (150.0, -1.0)],
)
def test_a_missing_reading_counts_from_the_last_good_one(bt: float | None, bt_age_s: float | None) -> None:
    roast = Watched()
    roast.bt_age_s = 0.0
    roast.until(100)
    roast.bt, roast.bt_age_s = bt, bt_age_s
    assert roast.until(104) == QUIET
    assert roast.until(105) == Verdict(False, alarms(Alarm.NO_READING))
    assert roast.until(114) == Verdict(False, alarms(Alarm.NO_READING))
    assert roast.until(115) == Verdict(True, alarms(Alarm.NO_READING))


def test_no_reading_at_all_counts_from_loading() -> None:
    roast = Watched()
    roast.bt = roast.bt_age_s = None
    assert roast.until(4) == QUIET
    assert roast.until(5).alarms == {Alarm.NO_READING}
    assert roast.until(15).heat_off


# The guard: the connection


def test_a_lost_connection_is_told_after_5_s_and_leaves_the_heat() -> None:
    roast = Watched()
    roast.until(100)
    roast.connected = False
    roast.bt = roast.bt_age_s = None
    assert roast.until(104) == QUIET
    assert roast.until(105) == Verdict(False, alarms(Alarm.CONNECTION_LOST))
    assert roast.until(160) == Verdict(False, alarms(Alarm.CONNECTION_LOST))


def test_reconnect_clears_the_alarm() -> None:
    roast = Watched()
    roast.until(100)
    roast.connected = False
    roast.until(110)
    roast.connected = True
    assert roast.next() == QUIET


def test_a_reconnect_gives_the_roaster_time_for_its_first_reading() -> None:
    # lost for 14 s, which the plan survives; the first reading comes a moment after the connection
    roast = Watched()
    roast.bt_age_s = 0.0
    roast.until(100)
    roast.connected = False
    roast.bt = roast.bt_age_s = None
    roast.until(114)
    roast.connected = True  # seen in second 115
    assert roast.until(119) == QUIET
    assert roast.until(120) == Verdict(False, alarms(Alarm.NO_READING))
    assert roast.until(129) == Verdict(False, alarms(Alarm.NO_READING))
    assert roast.until(130).heat_off


def test_the_limits_hold_while_the_connection_is_lost() -> None:
    roast = Watched()
    roast.until(343)
    roast.call_drop()
    roast.connected = False
    assert roast.until(373) == Verdict(True, alarms(Alarm.CONNECTION_LOST, Alarm.LATE_DROP))


# The guard: the owner


def test_taking_over_silences_only_the_heat_cut() -> None:
    roast = Watched()
    roast.until(343)
    roast.call_drop()
    roast.guard.owner_took_over()
    roast.bt = 216.0
    assert roast.until(400) == Verdict(False, alarms(Alarm.TOO_HOT, Alarm.LATE_DROP))


def test_taking_over_ends_a_heat_cut_that_was_decided() -> None:
    roast = Watched()
    roast.bt = 216.0
    assert roast.next().heat_off
    roast.guard.owner_took_over()
    assert not roast.next().heat_off


def test_resuming_the_plan_gives_the_guard_its_power_back() -> None:
    roast = Watched()
    roast.guard.owner_took_over()
    roast.bt = 216.0
    roast.next()
    roast.guard.plan_resumed()
    assert roast.next() == Verdict(True, alarms(Alarm.TOO_HOT))


def test_a_heat_cut_from_before_does_not_return_with_the_plan() -> None:
    roast = Watched()
    roast.bt = 216.0
    roast.next()
    roast.guard.owner_took_over()
    roast.bt = 190.0
    roast.next()
    roast.guard.plan_resumed()
    assert roast.next() == QUIET


def test_resume_alone_cannot_cancel_a_heat_cut() -> None:
    roast = Watched()
    roast.bt_age_s = None
    assert roast.until(15).heat_off
    roast.bt_age_s = 0.5
    assert roast.next().heat_off
    roast.guard.plan_resumed()
    assert roast.next().heat_off
    roast.guard.owner_took_over()
    roast.guard.plan_resumed()
    assert roast.next() == QUIET


def test_resuming_while_the_cause_is_there_cuts_the_heat_again() -> None:
    roast = Watched()
    roast.until(343)
    roast.call_drop()
    assert roast.until(380).heat_off
    roast.guard.plan_resumed()
    assert roast.next().heat_off


# The warm-up watch

START_BT = 189.0
START_ET = 243.3


class Warming:
    """A warm-up that is asked every second. Times are seconds after 'Roast with plan'."""

    def __init__(self, bt: float | None = START_BT, et: float | None = START_ET) -> None:
        self.watch = WarmupWatch(START_BT, START_ET, 5000.0)
        self.t = 0
        self.bt = bt
        self.et = et

    def until(self, t: int, bt_per_s: float = 0.0) -> WarmupStep:
        step = WarmupStep.WAIT
        while self.t < t:
            self.t += 1
            if self.bt is not None:
                self.bt += bt_per_s
            step = self.watch.check(5000.0 + self.t, self.bt, self.et)
        return step


def test_ready_after_20_s_inside_the_range() -> None:
    warmup = Warming()
    assert warmup.until(20) is WarmupStep.WAIT  # inside since second 1
    assert warmup.until(21) is WarmupStep.READY


@pytest.mark.parametrize(
    ('bt', 'et', 'step'),
    [
        (START_BT + 3.0, START_ET - 6.0, WarmupStep.READY),
        (START_BT - 3.0, START_ET + 6.0, WarmupStep.READY),
        (START_BT + 3.1, START_ET, WarmupStep.WAIT),
        (START_BT - 3.1, START_ET, WarmupStep.WAIT),
        (START_BT, START_ET + 6.1, WarmupStep.WAIT),
        (START_BT, START_ET - 6.1, WarmupStep.WAIT),
        (None, START_ET, WarmupStep.WAIT),
        (START_BT, None, WarmupStep.WAIT),
        (START_BT, float('nan'), WarmupStep.WAIT),
    ],
)
def test_both_temperatures_must_be_in_their_range(bt: float | None, et: float | None, step: WarmupStep) -> None:
    assert Warming(bt, et).until(60) is step


def test_the_ranges_can_be_set() -> None:
    watch = WarmupWatch(START_BT, START_ET, 0.0, bt_range_c=5.0, et_range_c=10.0)
    steps = [watch.check(float(second), START_BT + 5.0, START_ET - 10.0) for second in range(30)]
    assert steps[-1] is WarmupStep.READY


def test_a_moment_outside_starts_the_20_s_again() -> None:
    warmup = Warming()
    warmup.until(15)
    warmup.bt = 193.0
    warmup.until(16)
    warmup.bt = START_BT
    assert warmup.until(36) is WarmupStep.WAIT
    assert warmup.until(37) is WarmupStep.READY


def test_ready_ends_after_20_s_outside() -> None:
    warmup = Warming()
    warmup.until(60)
    warmup.bt = 193.0
    assert warmup.until(80) is WarmupStep.READY  # outside since second 61
    assert warmup.until(81) is WarmupStep.WAIT


def test_stuck_when_the_distance_has_not_shrunk_for_5_minutes() -> None:
    warmup = Warming(bt=START_BT - 8.0)
    assert warmup.until(300) is WarmupStep.WAIT  # first seen in second 1
    assert warmup.until(301) is WarmupStep.STUCK
    assert warmup.watch.off_by == pytest.approx((-8.0, 0.0))


def test_stuck_without_any_reading() -> None:
    warmup = Warming(bt=None)
    assert warmup.until(299) is WarmupStep.WAIT
    assert warmup.until(300) is WarmupStep.STUCK
    assert warmup.watch.off_by is None


def test_getting_closer_ends_stuck() -> None:
    warmup = Warming(bt=START_BT - 8.0)
    warmup.until(310)
    warmup.bt = START_BT - 7.3
    assert warmup.until(311) is WarmupStep.WAIT


def test_a_slow_approach_is_not_stuck() -> None:
    # 0.2 of the bean range is 0.6 °C: this one needs four minutes for it
    warmup = Warming(bt=START_BT - 8.0)
    assert all(warmup.until(t, bt_per_s=0.0025) is WarmupStep.WAIT for t in range(1, 1500))


def test_a_hot_roaster_cooling_to_the_start_is_not_stuck() -> None:
    warmup = Warming(bt=START_BT + 25.0)
    steps = {warmup.until(t, bt_per_s=-0.02) for t in range(1, 1200)}
    assert steps == {WarmupStep.WAIT, WarmupStep.READY}


def test_leaving_the_range_gives_another_5_minutes() -> None:
    warmup = Warming()
    warmup.until(310)
    warmup.bt = START_BT - 5.0
    assert warmup.until(330) is WarmupStep.READY
    assert warmup.until(331) is WarmupStep.WAIT
    assert warmup.until(620) is WarmupStep.WAIT  # a second later the 10 minutes are over


def test_stuck_again_5_minutes_after_leaving_the_range() -> None:
    warmup = Warming()
    warmup.until(100)
    warmup.bt = START_BT - 5.0
    assert warmup.until(121) is WarmupStep.WAIT
    assert warmup.until(420) is WarmupStep.WAIT
    assert warmup.until(421) is WarmupStep.STUCK


def test_nobody_loads_for_10_minutes() -> None:
    warmup = Warming()
    warmup.until(21)
    assert warmup.until(620) is WarmupStep.READY
    assert warmup.until(621) is WarmupStep.NOBODY_LOADED
    assert warmup.until(920) is WarmupStep.NOBODY_LOADED
    assert warmup.until(921) is WarmupStep.GIVE_UP


def test_the_10_minutes_count_from_the_first_time_it_was_ready() -> None:
    warmup = Warming()
    warmup.until(300)
    warmup.bt = 193.0
    warmup.until(400)
    warmup.bt = START_BT
    assert warmup.until(620) is WarmupStep.READY
    assert warmup.until(621) is WarmupStep.NOBODY_LOADED


def test_nobody_loads_within_45_minutes() -> None:
    warmup = Warming(bt=START_BT - 8.0)
    assert warmup.until(2699) is WarmupStep.STUCK
    assert warmup.until(2700) is WarmupStep.NOBODY_LOADED
    assert warmup.until(2999) is WarmupStep.NOBODY_LOADED
    assert warmup.until(3000) is WarmupStep.GIVE_UP


def test_a_late_ready_does_not_move_the_45_minutes() -> None:
    warmup = Warming(bt=START_BT - 8.0)
    warmup.until(2600)
    warmup.bt = START_BT
    assert warmup.until(2699) is WarmupStep.READY
    assert warmup.until(2700) is WarmupStep.NOBODY_LOADED


def test_off_by_is_the_distance_from_the_plans_start() -> None:
    warmup = Warming(bt=191.0, et=240.3)
    assert warmup.watch.off_by is None
    warmup.until(1)
    assert warmup.watch.off_by == pytest.approx((2.0, -3.0))
