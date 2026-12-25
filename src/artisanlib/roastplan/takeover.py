#
# ABOUT
# Detect manual power and air changes during a planned roast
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

from typing import Final

_AIR: Final = 0
_POWER: Final = 3
_ANNOUNCEMENT_S: Final = 5.0
_DISAGREEMENT_S: Final = 3.0


def _same_setting(previous: int | None, value: int) -> bool:
    # The X3 reports 1 for 0. Otherwise even a one-point move from the
    # previous setting is evidence that somebody touched the control.
    return previous == value or {previous, value} == {0, 1}


class TakeoverWatch:
    """Distinguish our own orders and delayed reports from manual changes."""

    def __init__(self) -> None:
        self._announced: list[tuple[int, int, float]] = []
        self._sent: dict[int, int] = {}
        self._different_since: dict[int, float] = {}
        self._last: dict[int, int] = {}  # reported
        self._before: dict[int, int] = {}  # reported before an order that no report has agreed with yet
        self._repeated: set[int] = set()
        self._paused_until = 0.0

    def _expire(self, now: float) -> None:
        self._announced = [order for order in self._announced if order[2] >= now]

    def about_to_send(self, slider: int, value: int, now: float) -> None:
        self._expire(now)
        self._announced.append((slider, value, now + _ANNOUNCEMENT_S))

    def send_failed(self, slider: int, value: int, now: float) -> None:
        """A failure before outgoing must not consume the owner's next move."""
        order = (slider, value, now + _ANNOUNCEMENT_S)
        if order in self._announced:
            self._announced.remove(order)

    def outgoing(self, slider: int, value: int, now: float) -> bool:
        if slider not in (_POWER, _AIR):
            return False
        self._expire(now)
        if self._sent.get(slider) != value:
            self._different_since.pop(slider, None)
        if slider in self._last:
            self._before[slider] = self._last[slider]
        self._sent[slider] = value
        for i, (target, wanted, _) in enumerate(self._announced):
            if target == slider and _same_setting(wanted, value):
                self._announced.pop(i)
                return False
        return True

    def reported(self, slider: int, value: int | None, now: float) -> bool:
        wanted = self._sent.get(slider)
        agreed = wanted is not None and value is not None and abs(wanted - value) <= 1
        if value is not None:
            self._last[slider] = value
            if agreed or not _same_setting(self._before.get(slider), value):
                # Returning the knob to its old position is still a turn.
                self._before.pop(slider, None)
            if agreed:
                self._repeated.discard(slider)
        if now < self._paused_until or wanted is None or value is None or agreed:
            self._different_since.pop(slider, None)
            return False
        return now - self._different_since.setdefault(slider, now) >= _DISAGREEMENT_S

    def lost(self, slider: int, value: int | None, now: float) -> bool:
        """Whether our last order never arrived and must be sent once more. Ask before 'reported'.

        No report has agreed with it, and the roaster still says what it said before. A hand
        would have set another value. When it happens again, 'reported' counts it as a hand.
        """
        since = self._different_since.get(slider)
        if (value is None or since is None or now - since < _DISAGREEMENT_S or slider in self._repeated
                or abs(self._sent[slider] - value) <= 1 or not _same_setting(self._before.get(slider), value)):
            return False
        self._repeated.add(slider)
        del self._different_since[slider]
        return True

    def unsettled(self, slider: int) -> bool:
        """The roaster reports another value: a late report or a hand, not known yet."""
        return slider in self._different_since

    def pause(self, until: float) -> None:
        """Ignore reports during reconnect. Manual orders still take effect."""
        self._paused_until = max(until, self._paused_until)
        self._different_since.clear()
