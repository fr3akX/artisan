#
# ABOUT
# Artisan roast plans: the guard and the warm-up watch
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

"""The guard cuts the heat when nobody reacts; the warm-up watch says when to load.

Both only look and answer; the session does what they say. They know nothing of
the plan follower, so that a mistake there cannot switch them off. All times are
seconds of one steady clock, all temperatures are °C.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import isfinite
from typing import Final

TOO_HOT_C: Final = 215.0
LATE_DROP_S: Final = 30.0  # after the first "Drop now"
OVERDUE_S: Final = 30.0  # after the drop was due, when nobody said "Drop now"
NO_DROP_CALL_S: Final = 60.0
ALARM_S: Final = 5.0  # without a reading, a connection or the follower
NO_READING_HEAT_OFF_S: Final = 15.0

STEADY_S: Final = 20.0  # inside or outside the start range
STUCK_S: Final = 300.0
STUCK_STEP: Final = 0.2  # of the start range
NOBODY_AFTER_READY_S: Final = 600.0
NOBODY_AFTER_START_S: Final = 2700.0
GIVE_UP_S: Final = 300.0  # after the alarm that nobody has loaded


class Alarm(Enum):
    """What the owner must hear."""

    LATE_DROP = 'late drop'
    TOO_HOT = 'too hot'
    NO_READING = 'no reading'
    CONNECTION_LOST = 'connection lost'
    FOLLOWER_FAILED = 'follower failed'
    OVERDUE = 'overdue'
    NOBODY_LOADED = 'nobody loaded'


@dataclass(frozen=True, slots=True)
class Verdict:
    """What the guard wants now. Alarms last as long as their reason."""

    heat_off: bool
    alarms: frozenset[Alarm]


class Guard:
    """Watches a roast from loading to the drop."""

    __slots__ = (
        '_connected_since',
        '_drop_called_at',
        '_drop_due',
        '_follower_at',
        '_heat_off',
        '_last_connected',
        '_owner_has_it',
        '_read_at',
    )

    def __init__(self, total_s: float, loaded_at: float) -> None:
        self._drop_due = loaded_at + total_s
        self._follower_at = loaded_at
        self._drop_called_at: float | None = None
        self._read_at = loaded_at
        self._last_connected = loaded_at
        self._connected_since: float | None = loaded_at
        self._owner_has_it = False
        self._heat_off = False

    def follower_alive(self, now: float) -> None:
        self._follower_at = now

    def drop_due(self, at: float) -> None:
        """First crack is known, so the drop is due at another time than planned."""
        self._drop_due = at

    def drop_called(self, now: float) -> None:
        """The first "Drop now" counts; later ones change nothing."""
        if self._drop_called_at is None:
            self._drop_called_at = now

    def owner_took_over(self) -> None:
        self._owner_has_it = True
        self._heat_off = False

    def plan_resumed(self) -> None:
        """Resume monitoring. Only an explicit takeover clears a heat cut."""
        self._owner_has_it = False

    def check(self, now: float, *, bt: float | None, bt_age_s: float | None, connected: bool) -> Verdict:
        alarms: set[Alarm] = set()
        cut = False

        # The beans are too hot.
        if bt is not None and bt >= TOO_HOT_C:
            alarms.add(Alarm.TOO_HOT)
            cut = True

        # "Drop now" was said, and nobody dropped.
        if self._drop_called_at is not None and now - self._drop_called_at >= LATE_DROP_S:
            alarms.add(Alarm.LATE_DROP)
            cut = True

        # The follower is silent. The power stays, but it will never say "Drop now".
        silent = now - self._follower_at >= ALARM_S
        if silent:
            alarms.add(Alarm.FOLLOWER_FAILED)

        # "Drop now" does not come: the follower is silent, or waits for a first crack that
        # nobody heard. Every roast ends a minute after its drop was due. An owner who took
        # over from a working plan may roast longer.
        if self._drop_called_at is None and (silent or not self._owner_has_it):
            late = now - self._drop_due
            if late >= NO_DROP_CALL_S:
                alarms.add(Alarm.LATE_DROP)
                cut = True
            elif late >= OVERDUE_S and not silent:
                alarms.add(Alarm.OVERDUE)

        # The connection is gone. Nothing reaches the roaster, so there is only the alarm.
        if connected:
            self._last_connected = now
            if self._connected_since is None:
                self._connected_since = now
        else:
            self._connected_since = None
            if now - self._last_connected >= ALARM_S:
                alarms.add(Alarm.CONNECTION_LOST)

        # Connected, but no bean reading comes. After a reconnect the wait begins anew.
        if (bt is not None and isfinite(bt) and bt_age_s is not None
                and isfinite(bt_age_s) and bt_age_s >= 0):
            self._read_at = now - bt_age_s
        if self._connected_since is not None:
            unread = now - max(self._read_at, self._connected_since)
            if unread >= ALARM_S:
                alarms.add(Alarm.NO_READING)
            if unread >= NO_READING_HEAT_OFF_S:
                cut = True

        # Once cut, the heat stays off until the owner acts. While the owner has the
        # roaster, the guard only warns.
        self._heat_off = (self._heat_off or cut) and not self._owner_has_it
        return Verdict(self._heat_off, frozenset(alarms))


class WarmupStep(Enum):
    """Where the warm-up stands."""

    WAIT = 'wait'
    READY = 'ready'
    STUCK = 'stuck'
    NOBODY_LOADED = 'nobody loaded'
    GIVE_UP = 'give up'


class WarmupWatch:
    """Watches the two temperatures from "Roast with plan" until the beans are in."""

    __slots__ = (
        '_best',
        '_best_at',
        '_bt_range',
        '_et_range',
        '_first_ready_at',
        '_inside',
        '_inside_since',
        '_off_by',
        '_ready',
        '_start_bt',
        '_start_et',
        '_started_at',
    )

    def __init__(
        self, start_bt_c: float, start_et_c: float, now: float, *, bt_range_c: float = 3.0, et_range_c: float = 6.0
    ) -> None:
        self._start_bt = start_bt_c
        self._start_et = start_et_c
        self._bt_range = bt_range_c
        self._et_range = et_range_c
        self._started_at = now
        self._off_by: tuple[float, float] | None = None
        self._inside = False
        self._inside_since = now  # when '_inside' last changed
        self._ready = False
        self._first_ready_at: float | None = None
        self._best: float | None = None  # the smallest distance so far, in ranges
        self._best_at = now

    @property
    def off_by(self) -> tuple[float, float] | None:
        """Bean and air temperature minus the plan's start; None without a reading."""
        return self._off_by

    def check(self, now: float, bt: float | None, et: float | None) -> WarmupStep:
        distance: float | None = None
        self._off_by = None
        if bt is not None and et is not None and isfinite(bt) and isfinite(et):
            self._off_by = (bt - self._start_bt, et - self._start_et)
            distance = max(abs(self._off_by[0]) / self._bt_range, abs(self._off_by[1]) / self._et_range)

        # Ready after 20 s inside the ranges, no longer ready after 20 s outside.
        inside = distance is not None and distance <= 1
        if inside != self._inside:
            self._inside = inside
            self._inside_since = now
        was_ready = self._ready
        if now - self._inside_since >= STEADY_S:
            self._ready = inside
        if self._ready and self._first_ready_at is None:
            self._first_ready_at = now

        # Closer than ever by a fifth of the range, or just no longer ready: 5 minutes more.
        closer = distance is not None and (self._best is None or distance <= self._best - STUCK_STEP)
        if closer or (was_ready and not self._ready):
            self._best = distance
            self._best_at = now

        nobody_at = self._started_at + NOBODY_AFTER_START_S
        if self._first_ready_at is not None:
            nobody_at = min(nobody_at, self._first_ready_at + NOBODY_AFTER_READY_S)
        if now >= nobody_at + GIVE_UP_S:
            return WarmupStep.GIVE_UP
        if now >= nobody_at:
            return WarmupStep.NOBODY_LOADED
        if self._ready:
            return WarmupStep.READY
        if now - self._best_at >= STUCK_S:
            return WarmupStep.STUCK
        return WarmupStep.WAIT
