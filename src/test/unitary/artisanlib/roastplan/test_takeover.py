#
# ABOUT
# Tests for manual control during a planned roast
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

from artisanlib.roastplan.takeover import TakeoverWatch

POWER = 3
AIR = 0


def test_own_orders_are_not_a_takeover() -> None:
    watch = TakeoverWatch()
    watch.about_to_send(POWER, 55, 1)
    watch.about_to_send(AIR, 70, 1)
    assert not watch.outgoing(AIR, 70, 1.4)
    assert not watch.outgoing(POWER, 55, 1.4)


def test_a_slider_move_is() -> None:
    watch = TakeoverWatch()
    watch.about_to_send(POWER, 55, 0)
    assert watch.outgoing(POWER, 45, 0)
    assert watch.outgoing(AIR, 55, 0)
    assert not watch.outgoing(1, 50, 0)


def test_an_old_announcement_does_not_cover_a_later_move() -> None:
    watch = TakeoverWatch()
    watch.about_to_send(POWER, 50, 0)
    assert watch.outgoing(POWER, 50, 6)


def test_the_same_value_twice_needs_two_announcements() -> None:
    watch = TakeoverWatch()
    watch.about_to_send(AIR, 60, 0)
    assert not watch.outgoing(AIR, 60, 5)
    assert watch.outgoing(AIR, 60, 5)
    watch.about_to_send(AIR, 70, 6)
    watch.about_to_send(AIR, 70, 7)
    assert not watch.outgoing(AIR, 70, 8)
    assert not watch.outgoing(AIR, 70, 9)


def test_late_echo_is_not() -> None:
    watch = TakeoverWatch()
    watch.outgoing(POWER, 55, 0)
    watch.outgoing(POWER, 60, 1)
    assert not watch.reported(POWER, 55, 1)
    assert not watch.reported(POWER, 55, 3)
    assert not watch.reported(POWER, 60, 4)
    assert not watch.reported(POWER, 55, 5)


def test_one_for_zero_is_not() -> None:
    watch = TakeoverWatch()
    watch.about_to_send(POWER, 0, 0)
    assert not watch.outgoing(POWER, 1, 0)
    assert not watch.reported(POWER, 0, 1)
    assert not watch.reported(POWER, 0, 5)


def test_a_turned_knob_is() -> None:
    watch = TakeoverWatch()
    assert not watch.reported(POWER, 40, 0)
    assert not watch.reported(POWER, 40, 4)
    watch.outgoing(POWER, 55, 5)
    assert not watch.reported(POWER, 40, 6)
    assert not watch.reported(AIR, 60, 7)
    assert not watch.reported(POWER, 40, 8.9)
    assert watch.reported(POWER, 40, 9)


def test_missing_or_close_reports_break_a_disagreement() -> None:
    watch = TakeoverWatch()
    watch.outgoing(AIR, 55, 0)
    for t, value in enumerate((40, 40, None, 40, 40, 56, 40, 40, 40)):
        assert not watch.reported(AIR, value, t)
    assert watch.reported(AIR, 40, 9)


def test_paused_after_reconnect() -> None:
    watch = TakeoverWatch()
    watch.outgoing(AIR, 60, 0)
    assert not watch.reported(AIR, 40, 0)
    watch.pause(10)
    assert not watch.reported(AIR, 40, 6)
    assert not watch.reported(AIR, 40, 10)
    assert watch.reported(AIR, 40, 13)


def test_manual_commands_still_take_over_during_a_pause() -> None:
    watch = TakeoverWatch()
    watch.pause(10)
    assert watch.outgoing(POWER, 0, 1)


def test_an_order_that_never_arrived_is_lost_once() -> None:
    watch = TakeoverWatch()
    assert not watch.reported(POWER, 40, 0)
    watch.outgoing(POWER, 55, 1)
    for t in (1, 2, 3.9):
        assert not watch.lost(POWER, 40, t)
        assert not watch.reported(POWER, 40, t)
    assert watch.lost(POWER, 40, 4)
    assert not watch.unsettled(POWER)
    watch.outgoing(POWER, 55, 4)
    for t in (4, 5, 6.9):
        assert not watch.lost(POWER, 40, t)
        assert not watch.reported(POWER, 40, t)
    assert not watch.lost(POWER, 40, 7)
    assert watch.reported(POWER, 40, 7)


def test_a_confirmed_order_is_never_lost() -> None:
    watch = TakeoverWatch()
    watch.reported(AIR, 60, 0)
    watch.outgoing(AIR, 70, 1)
    watch.reported(AIR, 70, 2)
    for t in range(3, 6):  # the owner turns it back to where it was
        assert not watch.lost(AIR, 60, t)
        assert not watch.reported(AIR, 60, t)
    assert not watch.lost(AIR, 60, 6)
    assert watch.reported(AIR, 60, 6)


def test_another_value_than_before_is_a_hand() -> None:
    watch = TakeoverWatch()
    watch.reported(POWER, 40, 0)
    watch.outgoing(POWER, 55, 1)
    watch.reported(POWER, 45, 2)
    assert not watch.lost(POWER, 45, 5)
    assert watch.reported(POWER, 45, 5)


@pytest.mark.parametrize(('first', 'last'), [(40, 41), (45, 40), (41, 40)])
def test_a_knob_move_during_the_three_seconds_rules_out_a_retry(first: int, last: int) -> None:
    watch = TakeoverWatch()
    watch.reported(POWER, 40, 0)
    watch.about_to_send(POWER, 55, 1)
    assert not watch.outgoing(POWER, 55, 1)
    assert not watch.reported(POWER, first, 2)
    assert not watch.lost(POWER, last, 5)
    assert watch.reported(POWER, last, 5)


def test_an_agreeing_report_at_the_deadline_wins_over_a_retry() -> None:
    watch = TakeoverWatch()
    watch.reported(POWER, 40, 0)
    watch.outgoing(POWER, 42, 1)
    watch.reported(POWER, 40, 2)
    assert not watch.lost(POWER, 41, 5)
    assert not watch.reported(POWER, 41, 5)
    assert not watch.unsettled(POWER)


def test_zero_and_one_are_the_same_previous_setting_and_a_confirmation_allows_a_later_retry() -> None:
    watch = TakeoverWatch()
    watch.reported(POWER, 0, 0)
    watch.outgoing(POWER, 50, 1)
    watch.reported(POWER, 1, 2)
    assert watch.lost(POWER, 1, 5)
    watch.outgoing(POWER, 50, 5)
    watch.reported(POWER, 50, 6)
    watch.outgoing(POWER, 60, 7)
    watch.reported(POWER, 50, 8)
    assert watch.lost(POWER, 50, 11)
