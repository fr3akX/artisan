#
# ABOUT
# Plan panel cues, control ownership and keyboard focus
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

from collections.abc import Iterator
from dataclasses import replace
from typing import Any, cast
from unittest.mock import Mock

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QWidget
import pytest

from artisanlib.roastplan.follower import Crack
from artisanlib.roastplan.guard import Alarm
from artisanlib.roastplan.panel import PlanPanel
from artisanlib.roastplan.session import Mode, Shown, State
from artisanlib.roastplan.voice import Voice


@pytest.fixture(scope='module', autouse=True)
def qapp() -> QApplication:
    return cast(QApplication, QApplication.instance() or QApplication([]))


@pytest.fixture
def panel() -> Iterator[PlanPanel]:
    window = PlanPanel()
    yield window
    window.hide()
    window.deleteLater()


def reading(state: State = State.PLAN_ROASTING, **changes: Any) -> Shown:
    return replace(Shown(
        state=state, mode=Mode.ROAST, plan_name='Plan A', bt=184.3, planned_bt=185.1, power=57,
        planned_power=55, correction=2, ask_for_crack=False, crack=None, drop_in_s=None,
        alarms=frozenset(), note='', can_resume=False,
    ), **changes)


def words(panel: PlanPanel) -> str:
    QApplication.processEvents()
    labels = [label.text() for label in panel.findChildren(QLabel) if label.isVisible()]
    buttons = [button.text() for button in panel.findChildren(QPushButton) if button.isVisible()]
    return ' '.join(labels + buttons)


def button(panel: PlanPanel, text: str) -> QPushButton:
    return next(b for b in panel.findChildren(QPushButton) if b.text() == text and b.isVisible())


@pytest.mark.parametrize(('state', 'title'), [
    (State.IDLE, 'Plan stopped'),
    (State.WARMING, 'Warming up'),
    (State.LOAD_NOW, 'Load now'),
    (State.PLAN_ROASTING, 'Plan is roasting'),
    (State.YOU_ROASTING, 'You are roasting'),
    (State.NOBODY, 'Nobody is in control: act now'),
    (State.DONE, 'Roast complete'),
])
def test_state(panel: PlanPanel, state: State, title: str) -> None:
    panel.show(reading(state, note='Load now' if state is State.LOAD_NOW else ''))
    assert panel.isVisible()
    text = words(panel)
    assert title in text and 'Plan A' in text
    assert ('Stop plan' in text) == (state not in (State.IDLE, State.DONE))
    assert 'Resume plan' not in text


def test_window_never_takes_the_keyboard(panel: PlanPanel) -> None:
    panel.show(reading(ask_for_crack=True))
    assert panel.isWindow()
    assert panel.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert panel.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus
    assert panel.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert panel.focusPolicy() == Qt.FocusPolicy.NoFocus
    for child in panel.findChildren(QWidget):
        assert child.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert not panel.isModal()


def test_stuck_and_waiting_for_samples_are_not_an_invitation(panel: PlanPanel) -> None:
    note = 'Environment 236.2 °C, target 240 °C.'
    panel.show(reading(State.LOAD_NOW, note=note))
    text = words(panel)
    assert 'Load now' not in text
    assert '184.3' in text and '185.1' in text and note in text
    stuck = 'Beans -8 °C, environment +1 °C from target. You may load anyway.'
    panel.show(reading(State.LOAD_NOW, note=stuck))
    assert stuck in words(panel) and 'Load now' not in words(panel)
    panel.show(reading(State.LOAD_NOW, note='Load now'))
    assert 'Load now' in words(panel)
    panel.show(reading(State.LOAD_NOW, note=note))
    assert 'Load now' not in words(panel)


def test_values_and_correction(panel: PlanPanel) -> None:
    panel.show(reading())
    text = words(panel)
    assert all(value in text for value in ('184.3', '185.1', '−0.8', '57', '55', '+2'))
    panel.show(reading(power=52, correction=-3, bt=185.7))
    text = words(panel)
    assert all(value in text for value in ('+0.6', '52', '55', '−3'))
    assert 'No voice: watch the screen' in text
    panel.show(reading(State.YOU_ROASTING, power=None))
    assert '52' not in words(panel)


def test_difference_matches_the_displayed_precision(panel: PlanPanel) -> None:
    panel.show(reading(bt=134.36, planned_bt=132.54))
    text = words(panel)
    assert '134.4' in text and '132.5' in text and '+1.9' in text


def test_only_watch_is_explicit(panel: PlanPanel) -> None:
    panel.show(reading(State.YOU_ROASTING, mode=Mode.WATCH_ONLY))
    text = words(panel)
    assert 'Only watch' in text and 'You are roasting' in text and '57' in text
    assert 'Resume plan' not in text


def test_crack_then_countdown_then_drop(panel: PlanPanel) -> None:
    presses: list[bool] = []
    panel.crackPressed.connect(lambda: presses.append(True))
    panel.show(reading(ask_for_crack=True, drop_in_s=42))
    crack = button(panel, 'First crack')
    assert crack.height() >= 120
    assert 'Drop in' not in words(panel)
    crack.click()
    assert presses == [True]
    panel.show(reading(drop_in_s=19.25, crack=Crack(251, heard=True)))
    assert 'Drop in' in words(panel)
    assert not crack.isVisible()
    number = next(label for label in panel.findChildren(QLabel) if label.isVisible() and label.text() == '20')
    assert number.font().pixelSize() >= 96
    assert number.fontMetrics().tightBoundingRect('20').height() >= 96
    panel.show(reading(drop_in_s=0.1))
    assert number.text() == '1'
    panel.show(reading(drop_in_s=-5))
    assert 'Drop now' in words(panel) and not number.isVisible()
    panel.show(reading(State.DONE, drop_in_s=-6))
    assert 'Drop now' not in words(panel) and 'Stop plan' not in words(panel)
    button(panel, 'Close').click()
    assert not panel.isVisible()


def test_only_available_controls_are_shown(panel: PlanPanel) -> None:
    actions: list[str] = []
    panel.resumePressed.connect(lambda: actions.append('resume'))
    panel.stopPressed.connect(lambda: actions.append('stop'))
    panel.show(reading(State.NOBODY, can_resume=True, drop_in_s=15))
    button(panel, 'Resume plan').click()
    panel.show(reading(State.YOU_ROASTING, can_resume=False))
    assert 'Resume plan' not in words(panel)
    button(panel, 'Stop plan').click()
    assert actions == ['resume', 'stop']


def test_overdue_warns_without_asking_an_owner_to_take_over_twice(panel: PlanPanel) -> None:
    alarms = frozenset({Alarm.OVERDUE})
    panel.show(reading(alarms=alarms))
    assert 'First crack is overdue. Take over.' in words(panel)
    panel.show(reading(State.YOU_ROASTING, alarms=alarms))
    assert 'First crack is overdue.' in words(panel)
    assert 'Take over' not in words(panel)


def test_alarms_are_visible_alongside_the_countdown(panel: PlanPanel) -> None:
    panel.show(reading(State.NOBODY, alarms=frozenset({Alarm.CONNECTION_LOST, Alarm.NO_READING}),
                       drop_in_s=7, note='Take over'))
    text = words(panel)
    assert 'Connection lost' in text and 'No reading' in text and '7' in text
    assert '184.3' not in text and 'Power 57' not in text
    panel.show(reading(State.YOU_ROASTING, alarms=frozenset({Alarm.TOO_HOT}), drop_in_s=0))
    text = words(panel)
    assert 'Too hot' in text and 'Drop now' in text
    assert 'heat is off' not in text.lower()
    assert 'Connection lost' not in text


def test_long_name_is_plain_text_and_does_not_push_controls_offscreen(panel: PlanPanel) -> None:
    panel.show(reading(ask_for_crack=True))
    width = panel.width()
    panel.show(reading(plan_name='<b>' + 'W' * 74 + '</b>', ask_for_crack=True))
    assert '<b>' in words(panel)
    assert panel.width() == width
    assert button(panel, 'First crack').width() > 0


def test_voice_is_announced_once_per_start() -> None:
    voice = Mock(spec=Voice)
    voice.available = True
    window = PlanPanel(voice=voice)
    try:
        window.show(reading(State.WARMING))
        window.show(reading(State.WARMING, bt=188.5))
        window.show(reading())
        voice.start.assert_called_once_with()
        assert 'No voice' not in words(window)
        voice.available = False
        window.show(reading(bt=188))
        assert 'No voice: watch the screen' in words(window)
        window.show(reading(State.DONE))
        window.show(reading(State.WARMING))
        assert voice.start.call_count == 2
    finally:
        window.hide()
        window.deleteLater()


def test_first_crack_button_cannot_mask_drop_now(panel: PlanPanel) -> None:
    panel.show(reading(ask_for_crack=True, drop_in_s=0))
    text = words(panel)
    assert 'Drop now' in text and 'First crack' not in text


def test_numbers_fit_the_longest_countdown(panel: PlanPanel) -> None:
    panel.show(reading(drop_in_s=300))
    assert '300' in words(panel)
    digits = panel.findChild(QLabel, 'seconds')
    assert digits.fontMetrics().horizontalAdvance('300') <= digits.width()
    assert digits.height() >= digits.fontMetrics().height()


def cue(panel: PlanPanel) -> str:
    """What fills the lower half, if it is large enough to read across the room."""
    QApplication.processEvents()
    label = panel.findChild(QLabel, 'cue')
    if not label.isVisible():
        return ''
    assert label.height() >= 120
    assert label.font().pixelSize() >= 60
    assert label.fontMetrics().horizontalAdvance(label.text()) <= label.width()
    return label.text()


def test_what_to_do_now_is_large(panel: PlanPanel) -> None:
    panel.show(reading(State.WARMING))
    assert cue(panel) == ''
    panel.show(reading(State.LOAD_NOW, note='Environment 236.2 °C, target 240 °C.'))
    assert cue(panel) == ''
    panel.show(reading(State.LOAD_NOW, note='Load now'))
    assert cue(panel) == 'Load now'
    panel.show(reading())
    assert cue(panel) == ''
    panel.show(reading(State.NOBODY, note='Take over'))
    assert cue(panel) == 'Take over'
    assert words(panel).count('Take over') == 1
    panel.show(reading(State.NOBODY, drop_in_s=12, alarms=frozenset({Alarm.CONNECTION_LOST})))
    assert cue(panel) == '' and 'Drop in' in words(panel)
    panel.show(reading(State.NOBODY, drop_in_s=-1))
    assert cue(panel) == 'Drop now'
    panel.show(reading(State.IDLE))
    assert cue(panel) == ''


def test_every_state_has_a_title_of_the_same_size(panel: PlanPanel) -> None:
    title = panel.findChild(QLabel, 'title')
    for state in State:
        panel.show(reading(state))
        QApplication.processEvents()
        assert title.font().pixelSize() == 34
        lines = title.fontMetrics().boundingRect(title.rect(), int(Qt.TextFlag.TextWordWrap), title.text())
        assert lines.height() <= title.height() and lines.width() <= title.width()


def test_the_window_stays_on_the_screen_when_it_grows(panel: PlanPanel) -> None:
    panel.show(reading())
    monitor = panel.screen()
    assert monitor is not None
    screen = monitor.availableGeometry()
    panel.move(screen.right() - 100, screen.bottom() - panel.height())
    panel.show(reading(drop_in_s=0))
    QApplication.processEvents()
    assert screen.contains(panel.frameGeometry())
    # It is left alone where the owner put it.
    panel.move(screen.left() + 40, screen.top() + 50)
    panel.show(reading(drop_in_s=-1))
    assert (panel.x(), panel.y()) == (screen.left() + 40, screen.top() + 50)
