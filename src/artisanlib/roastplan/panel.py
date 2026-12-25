#
# ABOUT
# The always-visible, non-activating panel for a planned roast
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

"""A window to read across the roasting bench. All decisions belong to the session."""

from __future__ import annotations

import logging
from math import ceil, isfinite
from typing import TYPE_CHECKING, Final, override

from PyQt6.QtCore import Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QColor, QFont, QPainter, QPalette, QPen, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from artisanlib.roastplan.guard import Alarm
from artisanlib.roastplan.session import Mode, Say, Shown, State

if TYPE_CHECKING:
    from artisanlib.roastplan.voice import Voice

_log = logging.getLogger(__name__)

_WIDTH: Final = 540
_CUE_SIZE: Final = 80  # what to do now, to be read from two metres away
_DROP_COLOUR: Final = '#b51724'
_ACTIVE: Final = frozenset({State.WARMING, State.LOAD_NOW, State.PLAN_ROASTING, State.YOU_ROASTING, State.NOBODY})
_TITLES: Final = {
    State.IDLE: ('Plan stopped', '#475569'),
    State.WARMING: ('Warming up', '#924509'),
    State.LOAD_NOW: ('Load now', '#006779'),
    State.PLAN_ROASTING: ('Plan is roasting', '#086445'),
    State.YOU_ROASTING: ('You are roasting', '#1354a1'),
    State.NOBODY: ('Nobody is in control: act now', '#ad1927'),
    State.DONE: ('Roast complete', '#5441a0'),
}
_MODES: Final = {
    Mode.ROAST: 'Roast',
    Mode.WATCH_ONLY: 'Only watch',
    Mode.TUNING_1: 'Tuning batch 1',
    Mode.TUNING_2: 'Tuning batch 2',
    Mode.TUNING_3: 'Tuning batch 3',
}
_ALARMS: Final = {
    Alarm.TOO_HOT: 'Too hot. Check the heat.',
    Alarm.LATE_DROP: 'Drop the beans.',
    Alarm.CONNECTION_LOST: 'Connection lost. The heat may still be on.',
    Alarm.NO_READING: 'No reading. Take over.',
    Alarm.FOLLOWER_FAILED: 'The plan is not responding. Take over.',
    Alarm.OVERDUE: 'First crack is overdue. Take over.',
    Alarm.NOBODY_LOADED: 'Nobody has loaded.',
}


def _tr(text: str) -> str:
    return QApplication.translate('RoastPlan', text)


def _font(widget: QWidget, size: int, bold: bool = True) -> None:
    font = widget.font()
    font.setPixelSize(size)
    font.setWeight(QFont.Weight.Bold if bold else QFont.Weight.Medium)
    widget.setFont(font)


def _label(name: str, size: int, *, bold: bool = True, wrap: bool = False) -> QLabel:
    label = QLabel()
    label.setObjectName(name)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    label.setWordWrap(wrap)
    _font(label, size, bold)
    return label


def _button(text: str, name: str, size: int = 16) -> QPushButton:
    button = QPushButton(_tr(text))
    button.setObjectName(name)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setAutoDefault(False)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setMinimumHeight(44)
    _font(button, size)
    return button


def _symbol(state: State) -> QPixmap:
    """A shape as well as a colour identifies who has the roaster."""
    image = QPixmap(96, 96)
    image.setDevicePixelRatio(2)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor('white'), 2.8)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    line = painter.drawLine
    if state is State.NOBODY:
        line(24, 4, 2, 42)
        line(2, 42, 46, 42)
        line(46, 42, 24, 4)
        line(24, 18, 24, 28)
        line(24, 34, 24, 35)
    else:
        painter.drawEllipse(3, 3, 42, 42)
        if state is State.WARMING:
            painter.drawEllipse(19, 26, 10, 10)
            line(24, 12, 24, 26)
            line(30, 15, 33, 15)
            line(30, 20, 32, 20)
        elif state is State.LOAD_NOW:
            line(24, 13, 24, 28)
            line(16, 21, 24, 29)
            line(24, 29, 32, 21)
            line(15, 35, 33, 35)
        elif state is State.PLAN_ROASTING:
            line(11, 28, 17, 28)
            line(17, 28, 22, 16)
            line(22, 16, 27, 32)
            line(27, 32, 32, 22)
            line(32, 22, 37, 22)
        elif state is State.YOU_ROASTING:
            painter.drawEllipse(18, 11, 12, 12)
            painter.drawArc(12, 28, 24, 19, 16 * 10, 16 * 160)
        elif state is State.DONE:
            line(13, 24, 21, 32)
            line(21, 32, 35, 17)
        else:
            painter.drawRect(17, 17, 14, 14)
    painter.end()
    return image


def _degrees(value: float | None) -> str:
    return '—' if value is None or not isfinite(value) else f'{value:.1f}'


def _signed(value: int | float) -> str:
    if isinstance(value, int):
        return f'{value:+d}'.replace('-', '−') if value else '0'
    value = round(value, 1)
    return f'{value:+.1f}'.replace('-', '−') if value else '0.0'


class PlanPanel(QWidget):
    """Show session snapshots without stealing focus from Artisan's roast controls."""

    crackPressed = pyqtSignal()
    resumePressed = pyqtSignal()
    stopPressed = pyqtSignal()

    def __init__(self, parent: QWidget | None = None, *, voice: Voice | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus | Qt.WindowType.CustomizeWindowHint
                         | Qt.WindowType.WindowTitleHint)
        self.setWindowTitle(_tr('Roast plan'))
        self.setObjectName('planPanel')
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedWidth(_WIDTH)
        self._voice = voice
        self._active = False
        self._style_key: tuple[bool, str] | None = None
        self._state: State | None = None

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        self._symbol = QLabel()
        self._title = _label('title', 34, wrap=True)
        self._subtitle = _label('plan', 17, bold=False)
        self._make_header()

        self._measurements = QFrame()
        self._bt = _label('bt', 41)
        self._target = _label('target', 41)
        self._difference = _label('difference', 41)
        self._planned_title = _label('caption', 15)
        self._power_row = QFrame()
        self._power = _label('power', 21)
        self._bar = QProgressBar()
        self._correction = _label('correction', 16, bold=False)
        self._make_readings()
        self._message = _label('message', 19, wrap=True)
        self._alarm = _label('alarm', 21, wrap=True)
        self._layout.addWidget(self._message)
        self._layout.addWidget(self._alarm)

        self._crack = _button('First crack', 'crack', 45)
        self._countdown = QFrame()
        self._seconds = _label('seconds', 132)
        self._cue = _label('cue', _CUE_SIZE)
        self._make_cues()

        self._silent = _label('silent', 17)
        self._stop = _button('Stop plan', 'stop')
        self._resume = _button('Resume plan', 'resume')
        self._close = _button('Close', 'close')
        self._make_footer()

    def _make_header(self) -> None:
        header = QFrame()
        header.setObjectName('status')
        row = QHBoxLayout(header)
        row.setContentsMargins(20, 13, 20, 13)
        row.setSpacing(16)
        self._symbol.setFixedSize(48, 48)
        row.addWidget(self._symbol)
        column = QVBoxLayout()
        column.setSpacing(1)
        self._subtitle.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        for label in (self._title, self._subtitle):
            label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            column.addWidget(label)
        row.addLayout(column, 1)
        self._layout.addWidget(header)

    def _make_readings(self) -> None:
        grid = QHBoxLayout(self._measurements)
        grid.setContentsMargins(12, 17, 12, 15)
        grid.setSpacing(0)
        for i, (caption, value) in enumerate((
                (_label('caption', 15), self._bt), (self._planned_title, self._target),
                (_label('caption', 15), self._difference))):
            if i:
                separator = QFrame()
                separator.setObjectName('separator')
                separator.setFixedWidth(1)
                grid.addWidget(separator)
            caption.setText((_tr('Beans °C'), _tr('Plan °C'), _tr('Difference °C'))[i])
            column = QVBoxLayout()
            column.setSpacing(2)
            column.addWidget(caption)
            column.addWidget(value)
            grid.addLayout(column, 1)
        self._layout.addWidget(self._measurements)

        self._power_row.setObjectName('powerRow')
        row = QHBoxLayout(self._power_row)
        row.setContentsMargins(20, 11, 20, 11)
        row.setSpacing(16)
        self._bar.setRange(0, 100)
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(10)
        row.addWidget(self._power)
        row.addWidget(self._bar, 1)
        row.addWidget(self._correction)
        self._layout.addWidget(self._power_row)

    def _make_cues(self) -> None:
        # A 96 px font does not give 96 px figures. Measure the actual
        # glyphs, which depend on the platform's default UI typeface.
        height = min(self._seconds.fontMetrics().tightBoundingRect(c).height() for c in '0123456789')
        if 0 < height < 96:
            _font(self._seconds, ceil(132 * 97 / height))
        cue_height = self._seconds.fontMetrics().height() + 8
        self._crack.setMinimumHeight(cue_height)
        self._crack.clicked.connect(self.crackPressed)
        self._layout.addWidget(self._crack)
        self._countdown.setObjectName('countdown')
        row = QHBoxLayout(self._countdown)
        row.setContentsMargins(16, 4, 16, 4)
        row.setSpacing(15)
        caption = _label('untilDrop', 30)
        caption.setText(_tr('Drop in'))
        units = _label('secondsUnit', 30)
        units.setText(_tr('s'))
        row.addStretch()
        row.addWidget(caption)
        row.addWidget(self._seconds)
        row.addWidget(units)
        row.addStretch()
        self._layout.addWidget(self._countdown)
        self._cue.setMinimumHeight(cue_height)
        self._layout.addWidget(self._cue)

    def _make_footer(self) -> None:
        self._silent.setText(_tr('No voice: watch the screen'))
        self._layout.addWidget(self._silent)
        footer = QFrame()
        footer.setObjectName('footer')
        row = QHBoxLayout(footer)
        row.setContentsMargins(18, 12, 18, 12)
        self._stop.clicked.connect(self.stopPressed)
        self._resume.clicked.connect(self.resumePressed)
        self._close.clicked.connect(self.close)
        row.addWidget(self._stop)
        row.addStretch()
        row.addWidget(self._resume)
        row.addWidget(self._close)
        self._layout.addWidget(footer)

    @override
    @pyqtSlot(object)
    def show(self, shown: Shown | None = None) -> None:
        try:
            if shown is not None:
                self._update(shown)
            if not self.isVisible():
                super().show()
        except Exception:  # pylint: disable=broad-except
            # An unhandled Qt exception would open a modal window during a roast.
            _log.exception('Could not display roast plan')

    def _update(self, shown: Shown) -> None:
        state = shown.state
        if state is State.WARMING and not self._active and self._voice is not None:
            self._voice.start()
        self._active = state in _ACTIVE
        self._header(shown)
        self._readings(shown)

        note = shown.note
        if not self._active and not note and shown.crack is not None:
            at = round(shown.crack.at_s)
            description = 'First crack tapped at {0}:{1:02d}' if shown.crack.heard else 'First crack predicted at {0}:{1:02d}'
            note = _tr(description).format(at // 60, at % 60)
        if note in (_tr(Say.LOAD_NOW.value), _tr(Say.TAKE_OVER.value)):
            note = ''  # said in large letters below
        self._message.setText(note)
        self._message.setVisible(bool(note))
        alerts = [
            _tr(Say.OVERDUE_MANUAL.value if alarm is Alarm.OVERDUE and shown.state is State.YOU_ROASTING else text)
            for alarm, text in _ALARMS.items() if alarm in shown.alarms
        ]
        self._alarm.setText('\n'.join(alerts))
        self._alarm.setVisible(self._active and bool(alerts))

        remaining = shown.drop_in_s if self._active else None
        due = remaining is not None and remaining <= 0
        asking = self._active and shown.ask_for_crack and not due
        counting = remaining is not None and not asking and not due
        self._crack.setVisible(asking)
        self._countdown.setVisible(counting)
        self._show_cue(shown, due=due, free=not asking and not counting)
        if counting and remaining is not None:
            self._seconds.setText(str(ceil(remaining)))
        self._silent.setVisible(self._active and (self._voice is None or not self._voice.available))
        self._stop.setVisible(self._active)
        self._resume.setVisible(self._active and shown.can_resume)
        self._close.setVisible(not self._active)
        self._layout.activate()
        self.resize(_WIDTH, self._layout.totalHeightForWidth(_WIDTH))
        self._keep_on_screen()

    def _show_cue(self, shown: Shown, *, due: bool, free: bool) -> None:
        text, colour = '', _DROP_COLOUR
        if due:
            text = _tr(Say.DROP_NOW.value)
        elif free and shown.state is State.NOBODY:
            text = _tr(Say.TAKE_OVER.value)
        elif free and shown.state is State.LOAD_NOW and shown.note == _tr(Say.LOAD_NOW.value):
            text, colour = _tr(Say.LOAD_NOW.value), _TITLES[State.LOAD_NOW][1]
        if text and self._cue.text() != text:
            self._cue.setText(text)
            self._cue.setStyleSheet(f'background: {colour}; color: white;')
            _font(self._cue, _CUE_SIZE)
            width = self._cue.fontMetrics().horizontalAdvance(text)
            if width > _WIDTH - 24:  # in another language
                _font(self._cue, _CUE_SIZE * (_WIDTH - 24) // width)
        self._cue.setVisible(bool(text))

    def _keep_on_screen(self) -> None:
        """The window grows downwards, and what it grows by is what matters."""
        screen = self.screen()
        if screen is None:
            return
        free = screen.availableGeometry()
        frame = self.frameGeometry()
        x = max(free.left(), min(frame.left(), free.right() + 1 - frame.width()))
        y = max(free.top(), min(frame.top(), free.bottom() + 1 - frame.height()))
        if (x, y) != (frame.left(), frame.top()):
            self.move(x, y)

    def _header(self, shown: Shown) -> None:
        state = shown.state
        title, colour = _TITLES[state]
        if state is State.LOAD_NOW and shown.note != _tr(Say.LOAD_NOW.value):
            # START is already on while waiting for enough samples or a stuck warm-up.
            state = State.WARMING
            title, colour = 'Waiting to load', _TITLES[state][1]
        elif state is State.WARMING and shown.mode is Mode.WATCH_ONLY:
            state = State.YOU_ROASTING
            title, colour = 'Only watching', _TITLES[state][1]

        if state is not self._state:
            self._symbol.setPixmap(_symbol(state))
            self._state = state
        self._style(colour)
        text = _tr(title)
        if self._title.text() != text:
            self._title.setText(text)
        name = ' '.join(shown.plan_name.split())
        subtitle = _tr(_MODES[shown.mode]) + '   ·   ' + name
        self._subtitle.setText(self._subtitle.fontMetrics().elidedText(subtitle, Qt.TextElideMode.ElideRight, _WIDTH - 106))

    def _readings(self, shown: Shown) -> None:
        warming = shown.state in (State.WARMING, State.LOAD_NOW)
        self._measurements.setVisible(self._active)
        self._planned_title.setText(_tr('Start °C') if warming else _tr('Plan °C'))
        stale = Alarm.CONNECTION_LOST in shown.alarms or Alarm.NO_READING in shown.alarms
        self._bt.setText(_degrees(None if stale else shown.bt))
        self._target.setText(_degrees(shown.planned_bt))
        delta = '—'
        if not stale and shown.bt is not None and shown.planned_bt is not None:
            difference = round(shown.bt, 1) - round(shown.planned_bt, 1)
            if isfinite(difference):
                delta = _signed(difference)
        self._difference.setText(delta)

        following = shown.state is State.PLAN_ROASTING or shown.mode is Mode.WATCH_ONLY
        self._power_row.setVisible(self._active and not warming and following and not stale and shown.power is not None)
        if shown.power is not None:
            title = 'Plan power {0}' if shown.mode is Mode.WATCH_ONLY else 'Power {0}'
            self._power.setText(_tr(title).format(shown.power))
            self._bar.setValue(shown.power)
            correction = ''
            if shown.planned_power is not None:
                correction = _tr('Plan {0}   ·   Correction {1}').format(shown.planned_power, _signed(shown.correction))
            self._correction.setText(correction)

    def _style(self, colour: str) -> None:
        hints = QApplication.styleHints()
        dark = ((hints is not None and hints.colorScheme() == Qt.ColorScheme.Dark)
                or QApplication.palette().color(QPalette.ColorRole.Window).lightness() < 128)
        if self._style_key == (dark, colour):
            return
        self._style_key = dark, colour
        paper, ink = ('#191f27', '#f7f9fc') if dark else ('#ffffff', '#152032')
        muted, line = ('#c2cedc', '#404d5d') if dark else ('#45566b', '#d2dbe4')
        shade, accent = ('#242d38', '#73e6b5') if dark else ('#f2f6fa', '#087652')
        self.setStyleSheet(f"""
            QWidget#planPanel {{ background: {paper}; }}
            QLabel {{ background: transparent; color: {ink}; }}
            QFrame#status {{ background: {colour}; }}
            QFrame#status QLabel {{ color: white; }}
            QLabel#caption {{ color: {muted}; }}
            QFrame#separator {{ background: {line}; }}
            QFrame#powerRow, QFrame#footer {{ background: {shade}; border-top: 1px solid {line}; }}
            QProgressBar {{ border: 0; border-radius: 5px; background: {line}; }}
            QProgressBar::chunk {{ border-radius: 5px; background: {accent}; }}
            QLabel#message {{ padding: 11px 18px; border-top: 1px solid {line}; }}
            QLabel#alarm {{ background: #ffe0db; color: #861c14; padding: 12px 18px; }}
            QFrame#countdown {{ background: #101f33; }}
            QFrame#countdown QLabel {{ color: #ffffff; }}
            QLabel#silent {{ background: #ffe6ac; color: #643600; padding: 7px; }}
            QPushButton {{ color: {ink}; border: 1px solid {muted}; border-radius: 7px;
                background: {paper}; padding: 0 18px; }}
            QPushButton:hover {{ background: {line}; }}
            QPushButton:pressed {{ background: {muted}; color: {paper}; }}
            QPushButton#resume {{ background: #086445; color: white; border: 1px solid #228560; }}
            QPushButton#resume:hover {{ background: #087c56; }}
            QPushButton#resume:pressed {{ background: #074c36; }}
            QPushButton#crack {{ color: #241700; border: 0; border-bottom: 5px solid #ac6800;
                background: #ffbf36; border-radius: 0; }}
            QPushButton#crack:hover {{ background: #ffce63; }}
            QPushButton#crack:pressed {{ background: #eba318; border-bottom-width: 1px; }}
        """)
