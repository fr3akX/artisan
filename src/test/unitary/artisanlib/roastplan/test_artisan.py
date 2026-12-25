#
# ABOUT
# Tests of the roast plan inside Artisan, with a stand-in for its window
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

from collections.abc import Callable
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import Mock, patch

from PyQt6.QtCore import QObject, QSettings, pyqtSignal
from PyQt6.QtWidgets import QApplication
import pytest

from artisanlib.main import ApplicationWindow
from artisanlib.roastplan.artisan import ArtisanPlanRoaster, recorded_roast, start_roast_plan
from artisanlib.roastplan.make import make_plan
from artisanlib.roastplan.session import Mode, PlanSession, State
from artisanlib.roastserver.live_rules import Do
from artisanlib.santoker import Santoker
from artisanlib.santoker_controls import AIR, HEATING_ON, MACHINE_ON, POWER, SantokerControlController
from artisanlib.util import events_external_to_internal_value, events_internal_to_external_value

from .pretend import PretendRoaster, base_plan, roast

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(scope='module', autouse=True)
def qapp() -> QApplication:
    return cast(QApplication, QApplication.instance() or QApplication([]))


class Canvas(QObject):
    updategraphicsSignal = pyqtSignal()


def identity(_slider: int, value: int) -> float:
    return float(value)


def half(_slider: int, value: int) -> float:
    return value / 2


def window() -> Any:
    """Artisan's main window with the X3 machine settings, nothing running."""
    qmc: Any = Canvas()
    for button in ('ToggleMonitor', 'ToggleRecorder', 'markDryEnd', 'mark1Cstart', 'mark1Cend',
                   'mark2Cstart', 'mark2Cend', 'markDrop', 'markCoolEnd'):
        setattr(qmc, button, Mock())
    for name, value in {
        'device': 134, 'flagon': False, 'flagstart': False, 'flagsamplingthreadrunning': False,
        'mode': 'C', 'mode_tempsliders': 'C', 'safesaveflag': False, 'remote_command_active': False,
        'timex': [], 'temp1': [], 'temp2': [], 'delta2': [], 'on_temp1': [], 'on_temp2': [],
        'rateofchange1': None, 'rateofchange2': None, 'timeindex': [-1, 0, 0, 0, 0, 0, 0, 0],
        'specialevents': [], 'specialeventstype': [], 'specialeventsvalue': [],
        'title': 'Roast A', 'beans': '', 'roastUUID': None, 'weight': (200.0, 0.0, 'g'),
        'roastServerBeanLotUUID': None, 'roastServerBeanLotName': None,
        'autoChargeFlag': True, 'chargeTimerFlag': False, 'autoDropIdx': 0, 'autoFCsIdx': 0,
        'backgroundPlaybackEvents': False, 'backgroundPlaybackDROP': False,
        'alarmflag': [], 'alarmaction': [], 'plan_active': False, 'roastPlanRecord': None,
        'eventsInternal2ExternalValue': events_internal_to_external_value,
        'etypesf': lambda n: ('Air', 'Drum', 'Damper', 'Burner')[n],
    }.items():
        setattr(qmc, name, value)
    values = [40, 60, 0, 50]

    def move(value: int, slider: int, *_: bool) -> None:
        values[slider] = value

    device = SimpleNamespace(
        isHeaderReady=lambda: True, getWarmup=lambda: False, getBTAge=lambda: 0.4,
        getPower=lambda: 50, isPowerFresh=lambda: True, getAir=lambda: 40, isAirFresh=lambda: True,
        getDrum=lambda: 60, isDrumFresh=lambda: True,
        isUnsent=lambda _target: False, getControlAge=lambda _target: 0.4,
        dropUnsent=Mock(), sendInBackground=Mock(), endBackgroundSending=Mock())
    aw: Any = QObject()
    for name, value in {
        'qmc': qmc, 'santoker': device, 'santokerWarmup': True, 'simulator': None,
        'santokerSendMessage': Mock(),
        'santokerWarmupController': SimpleNamespace(
            desired_temp_c=180.0, is_charge_latched=lambda: False, off_owed=lambda: False),
        'santokerControlController': SantokerControlController(),
        'eventslideractions': [11, 11, 0, 11],
        'eventslidercommands': ['santoker(ca,{})', 'santoker(c0,{})', '', 'santoker(fa,{})'],
        'eventslidermin': [0] * 4, 'eventslidermax': [100] * 4, 'eventslidervalues': values,
        'eventSliderStepSize': lambda _n: 1, 'calcEventValue': identity,
        'eventquantifieractive': [1, 0, 0, 1], 'eventquantifieraction': [0, 0, 0, 0],
        'pidcontrol': SimpleNamespace(pidActive=False, pidOnCHARGE=False),
        'prepareRoastServerInventoryCharge': Mock(return_value=object()),
        'setSantokerWarmup': Mock(return_value=True), 'setSantokerWarmupTarget': Mock(return_value=True),
        'sendmessage': Mock(), 'roastPlanSession': None,
        'addEvent_internal': Mock(side_effect=move),
    }.items():
        setattr(aw, name, value)
    return aw


def recording(aw: Any, samples: int = 100, charge: int = 10) -> Any:
    qmc = aw.qmc
    qmc.flagon = qmc.flagstart = True
    qmc.timex = [i * 1.5 for i in range(samples)]
    qmc.temp1 = [240.0] * samples
    qmc.temp2 = [180.0] * samples
    qmc.timeindex = [charge, 0, 0, 0, 0, 0, 0, 0]
    return aw


def shows_a_finished_roast(aw: Any, unit: str = 'C') -> Any:
    """The pretend roast behind 'base_plan', as Artisan holds a loaded profile."""
    run = roast(None, PretendRoaster())
    qmc = aw.qmc

    def shown(celsius: float) -> float:
        return celsius * 9 / 5 + 32 if unit == 'F' else celsius

    qmc.mode = qmc.mode_tempsliders = unit
    qmc.timex = [float(t) for t in range(len(run.bt) + 5)]
    qmc.temp2 = [shown(v) for v in [run.bt[0]] * 5 + run.bt]
    qmc.temp1 = [shown(v) for v in [run.et[0]] * 5 + run.et]
    qmc.timeindex = [5, 0, run.crack_s + 5, 0, 0, 0, run.drop_s + 5, 0]
    for slider, moves in ((0, run.air), (3, run.power)):
        for t, value in enumerate(moves):
            if not t or value != moves[t - 1]:
                qmc.specialevents.append(t + 5)
                qmc.specialeventstype.append(slider)
                qmc.specialeventsvalue.append(events_external_to_internal_value(value))
    return aw


# -- before the start ------------------------------------------------------


def test_nothing_in_the_way() -> None:
    assert ArtisanPlanRoaster(window()).problems(base_plan()) == []


def _set(path: str, value: object) -> Callable[[Any], None]:
    def change(aw: Any) -> None:
        *parents, name = path.split('.')
        for parent in parents:
            aw = getattr(aw, parent)
        setattr(aw, name, value)

    return change


def _unsaved(aw: Any) -> None:
    shows_a_finished_roast(aw).qmc.safesaveflag = True


def _alarm(action: int) -> Callable[[Any], None]:
    def change(aw: Any) -> None:
        aw.qmc.alarmflag = [0, 1, 1]
        aw.qmc.alarmaction = [action, 0, action]

    return change


@pytest.mark.parametrize(('change', 'words'), [
    (_set('qmc.device', 18), 'Santoker X3'),
    (_set('santokerWarmup', False), 'Santoker X3'),
    (_set('eventslidercommands', ['santoker(ca,{})', '', '', 'santoker(c0,{})']), 'Santoker X3'),
    (_set('eventslidercommands', ['', '', '', 'santoker(fa,{})']), 'Santoker X3'),
    (_set('eventslideractions', [0, 11, 0, 11]), 'Santoker X3'),
    (_set('eventslideractions', [1, 11, 0, 11]), 'Santoker X3'),
    (_set('simulator', object()), 'Santoker X3'),
    (_set('eventslidermax', [100, 100, 100, 80]), 'Santoker X3'),
    (_set('calcEventValue', half), 'Santoker X3'),
    (_set('eventquantifieraction', [0, 0, 0, 1]), 'Santoker X3'),
    (_unsaved, 'not saved'),
    (recording, 'being recorded'),
    (_set('prepareRoastServerInventoryCharge', lambda: None), 'bean lot'),
    (_set('qmc.autoChargeFlag', False), 'CHARGE'),
    (_set('qmc.chargeTimerFlag', True), 'timer'),
    (_set('pidcontrol.pidActive', True), 'PID'),
    (_set('pidcontrol.pidOnCHARGE', True), 'PID'),
    (_set('qmc.backgroundPlaybackEvents', True), 'background'),
    (_set('qmc.backgroundPlaybackDROP', True), 'background'),
    *((_alarm(action), 'Alarm 3 ') for action in (3, 4, 5, 6, 7, 9, 13, 15, 16, 17, 18, 19, 20, 21, 22)),
])
def test_each_problem_has_its_sentence(change: Callable[[Any], None], words: str) -> None:
    aw = window()
    change(aw)
    (sentence,) = ArtisanPlanRoaster(aw).problems(base_plan())
    assert words in sentence
    assert sentence.endswith('.')


@pytest.mark.parametrize('command', [
    'santoker(fa,60)', 'santoker(fa,100-{})', 'santoker(fa,{}) ; santoker(c0,100)',
    'santoker(fa,', 'SANTOKER(fa,{})',
])
def test_a_slider_that_cannot_guarantee_zero_is_refused(command: str) -> None:
    aw = window()
    aw.eventslidercommands[3] = command
    assert ArtisanPlanRoaster(aw).problems(base_plan())


def test_an_alarm_that_only_speaks_is_no_problem() -> None:
    aw = window()
    _alarm(0)(aw)
    assert ArtisanPlanRoaster(aw).problems(base_plan()) == []


@pytest.mark.parametrize(('buttons', 'blocked'), [('1 # 2', False), ('1, 2>50 # note', True), ('3', True)])
def test_an_alarm_can_move_a_slider_or_send_a_command_through_a_button(buttons: str, blocked: bool) -> None:
    aw = window()
    _alarm(2)(aw)
    aw.qmc.alarmstrings = ['2', '', buttons]
    aw.extraeventstypes = [9, 3, 9]  # note, power, untyped command
    aw.extraeventsactions = [0, 0, 6]
    assert bool(ArtisanPlanRoaster(aw).problems(base_plan())) is blocked


def test_other_green_weight_is_named() -> None:
    aw = window()
    aw.qmc.weight = (300.0, 0.0, 'g')
    (sentence,) = ArtisanPlanRoaster(aw).problems(base_plan())
    assert '200 g' in sentence and '300 g' in sentence
    aw.qmc.weight = (0.3, 0.0, 'Kg')
    (sentence,) = ArtisanPlanRoaster(aw).problems(base_plan())
    assert '300 g' in sentence
    for fine in (0.0, 190.0, 210.0):
        aw.qmc.weight = (fine, 0.0, 'g')
        assert ArtisanPlanRoaster(aw).problems(base_plan()) == []
    aw.qmc.weight = (0.2104, 0.0, 'Kg')
    (sentence,) = ArtisanPlanRoaster(aw).problems(base_plan())
    assert '210.4 g' in sentence


def test_the_last_roast_on_screen_does_not_spend_the_bean_lot() -> None:
    """The inventory refuses the finished roast's own number, but ON starts a new one."""
    aw = window()
    aw.qmc.roastUUID = 'a' * 32
    aw.prepareRoastServerInventoryCharge = lambda: None if aw.qmc.roastUUID else object()
    assert ArtisanPlanRoaster(aw).problems(base_plan()) == []
    assert aw.qmc.roastUUID == 'a' * 32
    aw.prepareRoastServerInventoryCharge = Mock(side_effect=OSError)
    with pytest.raises(OSError):
        ArtisanPlanRoaster(aw).problems(base_plan())
    assert aw.qmc.roastUUID == 'a' * 32


# -- a recorded roast ------------------------------------------------------


def test_the_roast_on_screen_becomes_a_plan() -> None:
    aw = shows_a_finished_roast(window())
    aw.qmc.roastUUID = 'b' * 32
    aw.qmc.roastServerBeanLotUUID = 'c' * 32
    aw.qmc.roastServerBeanLotName = 'Lot A'
    plan = make_plan(recorded_roast(aw), name='Plan A', warmup_target_c=190.0)
    known = base_plan()
    assert (plan.source_roast, plan.bean_lot, plan.coffee) == ('b' * 32, 'c' * 32, 'Lot A')
    assert (plan.power, plan.air, plan.power_after, plan.air_after) == (
        known.power, known.air, known.power_after, known.air_after)
    assert plan.curve == known.curve
    assert plan.green_g == 200


def test_recorded_values_marks_and_gaps() -> None:
    aw = recording(window(), samples=4, charge=0)
    qmc = aw.qmc
    qmc.temp2 = [180.0, -1, float('nan'), 150.0]
    qmc.timeindex = [-1, 0, 0, 0, 0, 0, 0, 0]
    qmc.specialevents = [0, 1, 2, 3, 9]
    qmc.specialeventstype = [3, 0, 1, 4, 3]
    qmc.specialeventsvalue = [events_external_to_internal_value(0), events_external_to_internal_value(65), 5.0, 5.0, 5.0]
    qmc.weight = (0.25, 0.0, 'Kg')
    qmc.beans = 'Beans A'
    seen = recorded_roast(aw)
    assert (seen.charge, seen.crack, seen.drop) == (None, None, None)
    assert seen.bt == (180.0, None, None, 150.0)
    assert seen.controls == ((0.0, 3, 0), (1.5, 0, 65))
    assert (seen.green_g, seen.coffee, seen.bean_lot, seen.roast_uuid) == (250, 'Beans A', None, None)


def test_fahrenheit() -> None:
    celsius = make_plan(recorded_roast(shows_a_finished_roast(window())), name='Plan A', warmup_target_c=190.0)
    aw = shows_a_finished_roast(window(), 'F')
    plan = make_plan(recorded_roast(aw), name='Plan A', warmup_target_c=190.0)
    assert [value for _, value in plan.curve] == pytest.approx([value for _, value in celsius.curve], abs=0.1)
    for field in ('start_bt_c', 'start_et_c', 'crack_bt_c', 'max_drop_bt_c'):
        assert getattr(plan, field) == pytest.approx(getattr(celsius, field), abs=0.1)
    assert (plan.power, plan.air) == (celsius.power, celsius.air)

    roaster = ArtisanPlanRoaster(aw)
    assert roaster.set_warmup_target(200.0)
    aw.setSantokerWarmupTarget.assert_called_once_with(pytest.approx(392.0))
    aw.qmc.flagon = True
    aw.qmc.on_temp2, aw.qmc.on_temp1 = [392.0], [482.0]
    view = roaster.view()
    assert [view.bt, view.et] == pytest.approx([200.0, 250.0])


# -- the roaster -----------------------------------------------------------


def test_no_slider_worker_can_deliver_plan_orders_after_a_takeover() -> None:
    aw = recording(window())
    delayed: list[tuple[bytes, int]] = []
    sent: list[tuple[bytes, int]] = []

    def move(value: int, slider: int, _record: bool, fire: bool, _force: bool) -> None:
        aw.eventslidervalues[slider] = value
        if fire:
            # Like fireslideraction -> EventActionThread -> queued generation signal.
            delayed.append((POWER if slider == 3 else AIR, value))

    def send(target: bytes, value: int) -> None:
        sent.append((target, value))

    aw.addEvent_internal = move
    aw.santokerSendMessage = send
    ArtisanPlanRoaster(aw).set_slider(3, 60)
    aw.santokerSendMessage(POWER, 20)  # manual takeover
    sent.extend(delayed)
    assert sent == [(POWER, 60), (POWER, 20)]


@pytest.mark.parametrize('value', [-1, 101, True])
def test_invalid_power_never_reaches_the_device(value: int) -> None:
    aw = recording(window())
    with pytest.raises(ValueError, match='percentage'):
        ArtisanPlanRoaster(aw).set_slider(3, value)
    aw.santokerSendMessage.assert_not_called()
    aw.addEvent_internal.assert_not_called()


def test_the_same_setting_is_sent_again() -> None:
    aw = recording(window())
    roaster = ArtisanPlanRoaster(aw)
    roaster.set_slider(3, 0)
    roaster.set_slider(3, 0)
    assert [call.args for call in aw.santokerSendMessage.call_args_list] == [(POWER, 0)] * 2
    # Record and move the slider, without firing a second command in a worker.
    assert [call.args for call in aw.addEvent_internal.call_args_list] == [(0, 3, True, False, True)] * 2


def test_what_the_roaster_reports() -> None:
    aw = window()
    roaster = ArtisanPlanRoaster(aw)
    assert roaster.connected()
    assert roaster.bt_age_s() == 0.4
    assert (roaster.reported(3), roaster.reported(0)) == (50, 40)
    aw.santoker.isPowerFresh = lambda: False
    assert (roaster.reported(3), roaster.reported(0)) == (None, 40)
    aw.santoker.isHeaderReady = lambda: False
    assert not roaster.connected()
    assert roaster.reported(0) is None
    aw.santoker = None
    assert not roaster.connected()
    assert (roaster.bt_age_s(), roaster.reported(3)) == (None, None)


def test_an_unsent_order_or_an_old_report_says_nothing_about_the_owner() -> None:
    aw = window()
    roaster = ArtisanPlanRoaster(aw)
    aw.santoker.isUnsent = lambda target: target == POWER
    assert (roaster.reported(3), roaster.reported(0)) == (None, 40)
    aw.santoker.isUnsent = lambda _target: False
    for age, told in ((1.9, 50), (2.6, None), (None, None)):
        aw.santoker.getControlAge = lambda _target, age=age: age
        assert roaster.reported(3) == told


def test_each_control_needs_its_own_recent_report() -> None:
    aw = window()
    device = aw.santoker = Santoker()
    device._header_ready = True
    roaster = ArtisanPlanRoaster(aw)
    with patch('artisanlib.santoker.monotonic', return_value=100.0) as clock:
        device.register_reading(POWER, bytes([50]))
        device.register_reading(AIR, bytes([40]))
        clock.return_value += 3
        device.register_reading(Santoker.BT, (1900).to_bytes(2, 'big'))
        assert (roaster.reported(3), roaster.reported(0)) == (None, None)
        device.register_reading(POWER, bytes([50]))
        assert (roaster.reported(3), roaster.reported(0)) == (50, None)
        clock.return_value += 3
        device.register_reading(AIR, bytes([40]))
        assert (roaster.reported(3), roaster.reported(0)) == (None, 40)


def test_a_plan_sends_in_the_background() -> None:
    aw = window()
    roaster = ArtisanPlanRoaster(aw)
    roaster.plan_active(False)
    aw.santoker.sendInBackground.assert_not_called()
    roaster.plan_active(True)
    aw.santoker.sendInBackground.assert_called_once_with()
    assert aw.qmc.plan_active
    aw.santoker = None  # monitoring is still off
    roaster.plan_active(True)


def test_a_plan_that_switches_monitoring_on_sends_in_the_background() -> None:
    aw = window()
    device, aw.santoker = aw.santoker, None

    def switch_on() -> None:
        aw.qmc.flagon = True
        aw.santoker = device

    aw.qmc.ToggleMonitor = switch_on
    roaster = ArtisanPlanRoaster(aw)
    roaster.plan_active(True)
    assert roaster.press(Do.MONITOR_ON)
    device.sendInBackground.assert_called_once_with()


class BadLink:
    """Bluetooth that takes long and fails, as when the roaster does not answer."""

    _trace_transport = None

    def __init__(self) -> None:
        self.packets: list[bytes] = []
        self.bad = True

    def send(self, packet: bytes) -> None:
        if self.bad:
            time.sleep(.3)
            raise TimeoutError
        self.packets.append(packet)

    def stop(self) -> None:
        pass


def test_a_later_manual_roast_uses_normal_sends_on_the_same_device() -> None:
    aw = window()
    link, device = BadLink(), Santoker()
    device._connect_using_ble = True
    device._ble_client = cast(Any, link)
    device._header_ready = True
    aw.santoker = device
    roaster = ArtisanPlanRoaster(aw)
    roaster.plan_active(True)
    roaster.plan_active(False)
    try:
        with pytest.raises(TimeoutError):
            device.send_msg(POWER, 40)
    finally:
        device.stop()


def test_a_link_that_does_not_answer_holds_neither_the_plan_nor_the_guard() -> None:
    aw = window()
    link, device, now = BadLink(), Santoker(), 1000.0
    device._connect_using_ble = True
    device._ble_client = cast(Any, link)
    device._header_ready = True
    aw.santoker = device
    aw.qmc.ToggleMonitor = lambda: setattr(aw.qmc, 'flagon', True)
    session = PlanSession(ArtisanPlanRoaster(aw), strength=lambda: (1.5, 10), clock=lambda: now)
    aw.roastPlanSession = session
    said: list[str] = []

    def send(target: bytes, value: int) -> None:
        ApplicationWindow.santokerSendMessage(aw, target, value)

    def hear(text: str, _urgent: bool) -> None:
        said.append(text)

    aw.santokerSendMessage = send
    session.say.connect(hear)
    assert session.start(base_plan(), Mode.ROAST) == []
    recording(aw, samples=2, charge=1)
    device.register_reading(Santoker.BT, (1900).to_bytes(2, 'big'))
    began = time.monotonic()
    session.sampled()
    assert session.state is State.PLAN_ROASTING
    aw.qmc.temp2[-1] = 216.0
    now += 3
    device.register_reading(Santoker.BT, (2160).to_bytes(2, 'big'))
    session.tick()
    assert time.monotonic() - began < .25
    assert 'Too hot. Turn the heat off.' in said
    link.bad = False
    while (device.isUnsent(POWER) or device.isUnsent(AIR)) and time.monotonic() - began < 5:
        time.sleep(.01)
    assert device.create_msg(POWER, 0) in link.packets
    assert device.create_msg(AIR, 100) in link.packets
    assert device.create_msg(POWER, base_plan().power_at(0)) not in link.packets[1:]
    session.stop()
    device.stop()


def test_letting_go_drops_what_was_not_sent() -> None:
    aw = window()
    ArtisanPlanRoaster(aw).release_recovery()
    aw.santoker.dropUnsent.assert_called_once_with(POWER, AIR)
    aw.santoker = None
    ArtisanPlanRoaster(aw).release_recovery()


def test_marking_drop_cancels_queued_orders_before_the_next_tick() -> None:
    aw = window()
    aw.qmc.ToggleMonitor = lambda: setattr(aw.qmc, 'flagon', True)
    session = PlanSession(ArtisanPlanRoaster(aw), strength=lambda: (1.5, 10))
    aw.roastPlanSession = session
    aw.santokerSendMessage.side_effect = session.outgoing
    assert session.start(base_plan(), Mode.ROAST) == []
    recording(aw, samples=3, charge=1)
    session.sampled()
    before_drop = session.state
    assert before_drop is State.PLAN_ROASTING
    aw.qmc.timeindex[6] = 2
    ApplicationWindow.markSantokerDrop(aw)
    aw.santoker.dropUnsent.assert_called_once_with(POWER, AIR)
    aw.qmc.timeindex[6] = 0
    session.sampled()
    assert session.state is State.IDLE


def test_stopping_the_monitor_cancels_the_plan_before_the_driver_drains() -> None:
    aw = window()
    aw.qmc.ToggleMonitor = lambda: setattr(aw.qmc, 'flagon', True)
    session = PlanSession(ArtisanPlanRoaster(aw), strength=lambda: (1.5, 10))
    aw.roastPlanSession = session
    aw.santokerSendMessage.side_effect = session.outgoing
    assert session.start(base_plan(), Mode.ROAST) == []
    recording(aw, samples=3, charge=1)
    session.sampled()
    device = aw.santoker
    aw.santokerDiagnosticsSession = None
    aw.santokerWarmupController.stop_monitoring = Mock()
    device.stop = Mock(side_effect=lambda: device.dropUnsent.assert_called_once_with(POWER, AIR))
    ApplicationWindow.stopSantokerMonitoring(aw)
    assert session.state is State.IDLE
    device.stop.assert_called_once_with()


def test_no_power_if_charge_and_drop_arrive_together_before_the_next_tick() -> None:
    aw = window()
    aw.qmc.ToggleMonitor = lambda: setattr(aw.qmc, 'flagon', True)
    session = PlanSession(ArtisanPlanRoaster(aw), strength=lambda: (1.5, 10))
    aw.roastPlanSession = session
    aw.santokerSendMessage.side_effect = session.outgoing
    assert session.start(base_plan(), Mode.ROAST) == []
    recording(aw, samples=3, charge=1)
    aw.qmc.timeindex[6] = 2
    ApplicationWindow.markSantokerDrop(aw)
    aw.santokerSendMessage.assert_not_called()
    assert session.state is State.DONE


def test_warmup_off_that_is_still_owed_is_not_reported_as_done() -> None:
    aw = window()
    roaster = ArtisanPlanRoaster(aw)
    assert roaster.press(Do.WARMUP_OFF)
    aw.santokerWarmupController.off_owed = lambda: True
    assert not roaster.press(Do.WARMUP_OFF)


def test_recovery_after_a_lost_connection_is_let_go_and_taken_back() -> None:
    aw = recording(window())
    controls = aw.santokerControlController
    controls.mark_charge(aw.santoker)
    roaster = ArtisanPlanRoaster(aw)
    roaster.release_recovery()
    assert controls.intended_controls() == {}
    roaster.rearm_recovery()
    intended = controls.intended_controls()
    assert (intended[MACHINE_ON], intended[HEATING_ON], intended[POWER], intended[AIR]) == (1, 1, 50, 40)


@pytest.mark.parametrize('outage', [15.0, 15.1])
def test_recovery_on_the_first_frame_after_a_busy_window(outage: float) -> None:
    aw = window()
    aw.qmc.ToggleMonitor = lambda: setattr(aw.qmc, 'flagon', True)
    now = 1000.0
    session = PlanSession(ArtisanPlanRoaster(aw), strength=lambda: (1.5, 10), clock=lambda: now)
    aw.roastPlanSession = session
    aw.santokerSendMessage.side_effect = session.outgoing
    aw.santoker.setMachineOn = Mock(return_value=True)
    controls = aw.santokerControlController
    assert session.start(base_plan(), Mode.ROAST) == []
    recording(aw, samples=2, charge=1)
    controls.mark_charge(aw.santoker)
    session.sampled()
    before_outage = session.state
    assert before_outage is State.PLAN_ROASTING
    now += 20
    session.connection_changed(False, 1000.0)
    controls.note_transport_loss(active_roast=True, device=aw.santoker)
    assert controls.restoration_pending()
    session.connection_changed(True, 1000.0 + outage)
    controls.reconcile_after_frame(1, 0, aw.santoker)
    if outage > 15:
        assert session.state is State.NOBODY
        assert not controls.restoration_pending()
        aw.santoker.setMachineOn.assert_not_called()
    else:
        assert session.state is State.PLAN_ROASTING
        aw.santoker.setMachineOn.assert_called_once_with(1)
    session.stop()


def test_419_fahrenheit_cuts_heat_without_a_first_power_order() -> None:
    aw = window()
    aw.qmc.mode = aw.qmc.mode_tempsliders = 'F'
    aw.qmc.ToggleMonitor = lambda: setattr(aw.qmc, 'flagon', True)
    session = PlanSession(ArtisanPlanRoaster(aw), strength=lambda: (1.5, 10))
    aw.roastPlanSession = session
    aw.santokerSendMessage.side_effect = session.outgoing
    assert session.start(base_plan(), Mode.ROAST) == []
    recording(aw, samples=2, charge=1)
    aw.qmc.temp2[-1] = 419.0
    session.sampled()
    assert [call.args for call in aw.santokerSendMessage.call_args_list] == [(POWER, 0), (AIR, 100)]
    session.stop()


def test_first_crack_is_marked_where_the_session_puts_it() -> None:
    aw = recording(window())
    qmc = aw.qmc
    seen: list[int] = []

    def mark() -> None:
        assert qmc.remote_command_active
        seen.append(qmc.autoFCsIdx)
        qmc.timeindex[2] = qmc.autoFCsIdx or len(qmc.timex) - 1

    qmc.mark1Cstart = mark
    aw.roastPlanSession = SimpleNamespace(crack_elapsed_s=90.6)
    assert ArtisanPlanRoaster(aw).press(Do.FC_START)
    assert qmc.timex[qmc.timeindex[2]] == 90.0
    assert seen == [60]
    assert qmc.autoFCsIdx == 0  # a mark by hand is not moved

    qmc.timeindex[2] = 0
    aw.roastPlanSession = None
    assert ArtisanPlanRoaster(aw).press(Do.FC_START)
    assert qmc.timeindex[2] == 99


def test_drop_is_marked_at_the_peak_and_only_once() -> None:
    aw = recording(window())
    qmc = aw.qmc
    presses: list[int] = []

    def mark() -> None:
        assert qmc.remote_command_active
        presses.append(qmc.autoDropIdx)
        # As Artisan: a second press takes the mark away again.
        qmc.timeindex[6] = 0 if qmc.timeindex[6] else qmc.autoDropIdx

    qmc.markDrop = mark
    roaster = ArtisanPlanRoaster(aw)
    roaster.mark_drop_at(120.2)
    assert qmc.timex[qmc.timeindex[6]] == 120.0
    roaster.mark_drop_at(123.0)
    assert presses == [80]
    assert qmc.timeindex[6] == 80


def test_a_refused_drop_leaves_the_button_as_it_was() -> None:
    aw = recording(window())
    aw.qmc.markDrop = Mock()
    ArtisanPlanRoaster(aw).mark_drop_at(120.0)
    aw.qmc.markDrop.assert_called_once_with()
    assert aw.qmc.autoDropIdx == 0
    aw.qmc.markDrop.side_effect = ValueError('bad mark')
    with pytest.raises(ValueError, match='bad mark'):
        ArtisanPlanRoaster(aw).mark_drop_at(120.0)
    assert aw.qmc.autoDropIdx == 0


def test_does_not_press_a_marked_crack_again() -> None:
    aw = recording(window())
    aw.qmc.timeindex[2] = 50
    assert ArtisanPlanRoaster(aw).press(Do.FC_START)
    aw.qmc.mark1Cstart.assert_not_called()


def test_the_record_stays_with_its_own_roast() -> None:
    aw = recording(window())
    roaster = ArtisanPlanRoaster(aw)
    roaster.keep_record({'version': 1})
    assert aw.qmc.roastPlanRecord == {'version': 1}
    # RESET came first: the next roast must not get this record.
    aw.qmc.roastPlanRecord = None
    aw.qmc.timeindex = [-1, 0, 0, 0, 0, 0, 0, 0]
    roaster.keep_record({'version': 1})
    assert aw.qmc.roastPlanRecord is None


# -- together --------------------------------------------------------------


def test_start_wires_the_session_to_artisan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ini = QSettings(str(tmp_path / 'settings.ini'), QSettings.Format.IniFormat)
    monkeypatch.setattr('artisanlib.roastplan.artisan.QSettings', lambda: ini)
    aw = window()
    aw.qmc.ToggleMonitor = lambda: setattr(aw.qmc, 'flagon', True)
    session = start_roast_plan(aw, tmp_path)
    assert isinstance(session, PlanSession)
    assert aw.roastPlanSession is session
    assert aw.roastPlanStore.plans() == []
    aw.roastPlanStore.save(base_plan())
    assert len(list((tmp_path / 'roastplans').glob('*.json'))) == 1

    assert session.start(base_plan(), Mode.ROAST) == []
    assert session.state is State.WARMING
    assert aw.qmc.plan_active
    # Artisan's own signal after each sample drives it.
    shown: list[object] = []
    session.shown.connect(shown.append)
    aw.qmc.updategraphicsSignal.emit()
    QApplication.processEvents()
    assert len(shown) == 1
    session.stop()
    assert not aw.qmc.plan_active
    aw.setSantokerWarmup.assert_called_with(False)
