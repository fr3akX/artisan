#
# ABOUT
# Artisan Roast Server live link station
#
# COPYRIGHT (C) 2010-2026 The Artisan team represented by
#   Marko Luther <marko.luther@gmx.net> (maintainer) and all contributors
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
# MAINTAINER
# Marko Luther, 2026
#
# AUTHOR
# Claude (Anthropic), 2026

"""Artisan as the station of the Roast Server's live link.

Three pieces, all on the window's thread except the socket:

- `ArtisanRoaster` reads what Artisan shows and presses Artisan's own buttons
  and sliders. It is the only code here that knows the main window.
- `LiveStation` decides when to say what, and what a remote command may do.
- `LinkThread` runs the socket client on a thread of its own and hands its
  news to the window's thread by queued signals.

Nothing here waits on the network, and a lost connection changes nothing at
the roaster.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
import logging
import math
import functools
import threading
from typing import TYPE_CHECKING, Any, Final, Protocol, cast
from uuid import uuid4

from PyQt6.QtCore import QObject, QTimer, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QApplication

from artisanlib.roastserver.live_client import (
    Connector,
    LinkStatus,
    LiveClient,
    websockets_connector,
)
from artisanlib.roastserver.live_protocol import (
    Command,
    RoasterView,
    Sample,
    SliderSpec,
    hello_frame,
    history_frame,
    result_frame,
    state_frame,
    steady_ms,
)
from artisanlib.roastserver.live_rules import Decision, Do, decide

if TYPE_CHECKING:
    from artisanlib.main import ApplicationWindow
    from artisanlib.roastserver.settings import ConnectorSettings, CredentialStore

_log: Final[logging.Logger] = logging.getLogger(__name__)

# Readings alone are sent at most this often; a little under the usual
# sampling interval of a second, so that no regular sample is skipped.
_READINGS_EVERY_MS: Final = 900
_IDLE_EVERY_MS: Final = 5000
_TICK_MS: Final = 1000
_STOP_PATIENCE_S: Final = 2.0
# Artisan's event sliders.
_SLIDERS: Final = 4
_EVENT_SLOTS: Final = 8


# The Santoker device, the one roaster that says when it is ready for commands.
_SANTOKER_DEVICE: Final = 134


def _contained(slot: Callable[..., None]) -> Callable[..., None]:
    """Keep an exception inside the live link.

    Artisan shows a window for every uncaught exception. From a slot that
    runs on every sample that would be a window a second in the middle of a
    roast, and each of them would refuse the next remote command.
    """

    @functools.wraps(slot)
    def contained(*args: Any, **kwargs: Any) -> None:
        try:
            slot(*args, **kwargs)
        except Exception:  # pylint: disable=broad-except
            _log.exception('live link: %s failed', slot.__name__)

    return contained


def _tr(text: str) -> str:
    return QApplication.translate('RoastServer', text)


class _Signal(Protocol):
    def connect(self, slot: object, connection_type: Qt.ConnectionType = ...) -> object: ...


def _signal(owner: object, name: str) -> _Signal:
    # PyQt's stubs know neither the connection type argument nor signals of a plain QObject.
    return cast('_Signal', getattr(owner, name))


class Roaster(Protocol):
    """Artisan, as far as the live link needs it."""

    def view(self) -> RoasterView: ...

    def samples(self) -> list[Sample]: ...

    def perform(self, do: Do, command: Command) -> bool:
        """Press it; True when Artisan then shows the effect."""
        raise NotImplementedError

    def announce(self, text: str) -> None: ...


class Link(Protocol):
    """The socket client, as far as the station needs it. Nothing blocks."""

    def configure(self, origin: str | None, hello: str | None) -> None: ...

    def offer_state(self, text: str) -> None: ...

    def offer_history(self, text: str | None) -> None: ...

    def send_result(self, command_id: str, text: str) -> None: ...

    def stop(self) -> None: ...


def _reading(value: object, fahrenheit: bool) -> float | None:
    """A temperature of Artisan in degrees Celsius; -1 is Artisan's "no reading"."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    if not math.isfinite(value) or value == -1:
        return None
    return (value - 32.0) * 5.0 / 9.0 if fahrenheit else float(value)


def _rate(value: object, fahrenheit: bool) -> float | None:
    """A rate of rise in degrees Celsius per minute."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    if not math.isfinite(value):
        return None
    return value * 5.0 / 9.0 if fahrenheit else float(value)


def _last(values: list[float]) -> object:
    return values[-1] if values else None


class ArtisanRoaster:
    """Reads Artisan's state and presses its controls. Window thread only."""

    def __init__(self, aw: ApplicationWindow) -> None:
        self._aw = aw

    def view(self) -> RoasterView:
        aw = self._aw
        qmc = aw.qmc
        monitoring = bool(qmc.flagon)
        recording = bool(qmc.flagstart)
        fahrenheit = qmc.mode == 'F'
        timex = qmc.timex
        # Like the LCDs: the recorded lists while recording, else the monitoring ones.
        recorded = recording and len(timex) > 0
        bt_values = qmc.temp2 if recorded else qmc.on_temp2
        et_values = qmc.temp1 if recorded else qmc.on_temp1
        events: list[float | None] = []
        for slot in range(_EVENT_SLOTS):
            index = qmc.timeindex[slot]
            marked = index > -1 if slot == 0 else index > 0
            if not marked:
                events.append(None)
            elif timex:
                # Marked is marked, whatever the index points at: an event read as
                # "not marked" would let a second press through, and Artisan's buttons undo.
                events.append(float(timex[min(index, len(timex) - 1)]))
            else:
                events.append(0.0)

        sliders: list[SliderSpec] = []
        values: list[tuple[int, float]] = []
        for n in range(_SLIDERS):
            # A slider without an action moves nothing at the roaster.
            if aw.eventslideractions[n] != 0:
                sliders.append(
                    SliderSpec(
                        index=n,
                        name=str(qmc.etypesf(n)),
                        minimum=float(aw.eventslidermin[n]),
                        maximum=float(aw.eventslidermax[n]),
                        step=float(aw.eventSliderStepSize(n)),
                    )
                )
                values.append((n, float(aw.eventslidervalues[n])))

        warmup_available = bool(aw.santokerWarmup)
        device = aw.santoker
        controller = aw.santokerWarmupController
        charged = qmc.timeindex[0] > -1 or controller.is_charge_latched()
        warmup_on: bool | None = None
        warmup_target_c: float | None = None
        if warmup_available:
            warmup_target_c = float(controller.desired_temp_c)
            # What the roaster reports; unknown until it has.
            warmup_on = device.getWarmup() if device is not None else None
        if qmc.device == _SANTOKER_DEVICE:
            roaster_ready = bool(device is not None and device.isHeaderReady())
        else:
            # Other roasters do not say; they are reachable while Artisan samples them.
            roaster_ready = monitoring
        return RoasterView(
            monitoring=monitoring,
            recording=recording,
            samples=len(timex) if recording else 0,
            elapsed_s=float(timex[-1]) if recorded else None,
            events=tuple(events),
            bt=_reading(_last(bt_values), fahrenheit) if monitoring else None,
            et=_reading(_last(et_values), fahrenheit) if monitoring else None,
            bt_ror=_rate(qmc.rateofchange2, fahrenheit) if monitoring else None,
            et_ror=_rate(qmc.rateofchange1, fahrenheit) if monitoring else None,
            sliders=tuple(sliders),
            slider_values=tuple(values),
            warmup_available=warmup_available,
            warmup_on=warmup_on,
            warmup_target_c=warmup_target_c,
            roaster_ready=roaster_ready,
            charged=charged,
            unsaved=bool(qmc.safesaveflag) and len(timex) > 3,
            dialog_open=QApplication.activeModalWidget() is not None,
            # The station knows the switch; the window does not.
            remote_control=False,
            display_unit='F' if fahrenheit else 'C',
            # Switched OFF, sampler not yet stopped: Artisan's own ON and START are disabled.
            stopping=bool(qmc.flagsamplingthreadrunning) and not monitoring,
        )

    def samples(self) -> list[Sample]:
        qmc = self._aw.qmc
        fahrenheit = qmc.mode == 'F'
        rates: list[float | None] = qmc.delta2
        rows: list[Sample] = []
        for index, (t, bt, et) in enumerate(zip(qmc.timex, qmc.temp2, qmc.temp1, strict=False)):
            rate = rates[index] if index < len(rates) else None
            rows.append((float(t), _reading(bt, fahrenheit), _reading(et, fahrenheit), _rate(rate, fahrenheit)))
        return rows

    def perform(self, do: Do, command: Command) -> bool:
        aw = self._aw
        qmc = aw.qmc
        # Tells Artisan that nobody is at the computer for this press, so it
        # opens no window that would wait for an answer.
        qmc.remote_command_active = True
        try:
            return self._press(do, command)
        finally:
            qmc.remote_command_active = False

    def _press(self, do: Do, command: Command) -> bool:  # noqa: PLR0911, PLR0912
        aw = self._aw
        qmc = aw.qmc
        if do is Do.MONITOR_ON:
            qmc.ToggleMonitor()
            return bool(qmc.flagon)
        if do is Do.MONITOR_OFF:
            # Off for good, also with "Keep ON": coming back ON by itself runs
            # Artisan's reset, which may ask "Save profile?" with nobody there.
            qmc.OffMonitor(respectAlwaysON=False)
            return not qmc.flagon
        if do is Do.START:
            qmc.ToggleRecorder()
            return bool(qmc.flagstart)
        if do is Do.CHARGE:
            # The inventory link may cancel CHARGE; Artisan then marks nothing.
            qmc.markCharge()
            return bool(qmc.timeindex[0] > -1)
        marks: dict[Do, tuple[Callable[[], None], int]] = {
            Do.DRY_END: (qmc.markDryEnd, 1),
            Do.FC_START: (qmc.mark1Cstart, 2),
            Do.FC_END: (qmc.mark1Cend, 3),
            Do.SC_START: (qmc.mark2Cstart, 4),
            Do.SC_END: (qmc.mark2Cend, 5),
            Do.DROP: (qmc.markDrop, 6),
            Do.COOL_END: (qmc.markCoolEnd, 7),
        }
        if do in marks:
            mark, slot = marks[do]
            mark()
            return bool(qmc.timeindex[slot] > 0)
        if do is Do.RESET:
            qmc.disconnectProbes()
            return bool(qmc.reset())
        if do is Do.SLIDER:
            if command.slider_index is None or command.slider_value is None:
                return False
            index, value = command.slider_index, round(command.slider_value)
            # Moves the slider, sends the machine command and records the event, like a drag.
            aw.addEvent_internal(value, index, True, True, True)
            return bool(aw.eventslidervalues[index] == value)
        if do is Do.WARMUP_ON:
            return bool(aw.setSantokerWarmup(True))
        if do is Do.WARMUP_OFF:
            return bool(aw.setSantokerWarmup(False))
        if do is Do.WARMUP_TARGET:
            if command.target_c is None:
                return False
            # Artisan's target field is in the unit of its sliders.
            display = command.target_c * 9.0 / 5.0 + 32.0 if qmc.mode_tempsliders == 'F' else command.target_c
            return bool(aw.setSantokerWarmupTarget(display))
        return True

    def announce(self, text: str) -> None:
        self._aw.sendmessage(text)


def _what_was_done(do: Do, command: Command, view: RoasterView) -> str:
    if do is Do.SLIDER and command.slider_index is not None and command.slider_value is not None:
        name = next((slider.name for slider in view.sliders if slider.index == command.slider_index), 'Slider')
        return f'{name} {command.slider_value:g}'
    if do is Do.WARMUP_TARGET and command.target_c is not None:
        return f'{do.value} {command.target_c:g} °C'
    return do.value


class LiveStation(QObject):
    """Says what Artisan is doing and carries out remote commands."""

    # LinkStatus, and whether remote control is switched on.
    statusChanged = pyqtSignal(object, bool)

    def __init__(
        self,
        *,
        roaster: Roaster,
        link: Link,
        artisan_version: str,
        clock_ms: Callable[[], int] = steady_ms,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._roaster = roaster
        self._link = link
        self._artisan_version = artisan_version
        self._clock_ms = clock_ms
        self._settings: ConnectorSettings | None = None
        self._identity: object | None = None
        self._status = LinkStatus.OFF
        self._stopped = False
        self._hello: str | None = None
        self._seq = 0
        self._roast_id: str | None = None
        self._was_recording = False
        self._last_key: object = None
        self._last_sent_ms: int | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(_TICK_MS)
        self._timer.timeout.connect(self.tick)

    # -- settings and sign-in ----------------------------------------------

    def _linked(self) -> bool:
        settings = self._settings
        return (
            not self._stopped
            and settings is not None
            and settings.enabled
            and settings.pending_connection is None
            and settings.live_share
            and self._identity is not None
        )

    def _remote_control(self) -> bool:
        settings = self._settings
        return self._linked() and settings is not None and settings.live_remote_control

    def _view(self) -> RoasterView:
        return replace(self._roaster.view(), remote_control=self._remote_control())

    def _hello_for(self, view: RoasterView) -> str:
        settings = self._settings
        assert settings is not None
        return hello_frame(
            artisan_version=self._artisan_version,
            instance=str(settings.client_instance_uuid),
            display_unit=view.display_unit,
            remote_control=view.remote_control,
            sliders=view.sliders,
            warmup_available=view.warmup_available,
        )

    @pyqtSlot(object)
    @_contained
    def settings_changed(self, value: object) -> None:
        if not all(hasattr(value, name) for name in ('origin', 'enabled', 'live_share', 'client_instance_uuid')):
            return
        self._settings = value  # type: ignore[assignment]
        self._reconsider()

    @pyqtSlot(object)
    @_contained
    def identity_changed(self, value: object) -> None:
        self._identity = value
        self._reconsider()

    def _reconsider(self) -> None:
        """Settings or sign-in changed: link, link anew, or stop linking."""
        if self._stopped:
            return
        if not self._linked():
            self._hello = None
            self._timer.stop()
            self._link.configure(None, None)
            self._status = LinkStatus.OFF
            self.statusChanged.emit(LinkStatus.OFF, False)
            return
        settings = self._settings
        assert settings is not None
        view = self._view()
        self._hello = self._hello_for(view)
        # Configuring again also makes a link that had given up try once more.
        self._link.configure(settings.origin, self._hello)
        self._timer.start()
        self.statusChanged.emit(self._status, view.remote_control)
        self._send_state(view)

    # -- what the roaster is doing -----------------------------------------

    @pyqtSlot()
    @_contained
    def sampled(self) -> None:
        """A sample arrived and Artisan has shown it."""
        self._consider_state(_READINGS_EVERY_MS)

    @pyqtSlot()
    @_contained
    def tick(self) -> None:
        """Once a second, also while nothing samples."""
        self._consider_state(_IDLE_EVERY_MS)

    def _consider_state(self, at_least_every_ms: int) -> None:
        if not self._linked():
            return
        view = self._view()
        hello = self._hello_for(view)
        if hello != self._hello:
            # Other sliders, another unit: tell the hub before the next state.
            settings = self._settings
            assert settings is not None
            self._hello = hello
            self._link.configure(settings.origin, hello)
        self._track_roast(view)
        waited = None if self._last_sent_ms is None else self._clock_ms() - self._last_sent_ms
        if self._key(view) != self._last_key or waited is None or waited >= at_least_every_ms:
            self._send_state(view)

    def _track_roast(self, view: RoasterView) -> None:
        if view.recording and (not self._was_recording or self._roast_id is None):
            # Artisan's own roast UUID changes at CHARGE; the link needs one
            # name for the roast from START on.
            self._roast_id = uuid4().hex
        self._was_recording = view.recording

    def _key(self, view: RoasterView) -> object:
        """Everything but the readings and the clock: a change is sent at once."""
        return (
            view.monitoring,
            view.recording,
            view.events,
            view.sliders,
            view.slider_values,
            view.warmup_available,
            view.warmup_on,
            view.warmup_target_c,
            view.warmup_can_change,
            view.attention,
            view.remote_control,
            view.display_unit,
            self._roast_id,
        )

    def _send_state(self, view: RoasterView) -> None:
        self._track_roast(view)
        self._seq += 1
        self._last_key = self._key(view)
        self._last_sent_ms = self._clock_ms()
        self._link.offer_state(state_frame(self._seq, view, self._roast_id))

    @pyqtSlot()
    @_contained
    def history_wanted(self) -> None:
        """The link connected and asks for the curve of the roast in progress."""
        if not self._linked():
            self._link.offer_history(None)
            return
        view = self._view()
        self._track_roast(view)
        if view.recording and self._roast_id is not None:
            self._link.offer_history(history_frame(self._roast_id, self._roaster.samples()))
        else:
            self._link.offer_history(None)

    # -- commands -----------------------------------------------------------

    @pyqtSlot(object, object, object)
    def command_arrived(self, command: object, age_ms: object, arrived_ms: object) -> None:
        """A command from the hub. `age_ms` counts its way here (None while
        the hub's clock is not known); `arrived_ms` is when the link got it."""
        if not isinstance(command, Command) or self._stopped:
            return
        total_age: int | None = None
        if isinstance(age_ms, int) and not isinstance(age_ms, bool) and isinstance(arrived_ms, int):
            # The time this command waited for the window's thread counts too.
            total_age = age_ms + max(0, self._clock_ms() - arrived_ms)
        done_text: str | None = None
        try:
            # Read, decide and press in one go on the window's thread: nothing
            # can change in between, so a second DROP can never undo the first.
            view = self._view()
            decision = decide(command, view, total_age)
            if decision.ok and decision.do not in {None, Do.NOTHING}:
                assert decision.do is not None
                if self._roaster.perform(decision.do, command):
                    done_text = _what_was_done(decision.do, command, view)
                else:
                    decision = Decision(None, 'not_possible_now', 'Artisan did not accept it.')
        except Exception:  # pylint: disable=broad-except
            # Artisan's own handlers are a boundary this link must not fall over.
            _log.exception('live link: a remote command failed inside Artisan')
            decision = Decision(None, 'not_possible_now', 'Artisan could not carry it out.')
        # The answer goes first; nothing after it may keep it from the phone.
        self._link.send_result(command.id, result_frame(command.id, decision.ok, decision.code, decision.message))
        try:
            if done_text is not None:
                self._roaster.announce(_tr('Remote: {0} ({1})').format(done_text, command.by))
            if self._linked():
                # The phone learns what really happened from the state, at once.
                self._send_state(self._view())
        except Exception:  # pylint: disable=broad-except
            _log.exception('live link: reporting a remote command failed')

    # -- the link's own news ------------------------------------------------

    @pyqtSlot(object)
    @_contained
    def status_arrived(self, status: object) -> None:
        if not isinstance(status, LinkStatus) or self._stopped or not self._linked():
            return
        self._status = status
        self.statusChanged.emit(status, self._remote_control())

    @pyqtSlot()
    @_contained
    def shutdown(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._timer.stop()
        self._link.stop()


class LinkThread(QObject):
    """The socket client on a thread of its own, speaking in Qt signals."""

    # Command, its age in ms or None, and the steady clock when it arrived. The
    # clock is passed as an object: a Qt int has 32 bits, and the steady clock
    # passes that after 25 days of uptime.
    commandArrived = pyqtSignal(object, object, object)
    statusArrived = pyqtSignal(object)
    historyWanted = pyqtSignal()

    def __init__(
        self,
        *,
        credentials: CredentialStore,
        connector: Connector = websockets_connector,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._client = LiveClient(
            connector=connector,
            # Asks the keyring, which may block: the client calls it on a worker thread.
            read_credential=credentials.get,
            on_command=self._on_command,
            on_status=self.statusArrived.emit,
            want_history=self.historyWanted.emit,
        )
        self._thread = threading.Thread(target=self._run, name='roastserver-live-link', daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            asyncio.run(self._client.run())
        except Exception:  # pylint: disable=broad-except
            _log.exception('live link: the link thread ended unexpectedly')

    def _on_command(self, command: Command, age_ms: int | None) -> None:
        self.commandArrived.emit(command, age_ms, steady_ms())

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def configure(self, origin: str | None, hello: str | None) -> None:
        self._client.configure(origin, hello)

    def offer_state(self, text: str) -> None:
        self._client.offer_state(text)

    def offer_history(self, text: str | None) -> None:
        self._client.offer_history(text)

    def send_result(self, command_id: str, text: str) -> None:
        self._client.send_result(command_id, text)

    def stop(self) -> None:
        self._client.stop()
        self._thread.join(_STOP_PATIENCE_S)


def start_live_station(
    aw: ApplicationWindow,
    controller: QObject,
    credentials: CredentialStore,
    artisan_version: str,
    connector: Connector = websockets_connector,
) -> LiveStation:
    """Wire Artisan to the live link. Nothing connects until the operator
    switches on "Share live state" in the Roast Server settings."""
    link = LinkThread(credentials=credentials, connector=connector, parent=aw)
    station = LiveStation(
        roaster=ArtisanRoaster(aw),
        link=link,
        artisan_version=artisan_version,
        parent=aw,
    )
    # The link's news comes from its own thread; it is handled on the window's.
    queued = Qt.ConnectionType.QueuedConnection
    _signal(link, 'commandArrived').connect(station.command_arrived, queued)
    _signal(link, 'statusArrived').connect(station.status_arrived, queued)
    _signal(link, 'historyWanted').connect(station.history_wanted, queued)
    _signal(controller, 'settingsChanged').connect(station.settings_changed)
    _signal(controller, 'identityChanged').connect(station.identity_changed)
    # On every sample, once Artisan has processed it.
    aw.qmc.updategraphicsSignal.connect(station.sampled)
    return station
