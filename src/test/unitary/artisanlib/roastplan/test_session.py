#
# ABOUT
# Planned roast session with a simulated roaster and a hand-driven clock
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

import ast
from dataclasses import replace
from itertools import groupby
from typing import Any, cast
from unittest.mock import patch

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication
import pytest

from artisanlib.roastplan.follower import Follower
from artisanlib.roastplan.guard import Alarm
from artisanlib.roastplan.plan import Plan
from artisanlib.roastplan.session import Mode, PlanSession, Say, Shown, State
from artisanlib.roastserver.live_protocol import RoasterView
from artisanlib.roastserver.live_rules import Do
from artisanlib.santoker_controls import AIR, POWER

from .pretend import PretendRoaster, base_plan


@pytest.fixture(scope='module', autouse=True)
def qapp() -> QApplication:
    return cast(QApplication, QApplication.instance() or QApplication([]))


class Station:
    """The controls echo back through outgoing just like a real slider action."""

    def __init__(self) -> None:
        self.plan = base_plan()
        self.now = 1000.0
        self.model = PretendRoaster()
        self.current = RoasterView(
            monitoring=False, recording=False, samples=0, elapsed_s=None, events=(None,) * 8,
            bt=self.plan.start_bt_c, et=self.plan.start_et_c, bt_ror=None, et_ror=None,
            sliders=(), slider_values=(), warmup_available=True, warmup_on=False, warmup_target_c=170,
            roaster_ready=True, charged=False, unsaved=False, dialog_open=False, remote_control=False,
            display_unit='C',
        )
        self.age: float | None = 0.0
        self.online = True
        self.echo = True
        self.values = {3: 0, 0: 0}
        self.pressed: list[Do | float] = []
        self.moves: list[tuple[int, int]] = []
        self.drops: list[float] = []
        self.recovery: list[bool] = []
        self.records: list[dict[str, Any]] = []
        self.active: list[bool] = []
        self.blockers: list[str] = []
        self.shown: list[Shown] = []
        self.spoken: list[str] = []
        self.spoken_at: list[float] = []
        self.session = PlanSession(self, strength=lambda: (1.5, 10), clock=lambda: self.now)
        self.session.shown.connect(self.shown.append)
        self.session.say.connect(self.announce)

    def announce(self, text: str, _urgent: bool) -> None:
        self.spoken.append(text)
        self.spoken_at.append(self.now)

    def assert_state(self, state: State) -> None:
        assert self.last.state is state

    @property
    def last(self) -> Shown:
        return self.shown[-1]

    def view(self) -> RoasterView:
        return self.current

    def change(self, **fields: Any) -> None:
        self.current = replace(self.current, **fields)

    def mark(self, index: int, elapsed: float | None = None) -> None:
        events = list(self.current.events)
        events[index] = self.current.elapsed_s if elapsed is None else elapsed
        self.change(events=tuple(events), charged=events[0] is not None)

    def press(self, do: Do) -> bool:
        self.pressed.append(do)
        if do is Do.MONITOR_ON:
            self.change(monitoring=True)
        elif do is Do.START:
            self.change(recording=True, samples=0, elapsed_s=None, events=(None,) * 8)
        elif do is Do.FC_START:
            assert self.current.events[2] is None
            self.mark(2, self.session.crack_elapsed_s)
        elif do in (Do.WARMUP_ON, Do.WARMUP_OFF):
            self.change(warmup_on=do is Do.WARMUP_ON)
        else:
            raise AssertionError(do)
        return True

    def set_warmup_target(self, target_c: float) -> bool:
        self.pressed.append(target_c)
        self.change(warmup_target_c=target_c)
        return True

    def set_slider(self, slider: int, value: int) -> None:
        self.moves.append((slider, value))
        self.session.outgoing({3: POWER, 0: AIR}[slider], value)
        if self.echo:
            self.values[slider] = value

    def bt_age_s(self) -> float | None:
        return self.age

    def connected(self) -> bool:
        return self.online

    def reported(self, slider: int) -> int | None:
        return self.values[slider] if self.online else None

    def release_recovery(self) -> None:
        self.recovery.append(False)

    def rearm_recovery(self) -> None:
        self.recovery.append(True)

    def mark_drop_at(self, elapsed_s: float) -> None:
        self.drops.append(elapsed_s)
        self.mark(6, elapsed_s)

    def plan_active(self, active: bool) -> None:
        self.active.append(active)

    def keep_record(self, record: dict[str, object]) -> None:
        self.records.append(record)

    def problems(self, plan: Plan) -> list[str]:
        assert plan == self.plan
        return self.blockers

    def start(self, mode: Mode = Mode.ROAST) -> None:
        assert self.session.start(self.plan, mode) == []

    def advance(self, seconds: int = 1, *, simulate: bool = False) -> None:
        for _ in range(seconds):
            for _ in range(3):
                self.now += 0.25
                self.session.tick()
            self.now += 0.25
            if simulate:
                self.model.step(self.values[3], self.values[0])
                bt, et = self.model.read()
                self.change(bt=bt, et=et)
            if self.current.recording:
                self.change(samples=self.current.samples + 1, elapsed_s=float(self.current.samples))
            self.session.sampled()
            self.session.tick()

    def charge(self) -> None:
        self.mark(0)
        self.change(warmup_on=False)
        self.session.sampled()

    def load(self, mode: Mode = Mode.ROAST) -> None:
        self.start(mode)
        self.advance(28)
        self.assert_state(State.LOAD_NOW)
        self.charge()
        self.assert_state(State.PLAN_ROASTING)

    def finish(self) -> float:
        for _ in range(420):
            self.advance(simulate=True)
            if Say.DROP_NOW.value in self.spoken:
                break
        assert Say.DROP_NOW.value in self.spoken
        # Simulate the short probe rise before it cools in the empty drum.
        self.change(bt=self.model.probe + 2)
        self.advance()
        peak = self.current.elapsed_s
        assert peak is not None
        self.change(bt=self.model.probe - 4)
        self.advance(2)
        self.assert_state(State.DONE)
        return peak


def test_a_whole_roast() -> None:
    station = Station()
    station.load()
    assert station.moves == [(3, 50), (0, 60)]
    (timer,) = station.session.findChildren(QTimer)
    assert timer.interval() == 250 and timer.isActive()
    peak = station.finish()
    assert not timer.isActive()
    assert station.recovery == [False]  # no planned setting can be delivered after DROP
    assert [state for state, _ in groupby(s.state for s in station.shown)] == [
        State.WARMING, State.LOAD_NOW, State.PLAN_ROASTING, State.DONE,
    ]
    assert station.pressed == [Do.MONITOR_ON, station.plan.warmup_target_c, Do.WARMUP_ON, Do.START, Do.FC_START]
    assert station.active == [True, False]
    assert station.spoken.count('Load now') == 1
    assert station.spoken.count('Listen for first crack') == 1
    countdown = [text for text in station.spoken if text.isdecimal() or text == 'Drop now']
    assert countdown == ['20', '10', '5', '4', '3', '2', '1', 'Drop now']
    assert station.drops == pytest.approx([peak], abs=1)
    station.advance(10)
    assert len(station.records) == len(station.drops) == 1
    assert station.records[0]['crack']['predicted_s'] is not None
    charge_s = station.current.events[0]
    assert charge_s is not None
    assert station.current.events[2] == pytest.approx(charge_s + station.records[0]['crack']['predicted_s'])
    assert station.records[0]['crack']['heard_s'] is None
    assert not station.records[0]['loaded_anyway']
    assert station.records[0]['orders'][0] == [0, 'power', 50, 50, 0]
    station.change(recording=False, events=(None,) * 8, charged=False)
    station.start()
    station.assert_state(State.WARMING)


def test_moving_a_slider_takes_over() -> None:
    station = Station()
    station.load()
    station.session.outgoing(POWER, 42)
    station.assert_state(State.YOU_ROASTING)
    assert station.recovery == [False]
    assert station.spoken[-1] == 'You are roasting'
    station.session.stop()
    assert station.records[0]['taken_over']


def test_nothing_is_sent_after_that() -> None:
    station = Station()
    station.load()
    station.session.outgoing(AIR, 90)
    station.advance(320, simulate=True)
    station.change(bt=216)
    station.advance()
    station.assert_state(State.YOU_ROASTING)
    assert Alarm.TOO_HOT in station.last.alarms
    assert 'Drop now' in station.spoken
    assert station.moves == [(3, 50), (0, 60)]


@pytest.mark.parametrize('lost_twice', [False, True])
def test_an_order_that_got_lost_is_sent_once_more(lost_twice: bool) -> None:
    station = Station()
    station.load()
    station.advance(seconds_to_the_first_power_step() - 1, simulate=True)
    station.spoken.clear()
    station.echo = False
    sent = len(station.moves)
    station.advance(simulate=True)
    order = station.moves[-1]
    station.echo = lost_twice is False
    station.advance(3, simulate=True)
    assert station.moves[sent:].count(order) == 2
    station.assert_state(State.PLAN_ROASTING)
    station.advance(5, simulate=True)
    assert (Say.YOURS.value in station.spoken) is lost_twice
    station.assert_state(State.YOU_ROASTING if lost_twice else State.PLAN_ROASTING)
    if not lost_twice:
        assert station.values[order[0]] == order[1]


def test_one_lost_order_after_resume_does_not_disarm_the_guard() -> None:
    station = Station()
    station.load()
    station.session.outgoing(POWER, 40)
    station.values[3] = 40
    station.moves.clear()
    station.echo = False
    station.session.resume()
    station.echo = True
    station.advance(5)
    station.assert_state(State.PLAN_ROASTING)
    assert station.moves == [(3, 50), (0, 60), (3, 50)]
    station.change(bt=215)
    station.advance()
    assert station.moves[-2:] == [(3, 0), (0, 100)]


def test_a_power_step_lost_during_nine_seconds_of_silence() -> None:
    station = Station()
    station.load()
    station.advance(seconds_to_the_first_power_step() - 3, simulate=True)
    station.moves.clear()
    with patch.object(station, 'reported', return_value=None):
        for age in range(1, 10):
            station.age = age
            station.echo = age != 3  # only the power step vanishes
            station.advance(simulate=True)
    assert Alarm.NO_READING in station.last.alarms
    assert station.moves == [(3, 60), (0, 70)]
    assert station.values[3] == 50
    station.age = 0
    station.advance(3, simulate=True)
    assert station.values[3] == 50  # less than three seconds of fresh reports
    station.advance(4, simulate=True)
    station.assert_state(State.PLAN_ROASTING)
    assert station.values[3] == 60
    assert station.moves == [(3, 60), (0, 70), (3, 60)]
    assert not station.recovery


@pytest.mark.parametrize('takeover', [False, True])
def test_a_due_retry_cannot_override_the_guard_or_the_owner(takeover: bool) -> None:
    station = Station()
    station.values = {3: 40, 0: 60}
    station.echo = False
    station.load()
    station.session.tick()  # still 40
    station.advance(2)
    station.moves.clear()
    station.now += 1
    station.change(bt=215)
    if takeover:
        station.session.outgoing(AIR, 80)
    station.session.tick()
    assert Alarm.TOO_HOT in station.last.alarms
    station.assert_state(State.YOU_ROASTING if takeover else State.NOBODY)
    assert station.moves == ([] if takeover else [(3, 0), (0, 100)])


def test_a_failed_retry_cannot_hide_a_later_manual_command() -> None:
    station = Station()
    station.values = {3: 40, 0: 60}
    station.echo = False
    station.load()
    station.session.tick()
    station.advance(2)
    station.now += 1
    with patch.object(station, 'set_slider', side_effect=OSError('retry failed')):
        station.session.tick()
    station.assert_state(State.NOBODY)
    station.session.outgoing(POWER, 50)  # same value as the failed retry
    station.assert_state(State.YOU_ROASTING)
    station.change(bt=215)
    station.advance()
    assert station.moves == [(3, 50), (0, 60)]


def test_a_turn_at_the_roaster_takes_over_after_three_seconds() -> None:
    station = Station()
    station.load()
    station.values[0] = 90
    station.advance(3)
    station.assert_state(State.PLAN_ROASTING)
    station.advance()
    station.assert_state(State.YOU_ROASTING)


def seconds_to_the_first_power_step() -> int:
    station = Station()
    station.load()
    for second in range(1, 200):
        station.advance(simulate=True)
        if [value for slider, value in station.moves if slider == 3][1:]:
            return second
    raise AssertionError('the plan never moved the power')


@pytest.mark.parametrize('before_s', [1, 2, 3])
def test_a_step_of_the_plan_does_not_undo_a_turn_at_the_roaster(before_s: int) -> None:
    station = Station()
    step_s = seconds_to_the_first_power_step()
    station.load()
    station.advance(step_s - before_s, simulate=True)
    moves = list(station.moves)
    station.values[3] = 20
    station.advance(4, simulate=True)
    assert [move for move in station.moves[len(moves):] if move[0] == 3] == []
    assert station.values[3] == 20
    station.assert_state(State.YOU_ROASTING)


def test_a_step_waits_for_a_slow_report_and_is_then_sent() -> None:
    station = Station()
    step_s = seconds_to_the_first_power_step()
    station.load()
    station.advance(step_s - 1, simulate=True)
    old = station.values[3]
    station.values[3] = old + 5  # an old value still on its way back
    station.advance(1, simulate=True)
    assert len([move for move in station.moves if move[0] == 3]) == 1
    station.values[3] = old
    station.advance(1, simulate=True)
    assert len([move for move in station.moves if move[0] == 3]) == 2
    station.assert_state(State.PLAN_ROASTING)


def test_the_alarm_is_heard_before_a_send_that_hangs() -> None:
    station = Station()
    station.load()
    station.advance(60, simulate=True)
    station.spoken.clear()
    station.change(bt=216)
    heard: list[list[str]] = []

    def stuck(_slider: int, _value: int) -> None:
        heard.append(list(station.spoken))
        station.now += 5
        raise TimeoutError

    with patch.object(station, 'set_slider', side_effect=stuck):
        station.session.tick()
    assert 'Too hot. Turn the heat off.' in heard[0]


def test_a_roast_that_never_reaches_first_crack_has_an_end() -> None:
    station = Station()
    station.load()
    end_s = int(station.plan.total_s)
    for t in range(1, end_s + 59):
        station.change(bt=min(187.0, station.plan.bt_at(t)))
        station.advance()
    assert Say.OVERDUE.value in station.spoken
    station.assert_state(State.PLAN_ROASTING)
    station.advance(4)
    station.assert_state(State.NOBODY)
    assert station.values == {3: 0, 0: 100}
    assert Alarm.LATE_DROP in station.last.alarms


def test_resume_cannot_send_heat_after_the_guard_deadline() -> None:
    station = Station()
    station.load()
    station.session.outgoing(POWER, 42)
    for t in range(1, int(station.plan.total_s) + 62):
        station.change(bt=min(187.0, station.plan.bt_at(t)))
        station.advance()
    station.moves.clear()
    station.session.resume()
    assert station.moves == []
    station.assert_state(State.YOU_ROASTING)
    assert 'First crack is overdue.' in station.spoken
    assert Say.OVERDUE.value not in station.spoken
    assert Alarm.LATE_DROP in station.last.alarms
    assert not station.last.can_resume


def test_a_late_first_crack_keeps_its_whole_development() -> None:
    station = Station()
    station.load()
    end_s = int(station.plan.total_s)
    for t in range(1, end_s + 45):
        station.change(bt=min(187.0, station.plan.bt_at(t)))
        station.advance()
    assert Alarm.OVERDUE in station.last.alarms
    station.session.crack_pressed()
    station.advance(station.plan.development_s - 3)
    assert not station.last.alarms
    station.assert_state(State.PLAN_ROASTING)
    station.advance(5)
    assert station.spoken[-1] == 'Drop now'
    station.advance(20)
    station.assert_state(State.PLAN_ROASTING)


def test_a_drop_by_mistake_that_is_taken_back_is_not_silent() -> None:
    station = Station()
    station.load()
    station.advance(150, simulate=True)
    station.mark(6)
    station.advance(3)
    station.assert_state(State.DONE)
    station.spoken.clear()
    events = list(station.current.events)
    events[6] = None
    station.change(events=tuple(events))
    station.advance()
    assert station.spoken == ['Take over']
    station.assert_state(State.IDLE)
    assert 'plan has ended' in station.last.note
    station.advance(30)
    assert station.spoken == ['Take over']


def test_a_roast_by_hand_after_a_plan_is_not_a_drop_taken_back() -> None:
    station = Station()
    station.load()
    station.finish()
    station.spoken.clear()
    # RESET and START while nothing was sampled, then another roast by hand
    station.change(samples=0, elapsed_s=None, events=(None,) * 8, bt=190)
    station.advance(5)
    station.mark(0)
    station.advance(400)
    station.assert_state(State.DONE)
    assert station.spoken == []


def test_the_guard_does_not_wait_for_a_report() -> None:
    station = Station()
    station.load()
    station.echo = False
    station.values[3] = 90
    station.change(bt=216)
    station.advance()
    assert (3, 0) in station.moves


def test_resume() -> None:
    station = Station()
    station.load()
    station.session.outgoing(POWER, 42)
    station.age = 6
    station.session.resume()
    station.assert_state(State.YOU_ROASTING)
    station.age = 0
    station.session.resume()
    station.assert_state(State.PLAN_ROASTING)
    assert station.recovery == [False, True]
    assert station.moves[-2:] == [(3, 50), (0, 60)]


def test_short_loss_goes_on() -> None:
    station = Station()
    station.load()
    station.online = False
    station.advance(12)
    assert Say.LOST.value in station.spoken
    station.online = True
    station.advance(4)
    station.assert_state(State.PLAN_ROASTING)
    assert station.recovery == []
    assert (3, 60) in station.moves


def test_long_loss_hands_over() -> None:
    station = Station()
    station.load()
    station.advance(220, simulate=True)
    station.session.crack_pressed()
    station.online = False
    station.advance(16)
    station.assert_state(State.NOBODY)
    assert station.recovery == [False]
    prior = list(station.moves)
    station.values[3] = 40
    station.online = True
    station.advance(85)
    assert station.moves == prior
    station.assert_state(State.NOBODY)
    station.advance()
    assert station.moves[-2:] == [(3, 0), (0, 100)]
    assert Alarm.LATE_DROP in station.last.alarms


def test_slider_after_a_long_loss_disarms_the_guard() -> None:
    station = Station()
    station.load()
    station.online = False
    station.advance(16)
    station.session.outgoing(AIR, 90)
    station.online = True
    before = list(station.moves)
    station.change(bt=216)
    station.advance()
    station.assert_state(State.YOU_ROASTING)
    assert station.moves == before


def test_follower_error_hands_over() -> None:
    station = Station()
    station.load()
    with patch.object(Follower, 'sample', side_effect=ValueError('bad reading')):
        station.advance()
    station.assert_state(State.NOBODY)
    assert station.recovery == [False]
    assert 'Take over' in station.spoken
    station.change(bt=215)
    station.advance()
    assert station.moves[-2:] == [(3, 0), (0, 100)]


def test_heat_off_is_repeated_until_reported() -> None:
    station = Station()
    station.load()
    station.echo = False
    station.change(bt=215)
    station.session.tick()
    assert station.moves[-2:] == [(3, 0), (0, 100)]
    station.assert_state(State.NOBODY)
    station.advance()
    assert len(station.moves) == 4
    station.advance()
    assert len(station.moves) == 6
    station.values[3] = 1
    station.advance(6)
    assert len(station.moves) == 6
    station.change(bt=180)
    station.session.resume()
    station.assert_state(State.NOBODY)
    assert station.records == []


def test_no_reading_cuts_the_heat_even_without_samples() -> None:
    station = Station()
    station.load()
    for age in range(1, 16):
        station.now += 1
        station.age = float(age)
        station.session.tick()
    assert Say.NO_READING.value in station.spoken
    assert station.moves[-2:] == [(3, 0), (0, 100)]
    station.session.stop()
    assert any(event[2] for event in station.records[0]['guard'])


def test_stuck_warm_up_can_be_loaded_anyway() -> None:
    station = Station()
    station.change(bt=station.plan.start_bt_c - 8)
    station.start()
    station.advance(310)
    station.assert_state(State.LOAD_NOW)
    assert '8 °C' in station.last.note
    assert 'Load now' not in station.spoken
    station.charge()
    station.assert_state(State.PLAN_ROASTING)
    station.session.stop()
    assert station.records[0]['loaded_anyway']


def test_nobody_loads() -> None:
    station = Station()
    station.start()
    station.advance(930)
    assert 'Nobody has loaded' in station.spoken
    station.assert_state(State.IDLE)
    assert station.pressed[-1] is Do.WARMUP_OFF
    assert station.active[-1] is False


def test_nobody_loads_while_the_connection_is_gone() -> None:
    station = Station()
    station.start()
    station.advance(890)
    station.assert_state(State.LOAD_NOW)
    station.online = False
    station.change(roaster_ready=False)
    station.advance(60)
    station.spoken.clear()
    station.advance(60)
    # Warm-up cannot be ended now, so the alarm must not end either.
    assert station.session.active
    assert station.pressed.count(Do.WARMUP_OFF) == 1  # cancel automatic warm-up restoration now
    assert station.spoken.count('Nobody has loaded') >= 10
    assert 'Warm-up may still be on' in station.last.note
    station.online = True
    station.change(roaster_ready=True)
    station.advance()
    station.assert_state(State.IDLE)
    assert station.pressed[-1] is Do.WARMUP_OFF


def test_warmup_expires_before_the_first_frame_after_a_busy_window() -> None:
    station = Station()
    station.start()
    station.advance(900)
    station.session.connection_changed(False, station.now)
    station.now += 60
    station.session.connection_changed(True, station.now)
    # This notification runs before the first frame can restore warm-up.
    assert station.pressed[-1] is Do.WARMUP_OFF
    assert not station.current.warmup_on
    station.advance()
    station.assert_state(State.IDLE)


def test_nobody_loaded_alarm_continues_if_off_cannot_be_sent_on_a_live_link() -> None:
    station = Station()
    station.start()
    station.advance(900)
    with patch.object(station, 'press', return_value=False):
        station.advance(40)
        station.spoken.clear()
        station.advance(10)
        assert station.session.active
        assert 'Nobody has loaded' in station.spoken
        assert 'Warm-up may still be on' in station.last.note
    station.advance(2)
    station.assert_state(State.IDLE)
    assert station.pressed[-1] is Do.WARMUP_OFF


def test_stopping_says_so_when_warmup_could_not_be_ended() -> None:
    station = Station()
    station.start()
    station.advance(28)
    station.online = False
    with patch.object(station, 'press', return_value=False):
        station.session.stop()
    station.assert_state(State.IDLE)
    assert station.last.note == 'Check the roaster. Warm-up may still be on.'
    assert station.spoken[-1] == 'Take over'


@pytest.mark.parametrize('lost_s', [10, 25, 32, 45, 200])
def test_beans_loaded_during_a_loss_are_noticed_after_it(lost_s: int) -> None:
    station = Station()
    station.start()
    station.advance(28)
    station.assert_state(State.LOAD_NOW)
    station.online = False
    station.change(roaster_ready=False)
    station.advance(lost_s)
    station.online = True
    station.change(bt=110.0, roaster_ready=True)
    station.advance(4)
    station.assert_state(State.NOBODY)
    assert Say.NOT_RECORDED.value in station.spoken


def test_beans_loaded_during_a_loss_before_the_next_window_tick() -> None:
    station = Station()
    station.start()
    station.advance(28)
    station.session.connection_changed(False, station.now)
    station.now += 45
    station.session.connection_changed(True, station.now)
    station.change(bt=110.0)
    station.advance(4)
    station.assert_state(State.NOBODY)
    assert Say.NOT_RECORDED.value in station.spoken


def _after_gap() -> Station:
    station = Station()
    station.start()
    station.advance(28)
    station.online = False
    station.advance(45)
    station.online = True
    return station


@pytest.mark.parametrize(('lost_s', 'state'), [
    (10, State.PLAN_ROASTING), (15, State.PLAN_ROASTING), (16, State.NOBODY), (45, State.NOBODY), (200, State.NOBODY),
])
def test_a_plan_does_not_start_when_the_loading_was_hidden(lost_s: int, state: State) -> None:
    station = Station()
    station.start()
    station.advance(28)
    station.online = False
    station.change(roaster_ready=False)
    station.advance(lost_s)
    station.online = True
    station.change(roaster_ready=True)
    station.advance()  # Artisan still shows the reading from before the loss
    station.change(bt=110.0)
    station.advance()
    station.charge()  # Artisan's automatic CHARGE on the first readings
    station.advance()
    station.assert_state(state)
    assert (Say.NOT_RECORDED.value in station.spoken) is (state is State.NOBODY)
    assert bool(station.moves) is (state is State.PLAN_ROASTING)
    if state is State.NOBODY:
        assert not station.last.can_resume  # the plan would run behind the beans
        assert station.recovery == [False]
        station.session.resume()
        station.assert_state(State.NOBODY)
        assert not station.moves
        station.change(bt=216)
        station.advance()
        assert Alarm.TOO_HOT in station.last.alarms
        assert station.moves == [(3, 0), (0, 100)]


@pytest.mark.parametrize(('lost_s', 'state'), [(15, State.PLAN_ROASTING), (15.1, State.NOBODY)])
def test_loading_uses_the_link_times_even_when_the_window_was_busy(lost_s: float, state: State) -> None:
    station = Station()
    station.start()
    station.advance(28)
    lost = station.now
    station.now += 30
    station.session.connection_changed(False, lost)
    station.session.connection_changed(True, lost + lost_s)
    station.change(bt=110.0)
    station.charge()
    station.assert_state(state)
    assert bool(station.moves) is (state is State.PLAN_ROASTING)


@pytest.mark.parametrize(('lost_s', 'state'), [(15, State.PLAN_ROASTING), (16, State.NOBODY), (45, State.NOBODY)])
def test_only_the_bean_reports_stopped_before_loading(lost_s: int, state: State) -> None:
    station = Station()
    station.start()
    station.advance(28)
    for age in range(1, lost_s + 1):
        station.now += 1
        station.age = age
        station.session.tick()
    station.age = 0
    station.change(bt=110.0)
    station.charge()
    station.assert_state(state)
    assert bool(station.moves) is (state is State.PLAN_ROASTING)


def test_charge_after_the_first_frame_but_before_the_first_bean_report() -> None:
    station = _after_gap()
    station.age = None
    station.charge()
    assert not station.moves
    station.age = 0
    station.change(bt=110.0)
    station.advance()
    station.assert_state(State.NOBODY)
    assert Say.NOT_RECORDED.value in station.spoken
    assert not station.moves


def test_the_first_frame_might_report_only_the_environment() -> None:
    station = Station()
    station.start()
    station.advance(28)
    station.online = False
    station.session.connection_changed(False, station.now)
    station.advance(12)
    station.online = True
    station.age = None
    station.session.connection_changed(True, station.now)
    station.advance(6)
    station.age = 0
    station.change(bt=110.0)
    station.charge()
    station.assert_state(State.NOBODY)
    assert not station.moves


def test_charge_during_the_loss_is_a_known_time() -> None:
    station = Station()
    station.start()
    station.advance(28)
    station.online = False
    station.advance(45)
    station.charge()  # the owner marked loading while no reading could have triggered automatic CHARGE
    station.advance(2)
    assert not station.moves
    station.online = True
    station.change(bt=110.0)
    station.advance()
    station.assert_state(State.PLAN_ROASTING)
    assert station.moves
    assert Say.NOT_RECORDED.value not in station.spoken


def test_hidden_loading_turns_warmup_off_without_waiting_for_more_reports() -> None:
    station = _after_gap()
    station.change(bt=110.0)
    station.mark(0)  # CHARGE latched but no frame yet for Artisan to send OFF
    station.session.sampled()
    station.assert_state(State.NOBODY)
    assert station.pressed[-1] is Do.WARMUP_OFF
    assert not station.moves
    station.session.outgoing(POWER, 28)
    station.change(bt=216)
    station.advance()
    station.assert_state(State.YOU_ROASTING)
    assert Alarm.TOO_HOT in station.last.alarms
    assert not station.last.can_resume
    assert not station.moves


@pytest.mark.parametrize('cooled_c', [1, 9])
def test_loading_after_a_loss_starts_the_plan(cooled_c: int) -> None:
    station = Station()
    station.start()
    station.advance(28)
    station.online = False
    station.change(roaster_ready=False)
    station.advance(60)
    station.online = True
    station.change(bt=station.plan.start_bt_c - cooled_c, roaster_ready=True)
    station.advance(30)
    station.change(bt=station.plan.start_bt_c)
    station.advance(30)
    station.charge()
    station.advance()
    station.assert_state(State.PLAN_ROASTING)
    assert Say.NOT_RECORDED.value not in station.spoken


def test_normal_loading_after_fresh_hot_samples_does_not_need_an_extra_wait() -> None:
    station = _after_gap()
    station.advance(3)
    station.change(bt=station.plan.start_bt_c - 12)
    station.charge()
    station.assert_state(State.PLAN_ROASTING)
    assert station.moves


@pytest.mark.parametrize(('fall', 'state'), [(4.9, State.PLAN_ROASTING), (5.0, State.NOBODY)])
def test_five_degrees_colder_after_a_long_loss_counts_as_a_possible_load(fall: float, state: State) -> None:
    station = _after_gap()
    station.change(bt=station.plan.start_bt_c - fall)
    station.advance(6)
    station.charge()
    station.assert_state(state)


def test_settling_at_the_target_after_overshooting_it_is_safe_to_load() -> None:
    station = Station()
    station.start()
    station.advance(28)
    station.change(bt=station.plan.start_bt_c + 12)
    station.advance(3)
    station.online = False
    station.advance(45)
    station.online = True
    station.change(bt=station.plan.start_bt_c)
    station.advance(25)
    assert station.last.note == Say.LOAD_NOW.value
    station.change(bt=station.plan.start_bt_c - 12)
    station.charge()
    station.assert_state(State.PLAN_ROASTING)
    assert station.moves


def test_a_second_loss_does_not_count_as_hot_readings() -> None:
    station = Station()
    station.start()
    station.advance(28)
    for outage in (45, 7):
        station.online = False
        station.advance(outage)
        station.online = True
        station.advance()  # the previous sample is still on the screen
    station.change(bt=110.0)
    station.charge()
    station.assert_state(State.NOBODY)
    assert not station.moves


def test_hidden_loading_cannot_drive_crack_predictions_or_delay_the_guard() -> None:
    station = _after_gap()
    station.change(bt=110.0)
    station.charge()
    station.pressed.clear()
    # Even on the plan's curve its elapsed time is unknown. The safety limit
    # must cover the beans having gone in at the beginning of the loss.
    for t in range(1, int(station.plan.total_s) + 17):
        station.change(bt=station.plan.bt_at(t))
        station.advance()
    assert not station.pressed
    assert not station.drops
    assert not station.last.crack
    assert station.last.drop_in_s is None
    assert Alarm.LATE_DROP in station.last.alarms
    assert station.moves == [(3, 0), (0, 100)]


def test_a_real_first_crack_after_a_hidden_loading_times_the_drop() -> None:
    station = _after_gap()
    station.change(bt=110.0)
    station.charge()
    station.advance(180)
    station.change(bt=190.0)
    station.mark(2)
    station.session.sampled()
    assert station.last.crack is not None and station.last.crack.heard
    assert station.last.drop_in_s == pytest.approx(station.plan.development_s)
    assert station.last.planned_bt is None
    assert Do.FC_START not in station.pressed
    assert not station.last.can_resume
    station.advance(station.plan.development_s + 29)
    assert Say.DROP_NOW.value in station.spoken
    assert not station.moves
    station.advance()
    assert Alarm.LATE_DROP in station.last.alarms
    assert station.moves == [(3, 0), (0, 100)]


def test_charge_on_the_first_reading_after_a_loss() -> None:
    station = Station()
    station.start()
    station.advance(28)
    station.online = False
    station.change(roaster_ready=False)
    station.advance(45)
    station.online = True
    station.change(bt=110.0, roaster_ready=True)
    station.charge()  # before the session has seen any reading
    station.assert_state(State.NOBODY)
    assert not station.moves


def test_a_loss_without_beans_is_not_taken_for_loading() -> None:
    station = Station()
    station.start()
    station.advance(28)
    station.online = False
    station.change(roaster_ready=False)
    station.advance(60)
    station.online = True
    station.change(bt=station.plan.start_bt_c - 8, roaster_ready=True)
    station.advance(40)
    station.assert_state(State.LOAD_NOW)


def test_beans_in_but_not_recorded() -> None:
    station = Station()
    station.start()
    station.advance(27)
    station.change(bt=station.plan.start_bt_c - 25)
    station.advance(2)
    for _ in range(10):
        station.session.sampled()
    station.assert_state(State.LOAD_NOW)
    station.advance()
    station.assert_state(State.NOBODY)
    assert Say.NOT_RECORDED.value in station.spoken
    assert not station.moves
    station.advance()
    station.charge()
    station.assert_state(State.NOBODY)
    assert not station.moves


def test_window_hangs_across_the_drop() -> None:
    station = Station()
    station.load()
    station.advance(220, simulate=True)
    station.session.crack_pressed()
    station.advance(64)
    station.spoken.clear()
    station.now += 14
    station.session.tick()
    assert station.spoken[0] == 'Drop now'
    assert not any(text.isdecimal() for text in station.spoken)
    station.now += 3
    station.session.tick()
    assert station.spoken.count('Drop now') == 2


def test_reset_ends_the_plan() -> None:
    station = Station()
    station.load()
    station.change(recording=False, samples=0, elapsed_s=None, events=(None,) * 8, charged=False)
    station.advance()
    station.assert_state(State.IDLE)
    assert len(station.records) == 1
    station.change(bt=216)
    station.advance(60)
    assert len(station.moves) == 2


def test_second_start_is_refused() -> None:
    station = Station()
    station.load()
    before = list(station.pressed)
    assert len(station.session.start(station.plan, Mode.ROAST)) == 1
    assert station.pressed == before
    station.assert_state(State.PLAN_ROASTING)


def test_watch_only_sends_nothing() -> None:
    station = Station()
    station.start(Mode.WATCH_ONLY)
    station.change(recording=True, monitoring=True)
    station.advance(7)
    station.charge()
    station.advance(230, simulate=True)
    station.session.crack_pressed()
    assert station.last.crack is not None and station.last.crack.heard
    station.advance(70, simulate=True)
    station.change(bt=216)
    station.advance()
    station.mark(6)
    station.advance()
    station.assert_state(State.DONE)
    assert not station.pressed and not station.moves and not station.drops
    assert not station.recovery
    assert station.records[0]['watched']
    assert station.records[0]['orders'] == []
    assert True not in station.active  # Artisan itself behaves as without a plan


@pytest.mark.parametrize(('mode', 'at_85', 'at_135'), [(Mode.TUNING_1, 70, 45), (Mode.TUNING_2, 50, 65)])
def test_tuning_batches_step_and_do_not_correct(mode: Mode, at_85: int, at_135: int) -> None:
    station = Station()
    station.load(mode)
    station.advance(85)
    assert station.last.power == at_85
    assert station.last.correction == 0
    station.advance(50)
    assert station.last.power == at_135
    assert station.last.correction == 0


def test_record_is_plain_data() -> None:
    station = Station()
    station.load()
    station.finish()
    record = station.records[0]
    assert ast.literal_eval(repr(record)) == record
    assert len(list(ast.walk(ast.parse(repr(record), mode='eval')))) < 5000
    assert record['version'] == record['plan']['version'] == 1
    assert record['mode'] == 'ROAST'
    assert [row[1] for row in record['states']] == ['WARMING', 'LOAD_NOW', 'PLAN_ROASTING', 'DONE']
    assert record['states'][2][0] == 0


def test_phone_tap_is_not_toggled_off() -> None:
    station = Station()
    station.load()
    station.advance(260, simulate=True)
    station.mark(2)
    station.advance()
    assert station.last.crack is not None and station.last.crack.heard
    assert Do.FC_START not in station.pressed
    station.session.stop()
    assert station.records[0]['crack']['heard_s'] == pytest.approx(260)


def test_manual_drop_is_not_toggled_off() -> None:
    station = Station()
    station.load()
    station.mark(6)
    station.change(bt=215)
    station.session.tick()
    station.assert_state(State.DONE)
    assert not station.drops
    assert len(station.moves) == 2


def test_preflight_returns_problems_without_commands() -> None:
    station = Station()
    station.blockers = ['Busy.']
    assert station.session.start(station.plan, Mode.ROAST) == station.blockers
    assert not station.active and not station.pressed


def test_no_answer_stops_after_a_minute() -> None:
    station = Station()
    station.change(roaster_ready=False)
    station.start()
    station.advance(59)
    station.assert_state(State.WARMING)
    station.advance()
    station.assert_state(State.IDLE)
    assert station.last.note
    assert station.pressed == [Do.MONITOR_ON]


def test_wait_for_six_samples_and_cancel_a_stale_invitation() -> None:
    station = Station()
    station.start()
    station.advance(25)
    station.assert_state(State.LOAD_NOW)
    assert 'Load now' not in station.spoken
    station.advance()
    assert station.spoken[-1] == 'Load now'
    station.change(et=station.plan.start_et_c - 7)
    station.advance(21)
    assert station.spoken[-1] == 'Not yet, wait'
    station.change(et=station.plan.start_et_c)
    station.advance(21)
    assert station.spoken.count('Load now') == 2


def test_tap_moves_the_drop_without_repeating_twenty() -> None:
    station = Station()
    station.plan = replace(station.plan, development_s=30, max_drop_bt_c=210)
    station.load()
    station.advance(302, simulate=True)
    assert '20' in station.spoken
    station.session.crack_pressed()
    assert station.spoken[-1] == Say.DROP_MOVED.value
    assert station.last.drop_in_s == pytest.approx(30)
    assert station.pressed.count(Do.FC_START) == 1
    station.advance(30)
    assert station.spoken.count('20') == station.spoken.count('Drop now') == 1
    station.session.stop()
    assert station.records[0]['crack']['predicted_s'] is not None
    assert station.records[0]['crack']['heard_s'] == pytest.approx(302)


def test_failed_follower_cannot_disable_the_guard() -> None:
    station = Station()
    station.load()
    with patch.object(Follower, 'sample', side_effect=ValueError('bad reading')) as follow:
        station.advance()
        follow.assert_called_once()
        station.now += station.plan.total_s + 60
        station.session.tick()
    station.assert_state(State.NOBODY)
    assert Alarm.LATE_DROP in station.last.alarms
    assert station.moves[-2:] == [(3, 0), (0, 100)]


def test_offline_orders_wait_for_reconnection() -> None:
    station = Station()
    station.load()
    station.online = False
    station.advance(12)
    assert len(station.moves) == 2
    assert station.spoken.count(Say.LOST.value) == 2
    station.online = True
    station.session.tick()
    assert station.moves[-1] == (3, 60)


def test_takeover_during_a_command_stops_the_next_one() -> None:
    station = Station()
    station.start()
    station.advance(28)
    send = station.set_slider

    def send_then_take_over(slider: int, value: int) -> None:
        send(slider, value)
        station.session.outgoing(AIR, 35)

    with patch.object(station, 'set_slider', side_effect=send_then_take_over):
        station.charge()
    station.assert_state(State.YOU_ROASTING)
    assert station.moves == [(3, 50)]


def test_unconfirmed_heat_cut_never_announces_success() -> None:
    station = Station()
    station.load()
    station.echo = False
    station.change(bt=215)
    station.advance(5)
    assert Say.TOO_HOT.value not in station.spoken
    station.values[3] = 0
    station.advance(5)
    assert Say.TOO_HOT.value in station.spoken
    station.session.stop()
    assert len(station.records[0]['guard']) == 1


def test_failed_drop_mark_does_not_end_the_guard() -> None:
    station = Station()
    station.load()
    station.session.crack_pressed()
    station.advance(72)
    station.change(bt=station.plan.start_bt_c - 4)
    with patch.object(station, 'mark_drop_at') as mark:
        station.advance(4)
        mark.assert_called_once()
        assert not station.records
        station.change(bt=216)
        station.session.tick()
        assert station.moves[-2:] == [(3, 0), (0, 100)]


def test_off_during_warmup_ends_all_commands() -> None:
    station = Station()
    station.start()
    station.change(monitoring=False)
    before = list(station.pressed)
    station.advance(10)
    station.assert_state(State.IDLE)
    assert station.pressed == before


def test_resume_then_stop_releases_recovery() -> None:
    station = Station()
    station.load()
    station.session.outgoing(AIR, 25)
    station.session.resume()
    station.session.stop()
    assert station.recovery == [False, True, False]


def test_unreadable_view_cannot_silence_the_timer() -> None:
    station = Station()
    station.load()
    with patch.object(station, 'view', side_effect=ValueError('bad view')):
        station.session.sampled()
        station.now += 16
        station.session.tick()
    station.assert_state(State.NOBODY)
    assert 'Take over' in station.spoken
    assert Alarm.NO_READING in station.last.alarms
    assert station.moves[-2:] == [(3, 0), (0, 100)]


def test_bad_feedback_does_not_prevent_cut_or_retries() -> None:
    station = Station()
    station.load()
    station.change(bt=215)
    with patch.object(station, 'reported', side_effect=ValueError('bad feedback')):
        station.session.tick()
        station.now += 2
        station.session.tick()
    station.assert_state(State.NOBODY)
    assert station.moves[2:] == [(3, 0), (0, 100)] * 2
    assert Say.TOO_HOT.value not in station.spoken


def test_failed_power_send_still_allows_air_and_retry() -> None:
    station = Station()
    station.load()
    station.change(bt=215)
    send = station.set_slider

    def send_only_air(slider: int, value: int) -> None:
        if slider == 3:
            raise OSError('send failed')
        send(slider, value)

    with patch.object(station, 'set_slider', side_effect=send_only_air):
        station.session.tick()
    station.assert_state(State.NOBODY)
    assert station.moves[-1] == (0, 100)
    station.now += 2
    station.session.tick()
    assert station.moves[-2:] == [(3, 0), (0, 100)]


def test_failing_outgoing_callback_is_contained() -> None:
    station = Station()
    station.load()
    with patch.object(station, 'view', side_effect=ValueError('bad view')):
        station.session.outgoing(POWER, 28)
    station.assert_state(State.YOU_ROASTING)
    station.change(bt=216)
    station.advance()
    assert len(station.moves) == 2


def test_recovery_release_failure_does_not_block_heat_off() -> None:
    station = Station()
    station.load()
    station.change(bt=215)
    with patch.object(station, 'release_recovery', side_effect=OSError('release failed')):
        station.session.tick()
    station.assert_state(State.NOBODY)
    assert station.moves[-2:] == [(3, 0), (0, 100)]


def test_off_plan_is_both_shown_and_spoken() -> None:
    station = Station()
    station.load()
    for t in range(1, 123):
        station.change(bt=station.plan.bt_at(t) + (9 if t >= 100 else 0))
        station.advance()
    assert station.spoken.count('Off the plan') == 1
    assert 'Off the plan' in station.last.note
    station.change(bt=station.plan.bt_at(123))
    station.advance()
    assert 'Off the plan' not in station.last.note


def test_connection_returns_after_a_cut_fell_due() -> None:
    station = Station()
    station.load()
    station.session.crack_pressed()
    station.advance(70)
    station.online = False
    before = len(station.moves)
    station.advance(35)
    station.assert_state(State.NOBODY)
    assert Alarm.LATE_DROP in station.last.alarms
    assert len(station.moves) == before
    assert Say.LATE_DROP.value not in station.spoken
    station.online = True
    station.session.tick()
    assert station.moves[before:] == [(3, 0), (0, 100)]


def test_long_loss_needs_explicit_resume() -> None:
    station = Station()
    station.load()
    station.online = False
    station.advance(16)
    station.session.resume()
    station.assert_state(State.NOBODY)
    station.online = True
    station.advance()
    assert station.last.can_resume
    station.session.resume()
    station.assert_state(State.PLAN_ROASTING)
    assert station.moves[-2:] == [(3, station.plan.power_at(17)), (0, station.plan.air_at(17))]
    assert station.recovery == [False, True]


def test_a_slider_move_during_warm_up_is_not_a_takeover() -> None:
    station = Station()
    station.start()
    station.advance(10)
    station.session.outgoing(AIR, 60)
    station.assert_state(State.WARMING)
    station.advance(18)
    station.session.outgoing(POWER, 40)
    station.assert_state(State.LOAD_NOW)
    station.advance(900)
    station.assert_state(State.IDLE)
    assert station.pressed[-1] is Do.WARMUP_OFF


def test_hand_on_power_after_charge_before_the_next_sample() -> None:
    station = Station()
    station.start()
    station.advance(28)
    station.mark(0)
    station.session.outgoing(POWER, 20)
    station.session.sampled()
    station.assert_state(State.YOU_ROASTING)
    assert station.moves == []
    assert station.recovery == [False]


def test_a_cold_stuck_warm_up_is_not_taken_for_beans() -> None:
    station = Station()
    station.change(bt=station.plan.start_bt_c - 40)
    station.start()
    station.advance(330)
    station.assert_state(State.LOAD_NOW)
    assert Say.NOT_RECORDED.value not in station.spoken
    station.change(bt=station.plan.start_bt_c - 66)
    station.advance(3)
    station.assert_state(State.NOBODY)


def test_beans_loaded_before_recording_began_are_noticed() -> None:
    station = Station()
    station.start()
    station.advance(10)
    station.assert_state(State.WARMING)
    station.change(bt=station.plan.start_bt_c - 26)
    station.advance(3)
    station.assert_state(State.NOBODY)
    assert Say.NOT_RECORDED.value in station.spoken
    assert station.pressed[-1] is Do.WARMUP_OFF


def test_a_hot_roaster_cooling_to_the_start_is_not_taken_for_beans() -> None:
    station = Station()
    station.start()
    for second in range(400):
        station.change(bt=station.plan.start_bt_c + max(-28.0, 40 - 0.5 * second))
        station.advance()
    assert Say.NOT_RECORDED.value not in station.spoken


def test_take_over_is_repeated_until_somebody_does() -> None:
    station = Station()
    station.load()
    station.online = False
    station.advance(16)
    station.online = True
    station.advance()
    station.spoken.clear()
    station.advance(30)
    assert 5 <= station.spoken.count('Take over') <= 7
    station.session.outgoing(POWER, 40)
    station.spoken.clear()
    station.advance(30)
    assert 'Take over' not in station.spoken


def test_not_recorded_is_repeated_until_somebody_acts() -> None:
    station = Station()
    station.start()
    station.advance(27)
    station.change(bt=station.plan.start_bt_c - 30)
    station.advance(33)
    assert 5 <= station.spoken.count(Say.NOT_RECORDED.value) <= 7


def test_warnings_do_not_talk_over_each_other() -> None:
    station = Station()
    station.load()
    station.session.crack_pressed()
    station.advance(72)
    station.advance(31)
    station.change(bt=216)
    station.advance()
    assert {Alarm.TOO_HOT, Alarm.LATE_DROP} <= station.last.alarms
    station.spoken.clear()
    station.spoken_at.clear()
    station.advance(30)
    assert 'Drop now' not in station.spoken  # "The heat is off. Drop the beans" says it
    assert {Say.TOO_HOT.value, Say.LATE_DROP.value} == set(station.spoken)
    assert min(b - a for a, b in zip(station.spoken_at, station.spoken_at[1:], strict=False)) >= 2.5


def test_a_hanging_window_is_not_a_failed_follower() -> None:
    station = Station()
    station.load()
    station.advance(220, simulate=True)
    station.session.crack_pressed()
    station.advance(64)
    station.spoken.clear()
    station.now += 14
    station.session.tick()
    assert station.spoken == ['Drop now']
    assert not station.last.alarms


def test_alarms_before_loading_have_times_before_loading() -> None:
    station = Station()
    station.start()
    station.advance(700)
    assert Alarm.NOBODY_LOADED in station.last.alarms
    station.charge()
    station.session.stop()
    ((when, name, heat_off),) = station.records[0]['guard']
    assert (name, heat_off) == ('NOBODY_LOADED', False)
    assert -81 < when < -70


def test_stopping_the_plan_in_a_roast_says_who_has_it() -> None:
    station = Station()
    station.load()
    station.session.stop()
    station.assert_state(State.IDLE)
    assert station.spoken[-1] == 'You are roasting'
    assert 'no alarm' in station.last.note.lower()


def test_undoing_charge_in_a_roast_is_not_silent() -> None:
    station = Station()
    station.load()
    station.change(events=(None,) * 8, charged=False)
    station.advance()
    station.assert_state(State.IDLE)
    assert station.spoken[-1] == 'Take over'
    assert 'no alarm' in station.last.note.lower()


def test_beans_cooling_after_the_heat_was_cut_are_not_a_drop() -> None:
    station = Station()
    station.load()
    station.session.crack_pressed()
    station.advance(72)
    station.change(bt=208)
    station.advance(31)
    assert Alarm.LATE_DROP in station.last.alarms
    assert station.moves[-2:] == [(3, 0), (0, 100)]
    station.spoken.clear()
    for second in range(40):  # the beans are still inside, without heat and with full air
        station.change(bt=208 - 0.2 * second)
        station.advance()
    assert not station.drops
    station.assert_state(State.NOBODY)
    assert station.spoken.count(Say.LATE_DROP.value) >= 5


def test_the_record_so_far_is_there_for_a_profile_saved_meanwhile() -> None:
    station = Station()
    assert station.session.record_so_far() is None
    station.start()
    assert station.session.record_so_far() is None
    station.advance(28)
    station.charge()
    station.advance(5)
    record = station.session.record_so_far()
    assert record is not None and record['orders']
    assert station.records == []
    station.session.stop()
    assert station.session.record_so_far() is None  # Artisan has it now


@pytest.mark.parametrize(('lost_s', 'released'), [(15, False), (15.1, True)])
def test_connection_returns_before_the_next_window_tick(lost_s: float, released: bool) -> None:
    station = Station()
    station.load()
    # The window is busy for the entire outage. The ready callbacks carry
    # the transport's timestamps and precede recovery on the next frame.
    start = station.now
    station.now += 20
    station.session.connection_changed(False, start)
    station.session.connection_changed(True, start + lost_s)
    assert station.recovery == ([False] if released else [])
    station.session.tick()
    station.assert_state(State.NOBODY if released else State.PLAN_ROASTING)
