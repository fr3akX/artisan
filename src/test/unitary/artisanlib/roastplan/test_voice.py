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

from collections.abc import Callable, Iterator
from enum import Enum, auto
import sys
import threading
import time
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock, patch

from PyQt6.QtCore import QLocale, QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication
import pytest

from artisanlib.roastplan.voice import Voice

_voices: list[Voice] = []


@pytest.fixture(scope='module', autouse=True)
def qapp() -> QApplication:
    return cast(QApplication, QApplication.instance() or QApplication([]))


@pytest.fixture(autouse=True)
def beep() -> Iterator[Mock]:
    with patch.object(QApplication, 'beep') as beeping:
        yield beeping
        while _voices:
            _voices.pop().close()


class Engine(QObject):
    stateChanged = pyqtSignal(object)

    class State(Enum):
        Ready = auto()
        Speaking = auto()
        Error = auto()

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, str]] = []
        self.threads: set[int] = {threading.get_ident()}
        self.stuck = threading.Event()  # set: the speech service has stopped answering
        self.freed = threading.Event()
        self.name = 'default'
        self.status = self.State.Ready
        self.locales = [QLocale('fr_FR'), QLocale('en_US')]
        self.selected = self.locales[0]

    def state(self) -> State:
        return self.status

    def engine(self) -> str:
        return self.name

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

    def _asked(self, what: str, text: str = '') -> None:
        self.threads.add(threading.get_ident())
        if self.stuck.is_set():
            self.freed.wait(4)
        self.calls.append((what, text))

    def say(self, text: str) -> None:
        self._asked('say', text)
        self.status = self.State.Speaking
        self.stateChanged.emit(self.status)

    def enqueue(self, text: str) -> int:
        self._asked('queue', text)
        return 1

    def stop(self) -> None:
        self._asked('stop')
        self.status = self.State.Ready
        self.stateChanged.emit(self.status)


def with_engine(change: Callable[[Engine], None] = lambda _engine: None) -> tuple[Voice, Engine]:
    made: list[Engine] = []

    def make(*_: object) -> Engine:
        engine = Engine()
        change(engine)
        made.append(engine)
        return engine

    with patch.dict(sys.modules, {'PyQt6.QtTextToSpeech': SimpleNamespace(QTextToSpeech=make)}):
        voice = Voice()
    _voices.append(voice)
    return voice, made[0]


def until(done: Callable[[], bool], seconds: float = 3) -> bool:
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(.005)
    return done()


def spoken(engine: Engine, *calls: tuple[str, str]) -> bool:
    return until(lambda: engine.calls[-len(calls):] == list(calls))


def test_default_engine_with_english_voice() -> None:
    voice, engine = with_engine()
    assert voice.available
    assert engine.locale().language() == QLocale.Language.English
    assert not engine.calls
    voice.start()
    assert spoken(engine, ('queue', 'Voice is on'))


def test_urgent_interrupts_and_nonurgent_waits() -> None:
    voice, engine = with_engine()
    voice.say('Load now', True)
    voice.say('Off the plan', False)
    assert spoken(engine, ('say', 'Load now'), ('queue', 'Off the plan'))
    voice.say('Drop now', True)
    assert spoken(engine, ('stop', ''), ('say', 'Drop now'))


def test_the_window_never_runs_the_speech_engine() -> None:
    voice, engine = with_engine()
    voice.say('Off the plan', False)
    voice.say('Drop now', True)
    assert spoken(engine, ('stop', ''), ('say', 'Drop now'))
    assert threading.get_ident() not in engine.threads


@pytest.mark.parametrize('urgent', [True, False])
def test_a_stuck_speech_service_cannot_stop_the_roast(beep: Mock, urgent: bool) -> None:
    voice, engine = with_engine()
    engine.stuck.set()
    began = time.monotonic()
    voice.say('Drop now', urgent)
    assert time.monotonic() - began < .5, 'the window waited for the speech service'
    assert until(lambda: not voice.available), 'the panel would still promise a voice'
    assert time.monotonic() - began < 2
    assert beep.call_count == urgent
    voice.say('Take over', True)
    voice.say('Off the plan', False)
    assert beep.call_count == urgent + 1
    engine.freed.set()


def test_speech_that_answers_again_is_used_again_without_old_words(beep: Mock) -> None:
    voice, engine = with_engine()
    engine.stuck.set()
    voice.say('10', False)
    assert until(lambda: not voice.available)
    voice.say('9', False)
    voice.say('Drop now', True)
    beep.assert_called_once_with()
    engine.stuck.clear()
    engine.freed.set()
    assert until(lambda: voice.available)
    voice.say('Take over', True)
    assert spoken(engine, ('stop', ''), ('say', 'Take over'))
    assert not {'9', 'Drop now'} & {text for _, text in engine.calls}


def test_words_close_together_do_not_look_stuck(beep: Mock) -> None:
    voice, engine = with_engine()
    for text in ('3', '2', '1'):
        voice.say(text, False)
    voice.say('Drop now', True)
    assert spoken(engine, ('stop', ''), ('say', 'Drop now'))
    assert not until(lambda: not voice.available, 1.5)
    assert not voice.waiting
    beep.assert_not_called()


def test_a_busy_window_does_not_give_up_the_voice(beep: Mock) -> None:
    voice, engine = with_engine()
    voice.say('Load now', True)
    time.sleep(2)  # the window saves a file, the speech engine answered long ago
    assert spoken(engine, ('say', 'Load now'))
    assert until(lambda: not voice.waiting)
    assert voice.available
    beep.assert_not_called()


def test_closing_does_not_wait_for_a_stuck_speech_service() -> None:
    voice, engine = with_engine()
    engine.stuck.set()
    voice.say('Drop now', True)
    began = time.monotonic()
    voice.close()
    assert time.monotonic() - began < 1.5
    engine.freed.set()


def test_no_engine_beeps_only_for_urgent_text(beep: Mock) -> None:
    with patch.dict(sys.modules, {'PyQt6.QtTextToSpeech': None}):
        voice = Voice()
    _voices.append(voice)
    assert not voice.available
    voice.say('Off the plan', False)
    voice.say('5', True)
    voice.say('Drop now', True)
    assert beep.call_count == 2


def test_no_english_voice(beep: Mock) -> None:
    voice, engine = with_engine(lambda made: made.locales.remove(QLocale('en_US')))
    assert not voice.available
    voice.say('Drop now', True)
    beep.assert_called_once_with()
    assert not engine.calls


def test_error_after_start_falls_back_to_beeps(beep: Mock) -> None:
    voice, engine = with_engine()
    voice.start()
    assert spoken(engine, ('queue', 'Voice is on'))
    engine.stateChanged.emit(Engine.State.Error)
    assert until(lambda: not voice.available)
    beep.assert_not_called()
    voice.say('Drop now', True)
    voice.say('Off the plan', False)
    beep.assert_called_once_with()


def test_playback_failure_beeps_for_the_interrupted_alarm(beep: Mock) -> None:
    voice, engine = with_engine()
    voice.say('Drop now', True)
    assert spoken(engine, ('say', 'Drop now'))
    assert until(lambda: not voice.waiting)
    engine.stateChanged.emit(Engine.State.Error)
    assert until(lambda: not voice.available)
    beep.assert_called_once_with()
    voice.say('Drop now', True)
    assert beep.call_count == 2


def test_finished_speech_is_not_beeped_again(beep: Mock) -> None:
    voice, engine = with_engine()
    voice.say('Load now', True)
    assert spoken(engine, ('say', 'Load now'))
    assert until(lambda: not voice.waiting)
    engine.stateChanged.emit(Engine.State.Ready)
    engine.stateChanged.emit(Engine.State.Error)
    assert until(lambda: not voice.available)
    beep.assert_not_called()


def test_empty_default_engine(beep: Mock) -> None:
    voice, _engine = with_engine(lambda made: setattr(made, 'name', ''))
    assert not voice.available
    voice.say('Take over', True)
    beep.assert_called_once_with()
