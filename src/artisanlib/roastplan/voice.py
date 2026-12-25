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

"""Use the default local speech engine. A missing voice must not stop a roast."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PyQt6.QtCore import QLocale, QObject, pyqtSlot
from PyQt6.QtWidgets import QApplication

if TYPE_CHECKING:
    from PyQt6.QtTextToSpeech import QTextToSpeech

_log = logging.getLogger(__name__)


class Voice(QObject):
    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._engine: QTextToSpeech | None = None
        self._urgent_playing = False
        try:
            # This module or the platform plugin may be absent from an installation.
            from PyQt6.QtTextToSpeech import QTextToSpeech

            engine = QTextToSpeech(self)
            if not engine.engine() or engine.state() == engine.State.Error:
                return
            if engine.locale().language() != QLocale.Language.English:
                english = next((loc for loc in engine.availableLocales() if loc.language() == QLocale.Language.English), None)
                if english is None:
                    return
                engine.setLocale(english)
            if engine.voice().language() != QLocale.Language.English or not engine.voice().name():
                voice = next((v for v in engine.availableVoices() if v.language() == QLocale.Language.English), None)
                if voice is None:
                    return
                engine.setVoice(voice)
            if (engine.state() != engine.State.Error and engine.voice().name()
                    and engine.voice().language() == QLocale.Language.English):
                engine.stateChanged.connect(self._state_changed)
                self._engine = engine
        except Exception:  # pylint: disable=broad-except
            _log.warning('Could not start speech for the roast plan', exc_info=True)

    def _state_changed(self, state: object) -> None:
        engine = self._engine
        if engine is None:
            return
        if state == engine.State.Ready:
            self._urgent_playing = False
        elif state == engine.State.Error:
            self._engine = None
            # Playback can fail after say() has already returned.
            if self._urgent_playing:
                self._urgent_playing = False
                QApplication.beep()

    @property
    def available(self) -> bool:
        return self._engine is not None

    @pyqtSlot()
    def start(self) -> None:
        """Announce availability once, when a new plan starts warming up."""
        if self.available:
            self.say(QApplication.translate('RoastPlan', 'Voice is on'), False)

    @pyqtSlot(str, bool)
    def say(self, text: str, urgent: bool) -> None:
        engine = self._engine
        if engine is not None:
            try:
                if engine.state() == engine.State.Error:
                    self._engine = None
                elif urgent:
                    # Clear pending speech too. Old countdown numbers must never catch up.
                    self._urgent_playing = False
                    engine.stop(engine.BoundaryHint.Immediate)
                    if self._engine is not None:
                        self._urgent_playing = True
                        engine.say(text)
                        return
                elif engine.enqueue(text) < 0:
                    self._engine = None
            except Exception:  # pylint: disable=broad-except
                _log.exception('Speech failed during a planned roast')
                self._urgent_playing = False
                self._engine = None
        if urgent and not self.available:
            QApplication.beep()
