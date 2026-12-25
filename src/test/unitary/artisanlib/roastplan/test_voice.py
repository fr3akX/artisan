#
# ABOUT
# The plan speaks through a fake, offline speech engine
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

from enum import Enum, auto
import sys
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

from PyQt6.QtCore import QLocale, QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication
import pytest

from artisanlib.roastplan.voice import Voice


@pytest.fixture(scope='module', autouse=True)
def qapp() -> QApplication:
    return cast(QApplication, QApplication.instance() or QApplication([]))


class Engine(QObject):
    stateChanged = pyqtSignal(object)

    class State(Enum):
        Ready = auto()
        Speaking = auto()
        Error = auto()

    class BoundaryHint(Enum):
        Immediate = auto()

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, str]] = []
        self.status = self.State.Ready
        self.locales = [QLocale('fr_FR'), QLocale('en_US')]
        self.selected = self.locales[0]

    def state(self) -> State:
        return self.status

    @staticmethod
    def engine() -> str:
        return 'default'

    def locale(self) -> QLocale:
        return self.selected

    def availableLocales(self) -> list[QLocale]:
        return self.locales

    def setLocale(self, locale: QLocale) -> None:
        self.selected = locale

    def voice(self) -> SimpleNamespace:
        return SimpleNamespace(language=self.selected.language, name=lambda: 'Default')

    def availableVoices(self) -> list[SimpleNamespace]:
        return [self.voice()]

    def setVoice(self, voice: SimpleNamespace) -> None:
        assert voice.language() == QLocale.Language.English

    def say(self, text: str) -> None:
        self.calls.append(('say', text))
        self.status = self.State.Speaking

    def enqueue(self, text: str) -> int:
        self.calls.append(('queue', text))
        return 1

    def stop(self, _hint: BoundaryHint = BoundaryHint.Immediate) -> None:
        self.calls.append(('stop', ''))
        self.status = self.State.Ready


def with_engine(engine: Engine) -> Voice:
    module = SimpleNamespace(QTextToSpeech=lambda _parent: engine)
    with patch.dict(sys.modules, {'PyQt6.QtTextToSpeech': module}):
        return Voice()


def test_default_engine_with_english_voice() -> None:
    engine = Engine()
    voice = with_engine(engine)
    assert voice.available
    assert engine.locale().language() == QLocale.Language.English
    assert not engine.calls
    voice.start()
    assert engine.calls[-1][1] == 'Voice is on'


def test_urgent_interrupts_and_nonurgent_waits() -> None:
    engine = Engine()
    voice = with_engine(engine)
    voice.say('Load now', True)
    voice.say('Off the plan', False)
    assert engine.calls[-2:] == [('say', 'Load now'), ('queue', 'Off the plan')]
    voice.say('Drop now', True)
    assert engine.calls[-2:] == [('stop', ''), ('say', 'Drop now')]


def test_no_engine_beeps_only_for_urgent_text() -> None:
    with patch.dict(sys.modules, {'PyQt6.QtTextToSpeech': None}), patch.object(QApplication, 'beep') as beep:
        voice = Voice()
        assert not voice.available
        voice.say('Off the plan', False)
        voice.say('5', True)
        voice.say('Drop now', True)
        assert beep.call_count == 2


def test_no_english_voice() -> None:
    engine = Engine()
    engine.locales.pop()
    with patch.object(QApplication, 'beep') as beep:
        voice = with_engine(engine)
        assert not voice.available
        voice.say('Drop now', True)
        beep.assert_called_once_with()
    assert not engine.calls


def test_error_after_start_falls_back_to_beeps() -> None:
    engine = Engine()
    voice = with_engine(engine)
    voice.start()
    with patch.object(QApplication, 'beep') as beep:
        engine.status = Engine.State.Error
        engine.stateChanged.emit(engine.status)
        assert not voice.available
        voice.say('Drop now', True)
        voice.say('Off the plan', False)
        beep.assert_called_once_with()


def test_broken_engine_cannot_interrupt_the_session() -> None:
    engine = Engine()
    voice = with_engine(engine)
    with patch.object(engine, 'say', side_effect=RuntimeError('playback failed')), patch.object(QApplication, 'beep') as beep:
        voice.say('Load now', True)
        assert not voice.available
        beep.assert_called_once_with()


def test_async_playback_failure_beeps_for_the_interrupted_alarm() -> None:
    engine = Engine()
    voice = with_engine(engine)
    with patch.object(QApplication, 'beep') as beep:
        voice.say('Drop now', True)
        engine.status = Engine.State.Error
        engine.stateChanged.emit(engine.status)
        assert not voice.available
        beep.assert_called_once_with()
        voice.say('Drop now', True)
        assert beep.call_count == 2


def test_finished_speech_is_not_beeped_again() -> None:
    engine = Engine()
    voice = with_engine(engine)
    with patch.object(QApplication, 'beep') as beep:
        voice.say('Load now', True)
        engine.stateChanged.emit(Engine.State.Ready)
        engine.stateChanged.emit(Engine.State.Error)
        beep.assert_not_called()


def test_empty_default_engine() -> None:
    engine = Engine()
    with patch.object(engine, 'engine', return_value=''), patch.object(QApplication, 'beep') as beep:
        voice = with_engine(engine)
        assert not voice.available
        voice.say('Take over', True)
        beep.assert_called_once_with()
