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


class TakeoverWatch:
    """Distinguish our own orders and delayed reports from manual changes."""

    def __init__(self) -> None:
        self._announced: list[tuple[int, int, float]] = []
        self._sent: dict[int, int] = {}
        self._different_since: dict[int, float] = {}
        self._paused_until = 0.0

    def _expire(self, now: float) -> None:
        self._announced = [order for order in self._announced if order[2] >= now]

    def about_to_send(self, slider: int, value: int, now: float) -> None:
        self._expire(now)
        self._announced.append((slider, value, now + _ANNOUNCEMENT_S))

    def outgoing(self, slider: int, value: int, now: float) -> bool:
        if slider not in (_POWER, _AIR):
            return False
        self._expire(now)
        if self._sent.get(slider) != value:
            self._different_since.pop(slider, None)
        self._sent[slider] = value
        for i, (target, wanted, _) in enumerate(self._announced):
            if target == slider and (wanted == value or {wanted, value} == {0, 1}):
                self._announced.pop(i)
                return False
        return True

    def reported(self, slider: int, value: int | None, now: float) -> bool:
        wanted = self._sent.get(slider)
        if now < self._paused_until or wanted is None or value is None or abs(wanted - value) <= 1:
            self._different_since.pop(slider, None)
            return False
        return now - self._different_since.setdefault(slider, now) >= _DISAGREEMENT_S

    def unsettled(self, slider: int) -> bool:
        """The roaster reports another value: a late report or a hand, not known yet."""
        return slider in self._different_since

    def pause(self, until: float) -> None:
        """Ignore reports during reconnect. Manual orders still take effect."""
        self._paused_until = max(until, self._paused_until)
        self._different_since.clear()
