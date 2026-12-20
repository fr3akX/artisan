from __future__ import annotations

import asyncio
from dataclasses import replace
import inspect
import json
import os
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock
from uuid import UUID

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QObject, pyqtSignal  # noqa: E402
from PyQt6.QtWidgets import QApplication, QDialog  # noqa: E402
import pytest  # noqa: E402

from artisanlib.roastserver.contract import IdentityOrganization, IdentityUser, ServerIdentity  # noqa: E402
from artisanlib.roastserver.live_client import Connection, LinkStatus  # noqa: E402
from artisanlib.roastserver.live_protocol import Command, RoasterView, SliderSpec  # noqa: E402
from artisanlib.roastserver.live_rules import Do  # noqa: E402
from artisanlib.roastserver.live_protocol import steady_ms  # noqa: E402
from artisanlib.roastserver.live_station import (  # noqa: E402
    ArtisanRoaster,
    LinkThread,
    LiveStation,
    start_live_station,
)
from artisanlib.roastserver.presentation import LiveStatusWidget  # noqa: E402
from artisanlib.roastserver.settings import ConnectorSettings, PendingConnection  # noqa: E402

ORIGIN = 'https://roast.example'
COMMAND_ID = '0b6f1c1e-6a3c-4d0e-9a53-0d2f3a8f6b11'
AIR = SliderSpec(index=0, name='Air', minimum=0, maximum=100, step=1)
NO_EVENTS: tuple[float | None, ...] = (None,) * 8


@pytest.fixture(scope='module', autouse=True)
def qapp() -> QApplication:
    application = QApplication.instance()
    if application is None:
        application = QApplication([])
    return cast(QApplication, application)


def identity() -> ServerIdentity:
    return ServerIdentity(
        user=IdentityUser(
            id=UUID('11111111-1111-4111-8111-111111111111'),
            email='owner@example.com',
            nickname='Owner',
        ),
        organization=IdentityOrganization(
            id=UUID('22222222-2222-4222-8222-222222222222'),
            name='Roastery',
            slug='roastery',
        ),
        role='admin',
    )


def settings(**changes: Any) -> ConnectorSettings:
    base = ConnectorSettings(
        origin=ORIGIN,
        enabled=True,
        automatic_upload=False,
        client_instance_uuid=UUID('44444444-4444-4444-8444-444444444444'),
        identity=identity(),
        cache_limit_bytes=512 * 1024 * 1024,
        configuration_geometry=None,
        browser_geometry=None,
        pending_connection=None,
        live_share=True,
        live_remote_control=True,
    )
    return replace(base, **changes)


def idle_view(**changes: Any) -> RoasterView:
    base = RoasterView(
        monitoring=True,
        recording=False,
        samples=0,
        elapsed_s=None,
        events=NO_EVENTS,
        bt=150.0,
        et=180.0,
        bt_ror=None,
        et_ror=None,
        sliders=(AIR,),
        slider_values=((0, 40.0),),
        warmup_available=True,
        warmup_on=False,
        warmup_target_c=200.0,
        roaster_ready=True,
        charged=False,
        unsaved=False,
        dialog_open=False,
        remote_control=False,
        display_unit='C',
    )
    return replace(base, **changes)


def roasting_view(**changes: Any) -> RoasterView:
    events: tuple[float | None, ...] = (31.0, *NO_EVENTS[1:])
    return idle_view(**{'recording': True, 'samples': 400, 'elapsed_s': 402.0, 'events': events, 'charged': True, **changes})


class FakeRoaster:
    def __init__(self, view: RoasterView) -> None:
        self.current = view
        self.performed: list[Do] = []
        self.announced: list[str] = []
        self.accepts = True
        self.curve: list[tuple[float, float | None, float | None, float | None]] = [(0.0, 100.0, 150.0, None), (1.0, 101.0, 150.0, 60.0)]

    def view(self) -> RoasterView:
        return self.current

    def samples(self) -> list[tuple[float, float | None, float | None, float | None]]:
        return list(self.curve)

    def perform(self, do: Do, _command: Command) -> bool:
        self.performed.append(do)
        if self.accepts and do is Do.DROP:
            events = list(self.current.events)
            events[6] = 600.0
            self.current = replace(self.current, events=tuple(events))
        return self.accepts

    def announce(self, text: str) -> None:
        self.announced.append(text)


class FakeLink:
    def __init__(self) -> None:
        self.configured: list[tuple[str | None, str | None]] = []
        self.states: list[dict[str, Any]] = []
        self.histories: list[dict[str, Any] | None] = []
        self.results: list[dict[str, Any]] = []
        self.stopped = False

    def configure(self, origin: str | None, hello: str | None) -> None:
        self.configured.append((origin, hello))

    def offer_state(self, text: str) -> None:
        self.states.append(json.loads(text))

    def offer_history(self, text: str | None) -> None:
        self.histories.append(None if text is None else json.loads(text))

    def send_result(self, command_id: str, text: str) -> None:
        result = json.loads(text)
        assert result['id'] == command_id
        self.results.append(result)

    def stop(self) -> None:
        self.stopped = True


class Scene:
    def __init__(self, view: RoasterView, **setting_changes: Any) -> None:
        self.now = 10_000
        self.roaster = FakeRoaster(view)
        self.link = FakeLink()
        self.statuses: list[tuple[LinkStatus, bool]] = []
        self.station = LiveStation(
            roaster=self.roaster,
            link=self.link,
            artisan_version='4.1.0',
            clock_ms=lambda: self.now,
        )
        self.station.statusChanged.connect(lambda status, remote: self.statuses.append((status, remote)))
        self.station.identity_changed(identity())
        self.station.settings_changed(settings(**setting_changes))

    def hello(self) -> dict[str, Any]:
        origin, hello = self.link.configured[-1]
        assert origin == ORIGIN
        assert hello is not None
        return cast('dict[str, Any]', json.loads(hello))

    def command(self, action: str, *, age: int | None = 100, waited: int = 0, **fields: Any) -> dict[str, Any]:
        before = len(self.link.results)
        arrived = self.now - waited
        self.station.command_arrived(
            Command(
                id=COMMAND_ID,
                action=action,
                slider_index=fields.get('slider_index'),
                slider_value=fields.get('slider_value'),
                target_c=fields.get('target_c'),
                by='Maris',
                age_ms=age or 0,
                t=0,
            ),
            age,
            arrived,
        )
        assert len(self.link.results) == before + 1
        return self.link.results[-1]


def roast_id(scene: Scene) -> str | None:
    return cast('str | None', scene.link.states[-1]['roast']['id'])


def test_links_only_when_enabled_shared_and_signed_in() -> None:
    scene = Scene(idle_view())
    hello = scene.hello()
    assert hello['instance'] == '44444444-4444-4444-8444-444444444444'
    assert hello['artisan_version'] == '4.1.0'
    assert hello['remote_control'] is True
    assert hello['display_unit'] == 'C'
    assert hello['sliders'] == [{'index': 0, 'name': 'Air', 'min': 0, 'max': 100, 'step': 1}]
    assert hello['warmup']['available'] is True

    pending = PendingConnection(origin='https://other.example', identity=identity())
    for off in ({'enabled': False}, {'live_share': False, 'live_remote_control': False}, {'pending_connection': pending}):
        scene.station.settings_changed(settings(**off))
        assert scene.link.configured[-1] == (None, None)
        scene.station.settings_changed(settings())
        assert scene.link.configured[-1][0] == ORIGIN
    scene.station.identity_changed(None)
    assert scene.link.configured[-1] == (None, None)
    # While off, nothing is sent.
    sent = len(scene.link.states)
    scene.station.sampled()
    assert len(scene.link.states) == sent


def test_remote_control_switch_reaches_the_hello_and_the_state() -> None:
    scene = Scene(idle_view(), live_remote_control=False)
    assert scene.hello()['remote_control'] is False
    scene.station.sampled()
    assert scene.link.states[-1]['remote_control'] is False
    scene.station.settings_changed(settings())
    assert scene.hello()['remote_control'] is True
    assert scene.link.states[-1]['remote_control'] is True


def test_state_follows_samples_changes_and_idle_time() -> None:
    scene = Scene(idle_view())
    scene.station.sampled()
    first = len(scene.link.states)
    assert first >= 1
    assert scene.link.states[-1]['readings']['bt'] == 150.0
    assert [state['seq'] for state in scene.link.states] == sorted({state['seq'] for state in scene.link.states})

    # Readings alone: at most one state a second.
    scene.now += 300
    scene.roaster.current = idle_view(bt=151.0)
    scene.station.sampled()
    assert len(scene.link.states) == first
    scene.now += 700
    scene.station.sampled()
    assert len(scene.link.states) == first + 1
    assert scene.link.states[-1]['readings']['bt'] == 151.0

    # Anything else: at once.
    scene.now += 100
    scene.roaster.current = idle_view(bt=151.0, slider_values=((0, 55.0),))
    scene.station.sampled()
    assert len(scene.link.states) == first + 2
    assert scene.link.states[-1]['sliders'] == [{'index': 0, 'value': 55.0}]

    # Nothing sampling (Artisan is OFF): the clock tick sends a state every 5 s, and a change at once.
    scene.roaster.current = idle_view(monitoring=False, bt=None, et=None)
    scene.station.tick()
    count = len(scene.link.states)
    scene.now += 4000
    scene.station.tick()
    assert len(scene.link.states) == count
    scene.now += 1000
    scene.station.tick()
    assert len(scene.link.states) == count + 1
    scene.roaster.current = idle_view(monitoring=False, bt=None, et=None, unsaved=True)
    scene.station.tick()
    assert scene.link.states[-1]['attention'] == 'The last roast is not saved.'


def test_roast_id_is_made_at_start_and_kept_until_the_next() -> None:
    scene = Scene(idle_view())
    scene.station.sampled()
    assert roast_id(scene) is None

    scene.roaster.current = roasting_view(events=NO_EVENTS, charged=False)
    scene.station.sampled()
    first = roast_id(scene)
    assert first is not None
    assert len(first) == 32
    # CHARGE gives the roast Artisan's own UUID; the link's id must not change with it.
    scene.roaster.current = roasting_view()
    scene.station.sampled()
    assert roast_id(scene) == first
    # After the roast, the curve is still that roast's.
    scene.roaster.current = idle_view()
    scene.station.sampled()
    assert roast_id(scene) == first
    scene.roaster.current = roasting_view(events=NO_EVENTS, charged=False)
    scene.station.sampled()
    assert roast_id(scene) not in {None, first}


def test_history_is_offered_only_for_a_roast_being_recorded() -> None:
    scene = Scene(idle_view())
    scene.station.history_wanted()
    assert scene.link.histories == [None]

    scene.roaster.current = roasting_view()
    scene.station.sampled()
    scene.station.history_wanted()
    history = scene.link.histories[-1]
    assert history is not None
    assert history['roast_id'] == roast_id(scene)
    assert history['samples'] == [[0.0, 100.0, 150.0, None], [1.0, 101.0, 150.0, 60.0]]


def test_remote_command_acts_announces_and_reports() -> None:
    scene = Scene(roasting_view())
    scene.station.sampled()
    states = len(scene.link.states)

    result = scene.command('drop')

    assert result == {'type': 'result', 'id': COMMAND_ID, 'ok': True, 'code': None, 'message': None}
    assert scene.roaster.performed == [Do.DROP]
    assert scene.roaster.announced == ['Remote: DROP (Maris)']
    # What changed is on its way at once, not with the next sample.
    assert len(scene.link.states) == states + 1
    assert scene.link.states[-1]['roast']['events']['drop'] == 600.0


def test_two_drops_never_undo() -> None:
    scene = Scene(roasting_view())
    assert scene.command('drop')['ok'] is True
    assert scene.command('drop')['ok'] is True
    assert scene.roaster.performed == [Do.DROP]
    assert len(scene.roaster.announced) == 1


def test_refusal_reaches_the_phone_and_nothing_is_pressed() -> None:
    scene = Scene(roasting_view(), live_remote_control=False)

    result = scene.command('drop')

    assert (result['ok'], result['code']) == (False, 'remote_control_off')
    assert result['message']
    assert scene.roaster.performed == []
    assert scene.roaster.announced == []
    # The probe is answered all the same: it measures, it touches nothing.
    assert scene.command('probe')['ok'] is True
    assert scene.roaster.performed == []


def test_command_that_waited_on_the_window_thread_expires() -> None:
    scene = Scene(roasting_view())
    assert scene.command('drop', age=2000, waited=1001)['code'] == 'expired'
    assert scene.roaster.performed == []
    assert scene.command('drop', age=2000, waited=1000)['ok'] is True
    # Before the hub's clock is known, an age cannot be given: not "new".
    late = Scene(roasting_view())
    assert late.command('drop', age=None)['code'] == 'expired'


def test_artisan_that_does_not_take_the_command_is_reported() -> None:
    scene = Scene(roasting_view(events=NO_EVENTS, charged=False, samples=20))
    scene.roaster.accepts = False

    result = scene.command('charge')

    assert (result['ok'], result['code']) == (False, 'not_possible_now')
    assert scene.roaster.performed == [Do.CHARGE]
    assert scene.roaster.announced == []

    def broken(_do: Do, _command: Command) -> bool:
        raise RuntimeError('Artisan raised')

    scene.roaster.perform = broken  # type: ignore[method-assign, assignment]
    assert scene.command('dry_end')['code'] == 'not_possible_now'


def test_dialog_open_refuses_and_shows_attention() -> None:
    scene = Scene(roasting_view(dialog_open=True))
    scene.station.sampled()
    assert scene.link.states[-1]['attention'] == 'A window is waiting for an answer on the computer.'
    assert scene.command('drop')['code'] == 'needs_attention'
    assert scene.roaster.performed == []


def test_slider_and_warmup_commands_say_what_they_did() -> None:
    scene = Scene(idle_view())
    assert scene.command('slider', slider_index=0, slider_value=55.0)['ok'] is True
    assert scene.command('warmup_target', target_c=210.0)['ok'] is True
    assert scene.command('warmup_on')['ok'] is True
    assert scene.roaster.performed == [Do.SLIDER, Do.WARMUP_TARGET, Do.WARMUP_ON]
    assert scene.roaster.announced == [
        'Remote: Air 55 (Maris)',
        'Remote: WARM-UP TARGET 210 °C (Maris)',
        'Remote: WARM-UP ON (Maris)',
    ]


def test_link_loss_presses_nothing_and_status_is_shown() -> None:
    scene = Scene(roasting_view())
    scene.station.sampled()
    for status in (LinkStatus.CONNECTED, LinkStatus.CONNECTING, LinkStatus.CONNECTED, LinkStatus.REFUSED):
        scene.station.status_arrived(status)
    assert scene.roaster.performed == []
    assert scene.statuses[-4:] == [
        (LinkStatus.CONNECTED, True),
        (LinkStatus.CONNECTING, True),
        (LinkStatus.CONNECTED, True),
        (LinkStatus.REFUSED, True),
    ]
    # Sharing switched off: the mark goes away whatever the link last said.
    scene.station.settings_changed(settings(live_share=False, live_remote_control=False))
    assert scene.statuses[-1] == (LinkStatus.OFF, False)


def test_changed_slider_setup_is_announced_again() -> None:
    scene = Scene(idle_view())
    configured = len(scene.link.configured)
    scene.station.sampled()
    assert len(scene.link.configured) == configured
    power = SliderSpec(index=3, name='Power', minimum=0, maximum=100, step=5)
    scene.roaster.current = idle_view(sliders=(AIR, power), slider_values=((0, 40.0), (3, 50.0)), display_unit='F')
    scene.station.sampled()
    assert len(scene.link.configured) == configured + 1
    hello = scene.hello()
    assert [slider['name'] for slider in hello['sliders']] == ['Air', 'Power']
    assert hello['display_unit'] == 'F'


def test_shutdown_stops_the_link() -> None:
    scene = Scene(idle_view())
    scene.station.shutdown()
    assert scene.link.stopped
    sent = len(scene.link.states)
    scene.station.sampled()
    scene.station.tick()
    assert len(scene.link.states) == sent


def test_link_thread_starts_and_stops(qapp: QApplication) -> None:
    attempts: list[str] = []

    async def unreachable(url: str, _credential: str) -> Connection:
        attempts.append(url)
        raise OSError('nobody there')

    credentials = SimpleNamespace(get=lambda _origin: 'secret')
    thread = LinkThread(credentials=cast(Any, credentials), connector=unreachable)
    statuses: list[object] = []
    thread.statusArrived.connect(statuses.append)
    thread.configure(ORIGIN, '{"type":"hello"}')
    for _ in range(400):
        qapp.processEvents()
        if attempts and statuses:
            break
        asyncio.run(asyncio.sleep(0.005))
    assert attempts == ['wss://roast.example/api/v1/live/station']
    assert LinkStatus.CONNECTING in statuses

    thread.stop()

    assert not thread.running
    # Stopping twice, and calls after stopping, are harmless.
    thread.stop()
    thread.offer_state('{}')


def test_status_mark_text() -> None:
    mark = LiveStatusWidget()
    assert mark.isHidden()
    mark.show_status(LinkStatus.CONNECTING, False)
    assert (mark.isHidden(), mark.text()) == (False, 'Live link…')
    mark.show_status(LinkStatus.CONNECTED, False)
    assert mark.text() == 'Live'
    mark.show_status(LinkStatus.CONNECTED, True)
    assert mark.text() == 'Live · remote control'
    mark.show_status(LinkStatus.REFUSED, True)
    assert mark.text() == 'Live link refused'
    mark.show_status(LinkStatus.DUPLICATE, True)
    assert mark.text() == 'Live link: second Artisan'
    mark.show_status(LinkStatus.NO_CREDENTIAL, True)
    assert mark.text() == 'Live link: no credential'
    assert 'did not accept' not in mark.toolTip()
    mark.show_status(LinkStatus.OFF, False)
    assert mark.isHidden()


# -- the adapter over Artisan's window -------------------------------------


class FakeWarmupController:
    def __init__(self) -> None:
        self.desired_temp_c = 200.0
        self.latched = False
        self.desired: bool | None = False

    def is_charge_latched(self) -> bool:
        return self.latched

    def desired_enabled(self) -> bool | None:
        return self.desired


def window(**qmc_changes: Any) -> SimpleNamespace:
    """A stand-in for Artisan's main window with the X3 preset's sliders."""
    qmc = SimpleNamespace(
        flagon=True,
        flagstart=False,
        mode='C',
        mode_tempsliders='C',
        timex=[],
        temp1=[],
        temp2=[],
        delta2=[],
        on_timex=[0.0, 1.0],
        on_temp1=[180.0, 181.0],
        on_temp2=[150.0, 151.0],
        rateofchange1=3.0,
        rateofchange2=6.0,
        timeindex=[-1, 0, 0, 0, 0, 0, 0, 0],
        safesaveflag=False,
        remote_command_active=False,
        flagsamplingthreadrunning=True,
        device=134,
        OffMonitor=Mock(),
        etypesf=lambda n: ['Air', 'Drum', 'Warm-up', 'Power'][n],
        ToggleMonitor=Mock(),
        ToggleRecorder=Mock(),
        markCharge=Mock(),
        markDryEnd=Mock(),
        mark1Cstart=Mock(),
        mark1Cend=Mock(),
        mark2Cstart=Mock(),
        mark2Cend=Mock(),
        markDrop=Mock(),
        markCoolEnd=Mock(),
        disconnectProbes=Mock(),
        reset=Mock(return_value=True),
    )
    for name, value in qmc_changes.items():
        setattr(qmc, name, value)
    values = [40, 60, 0, 50]
    aw = SimpleNamespace(
        qmc=qmc,
        eventslideractions=[11, 11, 0, 11],
        eventslidermin=[0, 0, 0, 0],
        eventslidermax=[100, 100, 100, 100],
        eventslidervalues=values,
        eventSliderStepSize=lambda n: 5 if n == 3 else 1,
        santokerWarmup=True,
        santokerWarmupController=FakeWarmupController(),
        santoker=SimpleNamespace(isHeaderReady=lambda: True, getWarmup=lambda: False),
        setSantokerWarmup=Mock(return_value=True),
        setSantokerWarmupTarget=Mock(return_value=True),
        sendmessage=Mock(),
    )

    def add_event(value: int, etype: int, _record: bool, _fire: bool, _force: bool) -> None:
        values[etype] = value

    aw.addEvent_internal = Mock(side_effect=add_event)
    return aw


def roaster(aw: SimpleNamespace) -> ArtisanRoaster:
    return ArtisanRoaster(cast(Any, aw))


def recording(**qmc_changes: Any) -> SimpleNamespace:
    return window(
        **{
            'flagstart': True,
            'timex': [0.0, 1.0, 2.0, 3.0, 4.0],
            'temp1': [180.0, 181.0, 182.0, 183.0, 184.0],
            'temp2': [150.0, 149.0, 148.0, 149.0, 151.0],
            'delta2': [None, -60.0, -60.0, 60.0, 120.0],
            'timeindex': [1, 0, 0, 0, 0, 0, 0, 0],
            **qmc_changes,
        }
    )


def command(action: str = 'drop', **fields: Any) -> Command:
    return Command(
        id=COMMAND_ID,
        action=action,
        slider_index=fields.get('slider_index'),
        slider_value=fields.get('slider_value'),
        target_c=fields.get('target_c'),
        by='Maris',
        age_ms=0,
        t=0,
    )


def test_view_while_monitoring_uses_the_monitoring_lists() -> None:
    view = roaster(window()).view()
    assert (view.monitoring, view.recording, view.samples) == (True, False, 0)
    assert (view.bt, view.et) == (151.0, 181.0)
    assert (view.bt_ror, view.et_ror) == (6.0, 3.0)
    assert view.elapsed_s is None
    assert view.events == NO_EVENTS
    assert view.display_unit == 'C'
    assert not view.remote_control
    assert not view.dialog_open
    off = roaster(window(flagon=False)).view()
    assert (off.bt, off.et, off.bt_ror, off.et_ror) == (None, None, None, None)


def test_events_and_roast_time_come_from_timeindex() -> None:
    view = roaster(recording(timeindex=[1, 0, 3, 0, 0, 0, 4, 0])).view()
    assert (view.recording, view.samples, view.elapsed_s) == (True, 5, 4.0)
    assert view.events == (1.0, None, 3.0, None, None, None, 4.0, None)
    assert view.charged
    assert (view.bt, view.et) == (151.0, 184.0)
    # An index beyond the recorded samples is still a marked event: reading it as
    # "not marked" would let a second DROP through, and Artisan's button undoes.
    odd = roaster(recording(timeindex=[9, 0, 0, 0, 0, 0, 9, 0])).view()
    assert odd.events[0] == 4.0
    assert odd.events[6] == 4.0
    assert odd.charged


def test_view_in_fahrenheit_is_sent_in_celsius() -> None:
    aw = window(mode='F', on_temp2=[390.0, 392.0], on_temp1=[400.0, 428.0], rateofchange2=18.0, rateofchange1=9.0)
    view = roaster(aw).view()
    assert view.display_unit == 'F'
    assert view.bt == pytest.approx(200.0)
    assert view.et == pytest.approx(220.0)
    assert view.bt_ror == pytest.approx(10.0)
    assert view.et_ror == pytest.approx(5.0)
    assert view.warmup_target_c == 200.0
    samples = roaster(recording(mode='F', temp2=[212.0] * 5, temp1=[392.0] * 5, delta2=[None, 18.0, 18.0, 18.0, 18.0])).samples()
    assert samples[1] == pytest.approx((1.0, 100.0, 200.0, 10.0))
    assert samples[0][3] is None


def test_view_marks_missing_readings() -> None:
    aw = window(on_temp2=[150.0, -1], on_temp1=[180.0, float('nan')], rateofchange2=float('nan'), rateofchange1=None)
    view = roaster(aw).view()
    assert (view.bt, view.et, view.bt_ror, view.et_ror) == (None, None, None, None)
    assert roaster(window(on_temp2=[], on_temp1=[])).view().bt is None


def test_only_sliders_with_an_action_are_announced() -> None:
    view = roaster(window()).view()
    assert [(slider.index, slider.name, slider.minimum, slider.maximum, slider.step) for slider in view.sliders] == [
        (0, 'Air', 0.0, 100.0, 1.0),
        (1, 'Drum', 0.0, 100.0, 1.0),
        (3, 'Power', 0.0, 100.0, 5.0),
    ]
    assert view.slider_values == ((0, 40.0), (1, 60.0), (3, 50.0))


def test_warmup_is_read_without_touching_it() -> None:
    aw = window()
    view = roaster(aw).view()
    assert (view.warmup_available, view.warmup_on, view.warmup_target_c, view.roaster_ready, view.warmup_can_change) == (
        True,
        False,
        200.0,
        True,
        True,
    )
    aw.setSantokerWarmup.assert_not_called()

    aw.santoker = SimpleNamespace(isHeaderReady=lambda: True, getWarmup=lambda: True)
    assert roaster(aw).view().warmup_on is True
    # Not reported by the roaster yet: unknown, whatever Artisan asked for.
    aw.santoker = SimpleNamespace(isHeaderReady=lambda: False, getWarmup=lambda: None)
    aw.santokerWarmupController.desired = True
    waiting = roaster(aw).view()
    assert (waiting.warmup_on, waiting.roaster_ready, waiting.warmup_can_change) == (None, False, False)
    # After CHARGE it is still what the roaster reports.
    aw.santoker = SimpleNamespace(isHeaderReady=lambda: True, getWarmup=lambda: True)
    aw.santokerWarmupController.latched = True
    assert roaster(aw).view().charged
    assert roaster(aw).view().warmup_on is True
    # No roaster connected, and a setup without warm-up.
    aw.santoker = None
    assert roaster(aw).view().warmup_on is None
    assert roaster(aw).view().roaster_ready is False
    aw.santokerWarmup = False
    plain = roaster(aw).view()
    assert (plain.warmup_available, plain.warmup_on, plain.warmup_target_c) == (False, None, None)


def test_unsaved_and_open_dialog_are_seen(qapp: QApplication) -> None:
    assert roaster(window(safesaveflag=True, timex=[0.0, 1.0, 2.0])).view().unsaved is False
    assert roaster(window(safesaveflag=True, timex=[0.0, 1.0, 2.0, 3.0])).view().unsaved is True
    dialog = QDialog()
    dialog.setModal(True)
    dialog.show()
    qapp.processEvents()
    try:
        assert roaster(window()).view().dialog_open is True
    finally:
        dialog.close()
        dialog.deleteLater()
        qapp.processEvents()
    assert roaster(window()).view().dialog_open is False


def test_perform_presses_artisans_own_controls() -> None:
    aw = recording()
    adapter = roaster(aw)
    seen: list[bool] = []

    def drop() -> None:
        seen.append(aw.qmc.remote_command_active)
        aw.qmc.timeindex[6] = 4

    aw.qmc.markDrop.side_effect = drop

    assert adapter.perform(Do.DROP, command()) is True

    aw.qmc.markDrop.assert_called_once_with()
    # Artisan knew the press came from afar while it handled it, and only then.
    assert seen == [True]
    assert aw.qmc.remote_command_active is False

    for do, method, slot in (
        (Do.DRY_END, 'markDryEnd', 1),
        (Do.FC_START, 'mark1Cstart', 2),
        (Do.FC_END, 'mark1Cend', 3),
        (Do.SC_START, 'mark2Cstart', 4),
        (Do.SC_END, 'mark2Cend', 5),
        (Do.COOL_END, 'markCoolEnd', 7),
    ):
        getattr(aw.qmc, method).side_effect = lambda slot=slot: aw.qmc.timeindex.__setitem__(slot, 3)
        assert adapter.perform(do, command()) is True
        getattr(aw.qmc, method).assert_called_once_with()


def test_perform_reports_what_artisan_shows() -> None:
    # CHARGE that the inventory link cancelled: Artisan marks nothing.
    aw = recording(timeindex=[-1, 0, 0, 0, 0, 0, 0, 0])
    adapter = roaster(aw)
    assert adapter.perform(Do.CHARGE, command('charge')) is False
    aw.qmc.markCharge.assert_called_once_with()
    aw.qmc.markCharge.side_effect = lambda: aw.qmc.timeindex.__setitem__(0, 2)
    assert adapter.perform(Do.CHARGE, command('charge')) is True

    # ON and START are judged by Artisan's own flags.
    off = window(flagon=False)
    assert roaster(off).perform(Do.MONITOR_ON, command('monitor_on')) is False
    off.qmc.ToggleMonitor.side_effect = lambda: setattr(off.qmc, 'flagon', True)
    assert roaster(off).perform(Do.MONITOR_ON, command('monitor_on')) is True
    off.qmc.ToggleRecorder.side_effect = lambda: setattr(off.qmc, 'flagstart', True)
    assert roaster(off).perform(Do.START, command('start')) is True
    # OFF switches off for good, also with Artisan's "Keep ON": coming back ON by itself
    # could ask "Save profile?" with nobody there. The outcome is read, not assumed.
    toggles = off.qmc.ToggleMonitor.call_count
    assert roaster(off).perform(Do.MONITOR_OFF, command('monitor_off')) is False
    assert off.qmc.ToggleMonitor.call_count == toggles
    off.qmc.OffMonitor.assert_called_once_with(respectAlwaysON=False)
    off.qmc.OffMonitor.side_effect = lambda **_: setattr(off.qmc, 'flagon', False)
    assert roaster(off).perform(Do.MONITOR_OFF, command('monitor_off')) is True

    # RESET reports what Artisan's reset returned.
    idle = window()
    assert roaster(idle).perform(Do.RESET, command('reset')) is True
    idle.qmc.disconnectProbes.assert_called_once_with()
    idle.qmc.reset.return_value = False
    assert roaster(idle).perform(Do.RESET, command('reset')) is False

    # An exception inside Artisan never leaves the flag set.
    broken = recording()
    broken.qmc.markDrop.side_effect = RuntimeError('Artisan raised')
    with pytest.raises(RuntimeError):
        roaster(broken).perform(Do.DROP, command())
    assert broken.qmc.remote_command_active is False


def test_perform_moves_sliders_and_sets_warmup() -> None:
    aw = window(mode_tempsliders='F')
    adapter = roaster(aw)

    assert adapter.perform(Do.SLIDER, command('slider', slider_index=3, slider_value=70.0)) is True
    aw.addEvent_internal.assert_called_once_with(70, 3, True, True, True)
    assert aw.eventslidervalues[3] == 70

    assert adapter.perform(Do.WARMUP_ON, command('warmup_on')) is True
    aw.setSantokerWarmup.assert_called_once_with(True)
    assert adapter.perform(Do.WARMUP_OFF, command('warmup_off')) is True
    aw.setSantokerWarmup.assert_called_with(False)
    # The target field of Artisan is in the sliders' unit.
    assert adapter.perform(Do.WARMUP_TARGET, command('warmup_target', target_c=200.0)) is True
    assert aw.setSantokerWarmupTarget.call_args.args[0] == pytest.approx(392.0)
    aw.setSantokerWarmupTarget.return_value = False
    assert adapter.perform(Do.WARMUP_TARGET, command('warmup_target', target_c=200.0)) is False

    adapter.announce('Remote: DROP (Maris)')
    aw.sendmessage.assert_called_once_with('Remote: DROP (Maris)')


def test_arrival_time_survives_the_way_between_the_threads(qapp: QApplication) -> None:
    # The steady clock counts milliseconds since the computer started: after 25 days
    # it no longer fits in 32 bits. A command must not look late because of that.
    uptime_ms = 40 * 24 * 3600 * 1000

    async def unreachable(_url: str, _credential: str) -> Connection:
        raise OSError('nobody there')

    credentials = SimpleNamespace(get=lambda _origin: 'secret')
    thread = LinkThread(credentials=cast(Any, credentials), connector=unreachable)
    scene = Scene(roasting_view())
    scene.now = uptime_ms + 150
    thread.commandArrived.connect(scene.station.command_arrived)
    try:
        thread.commandArrived.emit(
            Command(id=COMMAND_ID, action='drop', slider_index=None, slider_value=None, target_c=None, by='Maris', age_ms=100, t=0),
            100,
            uptime_ms,
        )
        qapp.processEvents()
    finally:
        thread.stop()

    assert scene.link.results == [{'type': 'result', 'id': COMMAND_ID, 'ok': True, 'code': None, 'message': None}]
    assert scene.roaster.performed == [Do.DROP]


def test_view_knows_stopping_and_which_roasters_report_ready(qapp: QApplication) -> None:
    del qapp
    # Right after OFF the sampler is still running: Artisan disables its ON and START.
    assert roaster(window()).view().stopping is False
    assert roaster(window(flagon=False)).view().stopping is True
    assert roaster(window(flagon=False, flagsamplingthreadrunning=False)).view().stopping is False

    # A Santoker says when it is ready; any other roaster is ready while Artisan samples it.
    other = window(device=53)
    other.santoker = None
    other.santokerWarmup = False
    assert roaster(other).view().roaster_ready is True
    other.qmc.flagon = False
    assert roaster(other).view().roaster_ready is False
    silent = window()
    silent.santoker = None
    assert roaster(silent).view().roaster_ready is False


def test_nothing_in_the_station_raises_into_artisan(qapp: QApplication) -> None:
    del qapp
    # Artisan shows a window for every uncaught exception; from a sample slot
    # that would be one window a second in the middle of a roast.
    scene = Scene(roasting_view())

    def broken() -> RoasterView:
        raise RuntimeError('a list was empty')

    scene.roaster.view = broken  # type: ignore[method-assign]
    scene.station.sampled()
    scene.station.tick()
    scene.station.history_wanted()
    scene.station.settings_changed(settings())
    scene.station.identity_changed(identity())
    scene.station.status_arrived(LinkStatus.CONNECTED)
    # A command still gets an answer, and nothing is pressed.
    scene.station.command_arrived(
        Command(id=COMMAND_ID, action='drop', slider_index=None, slider_value=None, target_c=None, by='Maris', age_ms=1, t=0),
        1,
        scene.now,
    )
    assert scene.link.results[-1]['code'] == 'not_possible_now'
    assert scene.roaster.performed == []


def test_result_is_sent_even_if_the_message_line_fails(qapp: QApplication) -> None:
    del qapp
    scene = Scene(roasting_view())

    def broken(_text: str) -> None:
        raise RuntimeError('message line gone')

    scene.roaster.announce = broken  # type: ignore[method-assign, assignment]
    assert scene.command('drop')['ok'] is True
    assert scene.roaster.performed == [Do.DROP]


def test_station_clock_counts_through_sleep(qapp: QApplication) -> None:
    del qapp
    assert inspect.signature(LiveStation.__init__).parameters['clock_ms'].default is steady_ms


class FakeCanvasSignals(QObject):
    updategraphicsSignal = pyqtSignal()


class FakeControllerSignals(QObject):
    settingsChanged = pyqtSignal(object)
    identityChanged = pyqtSignal(object)


def test_start_live_station_wires_artisan_the_controller_and_the_link(qapp: QApplication) -> None:
    attempts: list[str] = []

    async def unreachable(url: str, _credential: str) -> Connection:
        attempts.append(url)
        raise OSError('nobody there')

    stand_in = window()
    aw = QObject()
    for name, value in vars(stand_in).items():
        setattr(aw, name, value)
    canvas = FakeCanvasSignals()
    stand_in.qmc.updategraphicsSignal = canvas.updategraphicsSignal
    controller = FakeControllerSignals()
    credentials = SimpleNamespace(get=lambda _origin: 'secret')

    station = start_live_station(cast(Any, aw), controller, cast(Any, credentials), '4.1.0', connector=unreachable)
    statuses: list[object] = []
    station.statusChanged.connect(lambda status, _remote: statuses.append(status))
    try:
        # Nothing connects until the operator shares the live state.
        controller.identityChanged.emit(identity())
        controller.settingsChanged.emit(settings(live_share=False, live_remote_control=False))
        for _ in range(20):
            qapp.processEvents()
        assert attempts == []

        controller.settingsChanged.emit(settings())
        for _ in range(400):
            qapp.processEvents()
            if attempts and LinkStatus.CONNECTING in statuses:
                break
            asyncio.run(asyncio.sleep(0.005))
        # The controller's settings reached the station, the station the link's
        # thread, and the link's news came back to the window's thread.
        assert attempts[0] == 'wss://roast.example/api/v1/live/station'
        assert LinkStatus.CONNECTING in statuses
        canvas.updategraphicsSignal.emit()
    finally:
        station.shutdown()
