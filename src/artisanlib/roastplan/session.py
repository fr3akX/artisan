#
# ABOUT
# The window-thread session for one planned roast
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

"""Join the follower and the independent guard to Artisan on the window thread.

The profile clock is used for event positions. The steady clock keeps the
countdown and guard running between samples. Times in the record are relative
to CHARGE, including the negative times of the warm-up states.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum, auto
import functools
import json
import logging
from math import ceil, isfinite
import time
from typing import Any, Final, Protocol

from PyQt6.QtCore import QObject, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QApplication

from artisanlib.roastplan.follower import Crack, Follower, Reading, Want
from artisanlib.roastplan.guard import Alarm, Guard, WarmupStep, WarmupWatch
from artisanlib.roastplan.plan import HARD_LIMIT_C, Plan, PlanError, dump_plan
from artisanlib.roastplan.takeover import TakeoverWatch
from artisanlib.roastplan.tuning import STEPS_1, STEPS_2
from artisanlib.roastserver.live_protocol import RoasterView
from artisanlib.roastserver.live_rules import Do
from artisanlib.santoker_controls import AIR, POWER

_log = logging.getLogger(__name__)

_SLIDERS: Final = {POWER: 3, AIR: 0}
_COUNTDOWN: Final = (20, 10, 5, 4, 3, 2, 1)
_LOSS_LIMIT_S: Final = 15.0
_REPEAT_S: Final = 5.0  # an alarm, or that nobody has the roaster
_PHRASE_S: Final = 2.5  # one alarm is heard out before the next one speaks
_BEANS_COOL_C: Final = 25.0  # the probe falls this much within _BEANS_COOL_S when beans go in
_BEANS_COOL_S: Final = 30.0
_HIDDEN_COOL_C: Final = 5.0  # this much colder after a loss, and beans may have gone in unseen
_HOT_AGAIN_S: Final = 5.0
_HANG_S: Final = 2.0
_ON_YOUR_OWN: Final = 'The heat is unchanged. No alarm will sound.'
_WARMUP_MAY_BE_ON: Final = 'Check the roaster. Warm-up may still be on.'
_DROP_FALL_C: Final = 3.0  # an empty drum cools the probe this much within _DROP_FALL_S
_DROP_FALL_S: Final = 10.0


def _tr(text: str) -> str:
    return QApplication.translate('RoastPlan', text)


class Mode(Enum):
    ROAST = auto()
    WATCH_ONLY = auto()
    TUNING_1 = auto()
    TUNING_2 = auto()
    TUNING_3 = auto()


class State(Enum):
    IDLE = auto()
    WARMING = auto()
    LOAD_NOW = auto()
    PLAN_ROASTING = auto()
    YOU_ROASTING = auto()
    NOBODY = auto()
    DONE = auto()


class Say(Enum):
    LOAD_NOW = 'Load now'
    WAIT = 'Not yet, wait'
    CRACK = 'Listen for first crack'
    DROP_MOVED = 'The drop has moved'
    DROP_NOW = 'Drop now'
    TAKE_OVER = 'Take over'
    LOST = 'Connection lost. The heat is still on. Take over'
    NO_READING = 'No reading. Take over'
    TOO_HOT = 'Too hot. The heat is off'
    LATE_DROP = 'The heat is off. Drop the beans'
    OVERDUE = 'First crack is overdue. Take over'
    OVERDUE_MANUAL = 'First crack is overdue.'
    NOBODY_LOADED = 'Nobody has loaded'
    NOT_RECORDED = 'Loading was not recorded. Take over'
    OFF_PLAN = 'Off the plan'
    YOURS = 'You are roasting'


# The most urgent first.
_WARNINGS: Final = {
    Alarm.TOO_HOT: Say.TOO_HOT,
    Alarm.LATE_DROP: Say.LATE_DROP,
    Alarm.CONNECTION_LOST: Say.LOST,
    Alarm.NO_READING: Say.NO_READING,
    Alarm.FOLLOWER_FAILED: Say.TAKE_OVER,
    Alarm.OVERDUE: Say.OVERDUE,
    Alarm.NOBODY_LOADED: Say.NOBODY_LOADED,
}


class PlanRoaster(Protocol):
    def view(self) -> RoasterView: ...
    def press(self, do: Do) -> bool: ...
    def set_warmup_target(self, target_c: float) -> bool: ...
    def set_slider(self, slider: int, value: int) -> None: ...
    def bt_age_s(self) -> float | None: ...
    def connected(self) -> bool: ...
    def reported(self, slider: int) -> int | None: ...
    def release_recovery(self) -> None: ...
    def rearm_recovery(self) -> None: ...
    def mark_drop_at(self, elapsed_s: float) -> None: ...
    def plan_active(self, active: bool) -> None: ...
    def keep_record(self, record: dict[str, object]) -> None: ...
    def problems(self, plan: Plan) -> list[str]: ...


@dataclass(frozen=True, slots=True)
class Shown:
    state: State
    mode: Mode
    plan_name: str
    bt: float | None
    planned_bt: float | None
    power: int | None
    planned_power: int | None
    correction: int
    ask_for_crack: bool
    crack: Crack | None
    drop_in_s: float | None
    alarms: frozenset[Alarm]
    note: str
    can_resume: bool


@dataclass(slots=True)
class _LoadingGap:
    """A long interruption during which the beans could have gone in."""

    since: float
    hot_bt: float
    hot_since: float | None = None
    hot_sample: int = 0

    def hot_again(self, bt: float, read_at: float, samples: int) -> bool:
        if bt <= self.hot_bt - _HIDDEN_COOL_C:
            self.hot_since = None
        elif self.hot_since is None:
            self.hot_since = read_at
            self.hot_sample = samples
        elif read_at - self.hot_since >= 1:
            # The first value in the window can still predate the loss. Wait for
            # two more recorded samples, or fresh reports while only monitoring.
            return samples - self.hot_sample >= 2 or read_at - self.hot_since >= _HOT_AGAIN_S
        return False


class _Run:
    """All mutable state is new for each start, including after a finished roast."""

    def __init__(self, plan: Plan, mode: Mode, strength: float, band: int, now: float) -> None:
        self.plan = plan
        self.mode = mode
        self.strength = strength
        self.band = min(plan.band, band)
        self.plan_data = json.loads(dump_plan(plan))
        steps = {Mode.TUNING_1: STEPS_1, Mode.TUNING_2: STEPS_2}.get(mode, ())
        self.follower = Follower(plan, strength=strength, band=self.band, steps=steps, corrections=not steps)
        self.watch = TakeoverWatch()
        self.warmup = WarmupWatch(plan.start_bt_c, plan.start_et_c, now)
        self.started = now
        self.state = State.IDLE
        self.note = ''
        self.monitoring = False
        self.recording = False
        self.warming = False
        self.off_attempted: float | None = None
        self.invited = False
        self.recent: deque[tuple[float, float]] = deque()
        self.low_since: float | None = None
        self.unread_since: float | None = None
        self.loading_gap: _LoadingGap | None = None
        self.seen = now
        self.samples = 0
        self.charge_s: float | None = None
        self.loaded = now
        self.guard: Guard | None = None
        self.alarms: frozenset[Alarm] = frozenset()
        self.warned: dict[Alarm, float] = {}
        self.last_warning = -_PHRASE_S
        self.reminder = Say.TAKE_OVER
        self.reminded = now
        self.cut = False
        self.cut_sent: float | None = None
        self.cut_recorded = False
        self.lost_since: float | None = None
        self.fresh = False
        self.bt: float | None = None
        self.failed = False
        self.want: Want | None = None
        self.sent: dict[int, int] = {}
        self.before_fall: deque[tuple[float, float]] = deque()
        self.falling = 0
        self.drop_refused = False
        self.drop_final = False
        self.marked = False
        self.crack: Crack | None = None
        self.predicted_s: float | None = None
        self.deadline: float | None = None
        self.counted: set[int] = set()
        self.deadline_at_twenty: float | None = None
        self.first_drop: float | None = None
        self.last_drop: float | None = None
        self.taken_over = False
        self.loaded_anyway = False
        self.states: list[tuple[float, str]] = []
        self.orders: list[list[object]] = []
        self.actions: list[tuple[float, str, bool]] = []
        self.watched: list[list[float]] = []

    @property
    def watching(self) -> bool:
        return self.mode is Mode.WATCH_ONLY

    def missing(self, since: float) -> None:
        self.low_since = None
        if self.loading_gap is not None:
            self.loading_gap.hot_since = None
        if self.unread_since is None or since < self.unread_since:
            self.unread_since = since

    def returned(self, at_s: float, now: float) -> None:
        if self.unread_since is None:
            return
        if self.recent:
            last_at, last_bt = self.recent[-1]
            if at_s - self.unread_since > _LOSS_LIMIT_S and self.loading_gap is None:
                # Settling back to the planned start after an overshoot is hot enough.
                self.loading_gap = _LoadingGap(self.unread_since, min(last_bt, self.plan.start_bt_c))
            # Exclude unread time from the separate 30 s test for an unmarked load.
            self.recent = deque((at + (now - last_at), reading) for at, reading in self.recent)
        self.unread_since = None

    def change(self, now: float, state: State, note: str = '') -> None:
        self.note = note
        if self.state != state:
            self.state = state
            self.states.append((now, state.name))

    def remaining(self, now: float) -> float | None:
        if self.deadline is None:
            return None
        return self.deadline - now

    def can_resume(self, now: float) -> bool:
        return (
            self.state in (State.NOBODY, State.YOU_ROASTING) and not self.watching
            and self.guard is not None and self.fresh and self.bt is not None and self.bt < HARD_LIMIT_C
            and not self.failed and not self.cut and not self.drop_refused and self.loading_gap is None
            and Alarm.FOLLOWER_FAILED not in self.alarms
            and Alarm.LATE_DROP not in self.alarms
            and self.first_drop is None and (self.deadline is None or now < self.deadline)
        )

    def record(self) -> dict[str, object]:
        heard = self.crack.at_s if self.crack is not None and self.crack.heard else None
        return {
            'version': 1, 'mode': self.mode.name, 'plan': self.plan_data,
            'strength': round(self.strength, 1), 'band': self.band,
            'states': [[round(when - self.loaded, 1), state] for when, state in self.states],
            'crack': {'predicted_s': self.predicted_s, 'heard_s': None if heard is None else round(heard, 1)},
            'orders': self.orders,
            'guard': [[round(when - self.loaded, 1), alarm, cut] for when, alarm, cut in self.actions],
            'taken_over': self.taken_over,
            'loaded_anyway': self.loaded_anyway, 'watched': self.watched,
        }


def _contained(slot: Callable[..., None]) -> Callable[..., None]:
    """The host must keep sampling and sending even when a session slot fails."""
    @functools.wraps(slot)
    def contained(session: PlanSession, *args: Any, **kwargs: Any) -> None:
        try:
            slot(session, *args, **kwargs)
        except Exception:  # pylint: disable=broad-except
            _log.exception('Roast plan failed in %s', slot.__name__)
            try:
                session.handle_failure()
            except Exception:  # pylint: disable=broad-except
                _log.exception('Could not announce roast plan failure')

    return contained


class PlanSession(QObject):
    shown = pyqtSignal(object)
    say = pyqtSignal(str, bool)

    def __init__(self, roaster: PlanRoaster, *, strength: Callable[[], tuple[float, int]],
                 clock: Callable[[], float] = time.monotonic, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._roaster = roaster
        self._strength = strength
        self._clock = clock
        self._run: _Run | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.tick)
        self._updating = False

    @property
    def state(self) -> State:
        return self._run.state if self._run is not None else State.IDLE

    @property
    def active(self) -> bool:
        return self.state not in (State.IDLE, State.DONE)

    @property
    def crack_elapsed_s(self) -> float | None:
        """For the FC START adapter, including a prediction confirmed 25 seconds later."""
        run = self._run
        if run is None or run.charge_s is None or run.crack is None:
            return None
        return run.charge_s + run.crack.at_s

    def record_so_far(self) -> dict[str, object] | None:
        """For a profile that is saved while the plan is running. Artisan gets the record at the end."""
        run = self._run
        return run.record() if run is not None and run.guard is not None and self.active else None

    def _speak(self, phrase: Say, urgent: bool = True) -> None:
        self.say.emit(_tr(phrase.value), urgent)

    def start(self, plan: Plan, mode: Mode) -> list[str]:
        if self.active:
            return [_tr('A roast plan is already running.')]
        try:
            run = _Run(plan, mode, *self._strength(), self._clock())
            problems = self._roaster.problems(plan)
            if problems:
                return problems
            view = self._roaster.view()
            self._run = run
            run.change(run.started, State.WARMING)
            if not run.watching:
                self._roaster.plan_active(True)
            if not run.watching and not view.monitoring and not self._roaster.press(Do.MONITOR_ON):
                self._end(run, State.IDLE, _tr('Could not switch monitoring on.'))
                return [run.note]
            self._timer.start()
            self._advance()
            return [run.note] if run.state is State.IDLE else []
        except PlanError as exc:
            self.stop()
            return [_tr(str(exc))]
        except Exception:  # pylint: disable=broad-except
            _log.exception('Could not start roast plan')
            self.stop()
            return [_tr('Could not start the roast plan. Check the roaster.')]

    def _end(self, run: _Run, state: State, note: str = '') -> None:
        self._timer.stop()
        controlled = run.state is State.PLAN_ROASTING
        run.change(self._clock(), state, note)
        try:
            if run.warming:
                self._warmup_off(run)
            if run.guard is not None:
                try:
                    if controlled:  # no delayed plan orders after DROP either
                        self._roaster.release_recovery()
                finally:
                    self._roaster.keep_record(run.record())
        finally:
            self._roaster.plan_active(False)
            self._show(run, None, self._clock())

    def _warmup_off(self, run: _Run) -> None:
        run.warming = False
        if not self._roaster.press(Do.WARMUP_OFF):
            run.note = _tr(_WARMUP_MAY_BE_ON)
            self._speak(Say.TAKE_OVER)

    @pyqtSlot()
    @_contained
    def stop(self) -> None:
        run = self._run
        if run is not None and self.active:
            in_a_roast = run.guard is not None and run.state is not State.YOU_ROASTING
            self._end(run, State.IDLE, _tr(_ON_YOUR_OWN) if run.guard is not None else '')
            if in_a_roast:
                self._speak(Say.YOURS)

    @pyqtSlot()
    @_contained
    def sampled(self) -> None:
        self._advance()

    @pyqtSlot()
    @_contained
    def tick(self) -> None:
        self._advance()

    @pyqtSlot()
    @_contained
    def crack_pressed(self) -> None:
        self._advance(tap=True)

    @pyqtSlot()
    @_contained
    def resume(self) -> None:
        self._advance(resume=True)

    def _advance(self, *, tap: bool = False, resume: bool = False) -> None:
        run = self._run
        if run is not None and run.state is State.DONE and not self._updating:
            self._drop_taken_back(run)
        if run is None or not self.active or self._updating:
            return
        # Button presses can cause immediate redraws. They must not count twice.
        self._updating = True
        try:
            now = self._clock()
            run.bt = None
            view = self._roaster.view()
            run.bt = view.bt
            if view.events[6] is not None and run.guard is not None:
                run.samples = view.samples
                self._end(run, State.DONE)
                return
            if ((run.monitoring and not view.monitoring) or (run.recording and not view.recording)
                    or (run.charge_s is not None and view.events[0] is None)
                    or view.samples < run.samples):
                if not view.monitoring:
                    run.warming = False
                unattended = view.recording and run.state in (State.PLAN_ROASTING, State.NOBODY)
                self._end(run, State.IDLE, _tr(_ON_YOUR_OWN) if unattended else '')
                if unattended:
                    # CHARGE was undone with the beans in the drum.
                    self._speak(Say.TAKE_OVER)
                return
            if run.guard is not None and not run.failed and now - run.seen > _HANG_S:
                # The window hung, and the follower with it. That is no failure of the follower.
                run.guard.follower_alive(now)
            run.seen = now
            run.monitoring = view.monitoring
            run.recording = view.recording
            new = view.samples > run.samples
            run.samples = view.samples

            if run.guard is None:
                if view.recording and view.events[0] is not None:
                    self._loaded(run, view, now, view.events[0])
                    if view.events[6] is not None:  # both marks arrived before this tick
                        self._end(run, State.DONE)
                        return
                    new = True
                else:
                    self._before_loading(run, view, now)
                    if self.active:
                        self._show(run, view.bt, now)
                    return

            self._roasting(run, view, now, new, tap, resume)
            if self.active:
                self._show(run, view.bt, now)
        finally:
            self._updating = False

    def _drop_taken_back(self, run: _Run) -> None:
        """DROP was a mistake and its mark is gone. The plan ended with it, and the beans are still in."""
        if run.guard is None or run.drop_final:
            return
        view = self._roaster.view()
        if not view.recording or view.events[0] is None or view.samples < run.samples:
            run.drop_final = True  # this roast is over
        elif view.events[6] is None:
            now = self._clock()
            run.drop_final = True
            run.taken_over = True
            run.change(now, State.IDLE, _tr('DROP was taken back, but the plan has ended.') + ' ' + _tr(_ON_YOUR_OWN))
            self._roaster.keep_record(run.record())
            self._speak(Say.TAKE_OVER)
            self._show(run, view.bt, now)
        else:
            run.samples = view.samples

    def _before_loading(self, run: _Run, view: RoasterView, now: float) -> None:
        if run.watching:
            run.note = _tr('Only watching. Start recording and load when ready.')
            return
        if run.state in (State.NOBODY, State.YOU_ROASTING):
            self._remind(run, now)
            return
        online = view.roaster_ready and self._roaster.connected()
        if not run.warming:
            if not online:
                if now - run.started >= 60:
                    self._end(run, State.IDLE, _tr('The roaster did not answer within 60 seconds.'))
                else:
                    run.note = _tr('Waiting for the roaster to answer.')
                return
            if not self._roaster.set_warmup_target(run.plan.warmup_target_c):
                self._end(run, State.IDLE, _tr('Could not set the warm-up target.'))
                return
            run.warming = True
            if not self._roaster.press(Do.WARMUP_ON):
                self._end(run, State.IDLE, _tr('Could not start warm-up.'))
                return

        bt = self._loading_reading(run, view, now, online)
        fresh = bt is not None
        if bt is not None and self._beans_in(run, bt, now):
            run.change(now, State.NOBODY, _tr(Say.NOT_RECORDED.value))
            run.reminder = Say.NOT_RECORDED
            run.reminded = now
            self._speak(Say.NOT_RECORDED)
            self._warmup_off(run)
            return
        step = run.warmup.check(now, bt, view.et if fresh else None)
        if step is WarmupStep.GIVE_UP:
            # Cancel warm-up restoration even while disconnected. A queued write can still fail.
            if run.off_attempted is not None and online and view.warmup_on is False:
                run.warming = False
                self._end(run, State.IDLE, _tr('Nobody loaded. Warm-up stopped.'))
            else:
                if run.off_attempted is None or (online and now - run.off_attempted >= 1):
                    run.off_attempted = now
                    self._roaster.press(Do.WARMUP_OFF)
                run.note = _tr(_WARMUP_MAY_BE_ON)
                self._alarms(run, now, frozenset({Alarm.NOBODY_LOADED}))
            return
        if run.state is State.WARMING and step in (WarmupStep.READY, WarmupStep.STUCK) and fresh:
            if not view.recording and not self._roaster.press(Do.START):
                self._end(run, State.IDLE, _tr('Recording could not start.'))
                return
            run.recording = True
            run.change(now, State.LOAD_NOW)

        run.note = self._warmup_note(run, step)
        if step is WarmupStep.NOBODY_LOADED:
            self._alarms(run, now, frozenset({Alarm.NOBODY_LOADED}))
            return
        if run.state is not State.LOAD_NOW:
            return
        if step is WarmupStep.READY and fresh and view.samples >= 6 and run.low_since is None:
            run.note = _tr(Say.LOAD_NOW.value)
            if not run.invited:
                run.invited = True
                self._speak(Say.LOAD_NOW)
        elif run.invited and step is not WarmupStep.READY:
            run.invited = False
            self._speak(Say.WAIT)

    def _loading_reading(self, run: _Run, view: RoasterView, now: float, online: bool) -> float | None:
        age = self._roaster.bt_age_s() if online else None
        if age is None or not isfinite(age) or age < 0:
            run.missing(now)
            return None
        read_at = now - age
        if age >= 5 or view.bt is None or not isfinite(view.bt):
            # Count from the actual report, including the seconds it still looked fresh.
            run.missing(read_at)
            return None
        run.returned(read_at, now)
        if run.loading_gap is not None and run.loading_gap.hot_again(view.bt, read_at, view.samples):
            run.loading_gap = None
        return view.bt

    @staticmethod
    def _beans_in(run: _Run, bt: float, now: float) -> bool:
        """Whether beans cooled the probe while CHARGE is not marked.

        A roaster that is stuck far below the start, or cools down to it, is slower than beans.
        They may go in while there is no reading, so that time does not count.
        """
        run.recent.append((now, bt))
        while run.recent[0][0] < now - _BEANS_COOL_S:
            run.recent.popleft()
        before = max(reading for _, reading in run.recent)
        if bt > min(run.plan.start_bt_c, before) - _BEANS_COOL_C:
            run.low_since = None
            return False
        if run.low_since is None:
            run.low_since = now
        return now - run.low_since >= 2  # three samples

    def _remind(self, run: _Run, now: float) -> None:
        """Nobody has the roaster: say so until somebody does. An alarm already says it."""
        if run.state is State.NOBODY and not run.alarms and now - run.reminded >= _REPEAT_S:
            run.reminded = now
            self._speak(run.reminder)

    @staticmethod
    def _warmup_note(run: _Run, step: WarmupStep) -> str:
        offsets = run.warmup.off_by
        if offsets is None:
            return _tr('Waiting for both temperatures.')
        bt, et = offsets
        if step is WarmupStep.STUCK:
            return _tr('Beans {0:+g} °C, environment {1:+g} °C from target. You may load anyway.').format(
                round(bt, 1), round(et, 1))
        return _tr('Environment {0:.1f} °C, target {1:g} °C.').format(run.plan.start_et_c + et, run.plan.start_et_c)

    def _loaded(self, run: _Run, view: RoasterView, now: float, charge_s: float) -> None:
        run.warming = False  # Artisan latches warm-up off at CHARGE.
        run.charge_s = charge_s
        run.reminder = Say.TAKE_OVER
        run.loaded = now - max(0.0, (view.elapsed_s or 0) - charge_s)
        run.guard = Guard(run.plan.total_s, run.loaded)
        run.loaded_anyway = not run.watching and not run.invited
        # A mark observed while the link is down is manual. Once connected,
        # automatic CHARGE can precede even our first usable bean reading.
        if (not run.watching and self._roaster.connected()
                and self._loading_reading(run, view, now, True) is None):
            run.returned(now, now)
        if run.watching or run.state is State.YOU_ROASTING:
            run.guard.owner_took_over()
            run.change(now, State.YOU_ROASTING)
        elif run.loading_gap is not None:
            # Keep the actual CHARGE in the profile. For safety, the beans may
            # have gone in as early as the beginning of the gap.
            run.guard.drop_due(run.loading_gap.since + run.plan.total_s)
            if run.state is not State.NOBODY:
                run.change(now, State.NOBODY, _tr(Say.NOT_RECORDED.value))
                run.reminded = now
                self._speak(Say.NOT_RECORDED)
        elif run.state is not State.NOBODY:
            run.change(now, State.PLAN_ROASTING)
        if not run.watching and run.state is not State.PLAN_ROASTING:
            try:
                self._roaster.release_recovery()
            finally:
                if run.state is State.NOBODY and run.loading_gap is not None and view.warmup_on is not False:
                    self._warmup_off(run)

    @_contained
    def outgoing(self, target: bytes, value: int) -> None:
        """Called synchronously before a send, including our own slider changes."""
        run = self._run
        if run is None or not self.active or run.watching or target not in _SLIDERS:
            return
        now = self._clock()
        if run.state in (State.WARMING, State.LOAD_NOW):
            # CHARGE may already have been marked while sampled() is still
            # queued. A hand on the slider then wins over the opening orders.
            view = self._roaster.view()
            if not view.recording or view.events[0] is None or view.events[6] is not None:
                return  # warm-up still needs its alarm when nobody loads
            self._loaded(run, view, now, view.events[0])
        if run.watch.outgoing(_SLIDERS[target], value, now):
            self._takeover(run, now)
            if not self._updating:
                self._show(run, self._roaster.view().bt, now)

    def _takeover(self, run: _Run, now: float) -> None:
        if run.state is State.YOU_ROASTING:
            return
        run.change(now, State.YOU_ROASTING)
        run.taken_over = True
        run.warming = False
        run.cut = False
        run.cut_sent = None
        if run.guard is not None:
            run.guard.owner_took_over()
        self._speak(Say.YOURS)
        self._roaster.release_recovery()

    def _handover(self, run: _Run, now: float) -> None:
        if run.state in (State.NOBODY, State.YOU_ROASTING) or run.watching:
            return
        run.change(now, State.NOBODY, _tr(Say.TAKE_OVER.value))
        run.reminded = now
        self._speak(Say.TAKE_OVER)
        self._roaster.release_recovery()

    def handle_failure(self) -> None:
        run = self._run
        if run is not None and self.active:
            now = self._clock()
            run.failed = True
            run.fresh = False
            self._handover(run, now)
            if run.warming:
                self._warmup_off(run)
            if run.guard is not None:
                # The adapter may fail part way through a sample. Still time
                # the missing readings and act on any temperature we did get.
                self._countdown(run, now, run.guard)
                try:
                    online = self._roaster.connected()
                except Exception:  # pylint: disable=broad-except
                    _log.exception('Could not check the roaster connection')
                    online = False
                self._guard(run, run.guard, now, run.bt, None, online)
            self._show(run, run.bt, now)

    @_contained
    def connection_changed(self, ready: bool, at_s: float) -> None:
        """Transport timestamps survive a busy window and precede recovery on the next frame."""
        run = self._run
        if run is None or not self.active or at_s < run.started:
            return
        if run.guard is None:
            if not ready:
                run.missing(at_s)
            elif run.warming:
                # The first frame need not contain a bean reading.
                age = self._roaster.bt_age_s()
                if age is not None and 0 <= age < 5:
                    run.returned(at_s, self._clock())
                self._advance()  # cancel an expired warm-up before the first frame restores it
        elif at_s >= run.loaded:
            self._loss(run, at_s, ready)

    def _loss(self, run: _Run, now: float, online: bool) -> None:
        if not online:
            run.lost_since = min(now, run.lost_since) if run.lost_since is not None else now
        if run.lost_since is not None:
            if now - run.lost_since > _LOSS_LIMIT_S:
                self._handover(run, now)
            if online:
                run.lost_since = None
                # Restoration starts when the window handles the frame.
                run.watch.pause(max(now, self._clock()) + 3)
                run.cut_sent = None

    def _connection(self, run: _Run, now: float, online: bool) -> None:
        self._loss(run, now, online)
        if online and run.state is State.PLAN_ROASTING:
            for slider in _SLIDERS.values():
                value = self._roaster.reported(slider)
                if run.watch.lost(slider, value, now):
                    run.sent.pop(slider, None)  # so the plan sends it again below
                elif run.watch.reported(slider, value, now):
                    self._takeover(run, now)
                    break

    def _roasting(self, run: _Run, view: RoasterView, now: float, new: bool, tap: bool, resume: bool) -> None:
        guard = run.guard
        assert guard is not None and run.charge_s is not None
        online = self._roaster.connected()
        age = self._roaster.bt_age_s()
        run.fresh = online and age is not None and 0 <= age < 5 and view.bt is not None and isfinite(view.bt)
        self._connection(run, now, online)

        elapsed = view.elapsed_s if view.elapsed_s is not None else run.charge_s
        t = max(0.0, elapsed - run.charge_s)
        external = view.events[2]
        heard = external is not None and not run.marked and (run.crack is None or not run.crack.heard)
        if run.loading_gap is not None and run.crack is None and not (tap or heard):
            # There is no clock for predicting first crack. A real FC START
            # can still anchor the countdown, without giving back control.
            guard.follower_alive(now)
            self._guard(run, guard, now, view.bt, age, online)
            return
        if new or tap or heard:
            when = None
            if heard and external is not None:
                when = max(0.0, external - run.charge_s)
            elif tap and run.first_drop is None:
                when = now - run.loaded
            reading = Reading(max(t, when or 0), view.bt if new and run.fresh else None, view.et)
            try:
                self._follow(run, reading, when, external is not None, new)
                guard.follower_alive(now)
                run.failed = False
            except Exception:  # pylint: disable=broad-except
                _log.exception('Plan follower failed')
                run.failed = True
                self._handover(run, now)

        if new and self._dropped(run, view, elapsed, now):
            self._end(run, State.DONE)
            return
        self._countdown(run, now, guard)

        self._guard(run, guard, now, view.bt, age, online)
        if run.cut or run.watching or not online:
            return
        if resume and run.can_resume(now):
            # The first order after Resume can go missing too. Start with
            # what the owner has set, before rearming recovery or sending.
            watch = TakeoverWatch()
            for slider in _SLIDERS.values():
                watch.reported(slider, self._roaster.reported(slider), now)
            self._roaster.rearm_recovery()
            guard.plan_resumed()
            run.sent.clear()
            run.watch = watch
            run.change(now, State.PLAN_ROASTING)
        if run.state is State.PLAN_ROASTING and run.want is not None:
            want = run.want
            self._order(run, now, 3, want.power, want.planned_power, want.correction)
            # Sending can synchronously call outgoing() and change the owner.
            if self.state is State.PLAN_ROASTING:
                self._order(run, now, 0, want.air, want.air, 0)

    def _follow(self, run: _Run, reading: Reading, tap: float | None, already_marked: bool, new: bool) -> None:
        if tap is not None:
            run.follower.crack_tapped(tap)
        previous = run.want
        want = run.follower.sample(reading)
        run.want = want
        run.crack = run.follower.crack
        if run.crack is not None:
            if not run.crack.heard:
                run.predicted_s = round(run.crack.at_s, 1)
            if run.first_drop is None:
                run.deadline = run.loaded + run.follower.total_s
                if run.guard is not None:
                    run.guard.drop_due(run.deadline)
        if want.mark_crack is not None and not run.marked:
            run.marked = True
            if not already_marked and not run.watching:
                self._roaster.press(Do.FC_START)
        if want.ask_for_crack and (previous is None or not previous.ask_for_crack):
            self._speak(Say.CRACK, False)
        if want.off_plan_c is not None and (previous is None or previous.off_plan_c is None):
            self._speak(Say.OFF_PLAN, False)
        if run.watching and new:
            run.watched.append([round(reading.t, 1), want.power, want.air])

    def _dropped(self, run: _Run, view: RoasterView, elapsed: float, now: float) -> bool:
        if run.watching or run.drop_refused or not run.fresh or view.bt is None:
            run.falling = 0
            return False
        left = run.remaining(now)
        if left is None or left > 20:
            run.before_fall.clear()
            run.falling = 0
            return False
        # Beans that stay in after a heat cut cool as well, but far slower than an empty drum.
        run.before_fall.append((elapsed, view.bt))
        while run.before_fall[0][0] < elapsed - _DROP_FALL_S:
            run.before_fall.popleft()
        peak = max(run.before_fall, key=lambda sample: sample[1])
        run.falling = run.falling + 1 if view.bt <= peak[1] - _DROP_FALL_C else 0
        if run.falling < 2:
            return False
        # A refused mark must not disarm the guard. Do not toggle a button
        # repeatedly if the window did not accept the requested mark.
        run.drop_refused = True
        self._roaster.mark_drop_at(peak[0])
        if self._roaster.view().events[6] is not None:
            return True
        self._handover(run, now)
        run.note = _tr('DROP was not recorded. Mark DROP in Artisan.')
        return False

    def _countdown(self, run: _Run, now: float, guard: Guard) -> None:
        left = run.remaining(now)
        if left is None:
            return
        if left <= 0:
            if run.first_drop is None:
                run.first_drop = now
                guard.drop_called(now)
            # The alarm of the late drop tells to drop by itself.
            if Alarm.LATE_DROP not in run.alarms and (run.last_drop is None or now - run.last_drop >= 3):
                run.last_drop = now
                self._speak(Say.DROP_NOW)
            return
        if run.deadline_at_twenty is not None and now + left > run.deadline_at_twenty + 5:
            run.deadline_at_twenty = None
            self._speak(Say.DROP_MOVED)
        seconds = ceil(left)
        if seconds in _COUNTDOWN and seconds not in run.counted:
            run.counted.add(seconds)
            if seconds == 20:
                run.deadline_at_twenty = now + left
            self.say.emit(str(seconds), True)

    def _order(self, run: _Run, now: float, slider: int, value: int,
               planned: int, correction: int, *, force: bool = False) -> None:
        # A step of the plan must not undo a turn at the roaster before it counts as a takeover.
        if not force and (run.sent.get(slider) == value or run.watch.unsettled(slider)):
            return
        run.watch.about_to_send(slider, value, now)
        try:
            self._roaster.set_slider(slider, value)
        except Exception:
            run.watch.send_failed(slider, value, now)
            raise
        run.sent[slider] = value
        run.orders.append([round(now - run.loaded, 1), 'power' if slider == 3 else 'air', value, planned, correction])

    def _guard(self, run: _Run, guard: Guard, now: float, bt: float | None, age: float | None, online: bool) -> None:
        # The watch runs even if there is no new sample or the follower failed.
        verdict = guard.check(now, bt=bt, bt_age_s=age, connected=online)
        run.cut = verdict.heat_off
        if run.cut:
            self._handover(run, now)
        # The alarm first: it must sound even if the order fails.
        self._alarms(run, now, verdict.alarms)
        if run.cut and online and run.state is State.NOBODY:
            self._heat_off(run, now)

    def _confirmed_off(self) -> bool:
        try:
            return self._roaster.reported(3) in (0, 1)
        except Exception:  # pylint: disable=broad-except
            _log.exception('Cannot confirm that the power is off')
            return False

    def _heat_off(self, run: _Run, now: float) -> None:
        if run.cut_sent is not None and (now - run.cut_sent < 2 or self._confirmed_off()):
            return
        run.cut_sent = now
        try:
            self._order(run, now, 3, 0, 0, 0, force=True)
        finally:
            if run.state is State.NOBODY:
                self._order(run, now, 0, 100, 100, 0, force=True)

    def _alarms(self, run: _Run, now: float, alarms: frozenset[Alarm]) -> None:
        for alarm in run.alarms - alarms:
            run.warned.pop(alarm, None)
        for alarm in _WARNINGS:
            if alarm in alarms and (alarm not in run.alarms or run.cut != run.cut_recorded):
                run.actions.append((now, alarm.name, run.cut))
        run.alarms = alarms
        run.cut_recorded = run.cut

        # One at a time, the one that was silent longest: speaking stops what is being said.
        due = [alarm for alarm in _WARNINGS if alarm in alarms and now - run.warned.get(alarm, -_REPEAT_S) >= _REPEAT_S]
        if due and now - run.last_warning >= _PHRASE_S:
            alarm = min(due, key=lambda alarm: run.warned.get(alarm, -_REPEAT_S))
            run.warned[alarm] = run.last_warning = now
            confirmed = run.cut and run.lost_since is None and self._confirmed_off()
            if alarm is Alarm.TOO_HOT and not confirmed:
                self.say.emit(_tr('Too hot. Turn the heat off.'), True)
            elif alarm is Alarm.LATE_DROP and not confirmed:
                self.say.emit(_tr('Drop the beans.'), True)
            elif alarm is Alarm.OVERDUE and run.state is State.YOU_ROASTING:
                self._speak(Say.OVERDUE_MANUAL)
            else:
                self._speak(_WARNINGS[alarm])
        self._remind(run, now)

    def _show(self, run: _Run, bt: float | None, now: float) -> None:
        want = run.want
        planned = run.plan.start_bt_c if run.guard is None else (
            run.plan.bt_at(now - run.loaded) if run.loading_gap is None else None)
        note = run.note
        if not note and want is not None and want.off_plan_c is not None:
            note = _tr(Say.OFF_PLAN.value)
        following = want if run.watching or run.state is State.PLAN_ROASTING else None
        self.shown.emit(Shown(
            state=run.state, mode=run.mode, plan_name=run.plan.name, bt=bt, planned_bt=planned,
            power=following.power if following else None, planned_power=want.planned_power if want else None,
            correction=following.correction if following else 0, ask_for_crack=bool(want and want.ask_for_crack),
            crack=run.crack, drop_in_s=run.remaining(now), alarms=run.alarms,
            note=note, can_resume=run.can_resume(now),
        ))
