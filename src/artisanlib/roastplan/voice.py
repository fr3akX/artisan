#
# ABOUT
# Offline speech and urgent alert beeps for a planned roast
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

"""Use the default local speech engine. A missing or stuck voice must not stop a roast.

A speech engine can wait forever for the computer's speech service. The plan and its
guard run in the window's thread, so the engine lives in a thread of its own. After it
is set up, only signals connected straight to Qt's own slots reach it. A call from Python
would hold Python's lock while the engine is stuck, and stop the window all the same.
"""

from __future__ import annotations

import logging
from threading import Event
from typing import TYPE_CHECKING, Final

from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QLocale, QObject, QThread, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QApplication

if TYPE_CHECKING:
    from PyQt6.QtTextToSpeech import QTextToSpeech

_log = logging.getLogger(__name__)

_SET_UP_S: Final[float] = 5
_CHECK_MS: Final[int] = 500
_MISSED_CHECKS: Final[int] = 2  # no answer for about a second
_CLOSE_MS: Final[int] = 500


class _Speaker(QObject):
    """Find an English voice, then show that the thread still gets through its work."""

    answered = pyqtSignal(int)

    def __init__(self) -> None:
        super().__init__()
        self.done = Event()
        self.engine: QTextToSpeech | None = None

    @pyqtSlot()
    def set_up(self) -> None:
        try:
            self.engine = self._english()
        except Exception:  # pylint: disable=broad-except
            _log.warning('Could not start speech for the roast plan', exc_info=True)
        finally:
            self.done.set()

    @pyqtSlot(int)
    def answer(self, number: int) -> None:
        self.answered.emit(number)

    @staticmethod
    def _english() -> QTextToSpeech | None:
        # This module or the platform plugin may be absent from an installation.
        from PyQt6.QtTextToSpeech import QTextToSpeech

        engine = QTextToSpeech()
        if not engine.engine() or engine.state() == engine.State.Error:
            return None
        if engine.locale().language() != QLocale.Language.English:
            english = next((loc for loc in engine.availableLocales() if loc.language() == QLocale.Language.English), None)
            if english is None:
                return None
            engine.setLocale(english)
        if engine.voice().language() != QLocale.Language.English or not engine.voice().name():
            voice = next((v for v in engine.availableVoices() if v.language() == QLocale.Language.English), None)
            if voice is None:
                return None
            engine.setVoice(voice)
        if (engine.state() != engine.State.Error and engine.voice().name()
                and engine.voice().language() == QLocale.Language.English):
            return engine
        return None


class Voice(QObject):
    _interrupt = pyqtSignal()
    _now = pyqtSignal(str)
    _next = pyqtSignal(str)
    _ask = pyqtSignal(int)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._engine: QTextToSpeech | None = None
        self._stuck = False
        self._asked = 0
        self._answered = 0  # the last request the speech thread got through
        self._missed = 0
        self._urgent_playing = False
        self._checks = QTimer(self)
        self._checks.setInterval(_CHECK_MS)
        self._checks.timeout.connect(self._check)

        self._thread = QThread()
        self._speaker = _Speaker()
        self._speaker.moveToThread(self._thread)
        self._thread.started.connect(self._speaker.set_up)
        self._thread.start()
        if self._speaker.done.wait(_SET_UP_S):
            self._connect()
        else:
            _log.warning('Speech for the roast plan did not start in time')
        app = QCoreApplication.instance()
        if app is not None:
            app.aboutToQuit.connect(self.close)

    def _connect(self) -> None:
        engine = self._speaker.engine
        # Tidying up a stuck engine at exit would hang the program. Leave these to the process.
        for left in (engine, self._speaker, self._thread):
            if left is not None:
                sip.transferto(left, None)  # type: ignore[arg-type]
        if engine is None:
            return
        self._interrupt.connect(engine.stop)
        self._now.connect(engine.say)
        self._next.connect(engine.enqueue)
        self._ask.connect(self._speaker.answer)
        self._speaker.answered.connect(self._answer)
        engine.stateChanged.connect(self._state_changed)
        self._engine = engine

    @pyqtSlot()
    def close(self) -> None:
        self._engine = None
        self._checks.stop()
        self._thread.quit()
        self._thread.wait(_CLOSE_MS)

    def _beep_for_lost_alarm(self) -> None:
        # Playback can fail long after it was asked for.
        if self._urgent_playing:
            self._urgent_playing = False
            QApplication.beep()

    @pyqtSlot()
    def _check(self) -> None:
        # Two checks: a busy window delivers one before the answer that is already here.
        self._missed += 1
        if self._missed >= _MISSED_CHECKS:
            self._checks.stop()
            self._stuck = True
            _log.warning('Speech for the roast plan stopped answering')
            self._beep_for_lost_alarm()

    @pyqtSlot(int)
    def _answer(self, number: int) -> None:
        self._answered = number
        self._missed = 0
        if not self.waiting:
            self._checks.stop()
            self._stuck = False

    def _state_changed(self, state: object) -> None:
        engine = self._engine
        if engine is None:
            return
        if state == engine.State.Ready:
            if not self.waiting:  # otherwise this is about the words before the alarm
                self._urgent_playing = False
        elif state == engine.State.Error:
            self._engine = None
            self._beep_for_lost_alarm()

    @property
    def available(self) -> bool:
        return self._engine is not None and not self._stuck

    @property
    def waiting(self) -> bool:
        return self._answered < self._asked

    @pyqtSlot()
    def start(self) -> None:
        """Announce availability once, when a new plan starts warming up."""
        if self.available:
            self.say(QApplication.translate('RoastPlan', 'Voice is on'), False)

    @pyqtSlot(str, bool)
    def say(self, text: str, urgent: bool) -> None:
        if not self.available:
            # A stuck engine gets no more words. Old countdown numbers must never catch up.
            if urgent:
                QApplication.beep()
            return
        self._asked += 1
        if not self._checks.isActive():
            self._missed = 0
            self._checks.start()
        if urgent:
            self._urgent_playing = True
            self._interrupt.emit()  # clears pending speech too
            self._now.emit(text)
        else:
            self._next.emit(text)
        self._ask.emit(self._asked)
