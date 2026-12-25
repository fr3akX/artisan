#
# ABOUT
# Tests for the queue that sends to the Santoker during a roast plan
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
import threading
import time
from typing import Any
from unittest.mock import Mock, patch

import pytest

from artisanlib.santoker import Santoker
from artisanlib.santoker_controls import AIR, POWER
from artisanlib.santoker_outbox import Outbox


def until(done: Callable[[], bool], seconds: float = 3) -> bool:
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        time.sleep(.002)
    return done()


class Link:
    """A radio link that can hang, fail and come back."""

    def __init__(self) -> None:
        self.sent: list[bytes] = []
        self.tried: list[bytes] = []
        self.free = threading.Event()
        self.free.set()
        self.error: Exception | None = None
        self.online = True

    def send(self, packet: bytes) -> None:
        error = self.error
        self.tried.append(packet)
        assert self.free.wait(5)
        if error is not None:
            raise error
        self.sent.append(packet)


@pytest.fixture
def link() -> Link:
    return Link()


@pytest.fixture
def outbox(link: Link) -> Any:
    box = Outbox(link.send, lambda: link.online, retry_s=.01)
    yield box
    link.free.set()
    box.close(0)


def test_sends_in_order_without_holding_the_caller(link: Link, outbox: Outbox) -> None:
    link.free.clear()
    began = time.monotonic()
    outbox.put(b'a', b'a1')
    outbox.put(b'b', b'b1')
    outbox.put(b'c', b'c1')
    assert time.monotonic() - began < .5
    link.free.set()
    assert until(lambda: link.sent == [b'a1', b'b1', b'c1'])


def test_a_newer_order_replaces_one_that_still_waits(link: Link, outbox: Outbox) -> None:
    link.free.clear()
    outbox.put(b'x', b'x1')
    assert until(lambda: link.tried == [b'x1'])
    outbox.put(POWER, b'55')
    outbox.put(AIR, b'70')
    outbox.put(POWER, b'0')
    link.free.set()
    assert until(lambda: len(link.sent) == 3)
    assert link.sent == [b'x1', b'0', b'70']


def test_a_failed_order_is_tried_again_while_the_link_is_up(link: Link, outbox: Outbox) -> None:
    link.error = TimeoutError()
    outbox.put(POWER, b'50')
    assert until(lambda: len(link.tried) >= 3)
    assert outbox.unsent(POWER)
    link.error = None
    assert until(lambda: link.sent == [b'50'])
    assert until(lambda: not outbox.unsent(POWER))


def test_a_failed_order_is_not_sent_after_a_newer_one(link: Link, outbox: Outbox) -> None:
    link.free.clear()
    link.error = TimeoutError()
    outbox.put(POWER, b'50')
    assert until(lambda: link.tried == [b'50'])
    outbox.put(POWER, b'0')
    link.error = None
    link.free.set()
    assert until(lambda: b'0' in link.sent)
    time.sleep(.05)
    assert link.tried[-1] == b'0'


def test_an_order_that_always_fails_does_not_hold_the_others() -> None:
    sent: list[bytes] = []

    def send(packet: bytes) -> None:
        if packet == b'bad':
            raise ValueError
        sent.append(packet)

    box = Outbox(send, lambda: True, retry_s=.01)
    box.put(AIR, b'bad')
    assert until(lambda: box.unsent(AIR))
    time.sleep(.03)
    box.put(POWER, b'0')
    assert until(lambda: sent == [b'0'])
    box.close(0)


def test_a_failed_order_ends_with_the_link(link: Link, outbox: Outbox) -> None:
    link.free.clear()
    link.error = OSError()
    outbox.put(POWER, b'50')
    assert until(lambda: link.tried == [b'50'])
    link.online = False
    link.free.set()
    assert until(lambda: not outbox.unsent(POWER))
    assert len(link.tried) == 1


def test_dropped_orders_are_not_sent_even_if_the_first_try_failed(link: Link, outbox: Outbox) -> None:
    link.free.clear()
    link.error = TimeoutError()
    outbox.put(POWER, b'50')
    assert until(lambda: link.tried == [b'50'])
    outbox.put(AIR, b'70')
    outbox.put(b'w', b'off')
    outbox.drop({POWER, AIR})
    link.error = None
    link.free.set()
    assert until(lambda: b'off' in link.sent)
    time.sleep(.05)
    assert b'70' not in link.tried and link.tried.count(b'50') == 1


def test_closing_sends_what_waits_but_not_for_ever(link: Link) -> None:
    box = Outbox(link.send, lambda: link.online)
    box.put(b'w', b'off')
    box.close(1)
    assert link.sent == [b'off']
    box.put(POWER, b'50')
    time.sleep(.02)
    assert link.sent == [b'off']

    link.free.clear()
    box = Outbox(link.send, lambda: link.online)
    box.put(b'w', b'off')
    began = time.monotonic()
    box.close(.1)
    assert time.monotonic() - began < 1
    link.free.set()


class SlowBLE:
    """Bluetooth writes that wait and then fail, as 'ble_port.BLE.write' does."""

    _trace_transport = None

    def __init__(self, seconds: float) -> None:
        self.seconds = seconds
        self.packets: list[bytes] = []

    def send(self, packet: bytes) -> None:
        self.packets.append(packet)
        if self.seconds:
            time.sleep(self.seconds)
            raise TimeoutError

    def stop(self) -> None:
        pass


def connected(slow: SlowBLE) -> Santoker:
    device = Santoker()
    device._connect_using_ble = True
    device._ble_client = slow  # type: ignore[assignment]
    device._header_ready = True
    return device


def test_the_driver_sends_in_the_background_only_when_told() -> None:
    slow = SlowBLE(.3)
    device = connected(slow)
    with pytest.raises(TimeoutError):  # as always for a roast by hand
        device.send_msg(POWER, 50)
    device.sendInBackground()
    device.sendInBackground()
    began = time.monotonic()
    device.send_msg(POWER, 50)
    assert device.setAir(70)
    assert time.monotonic() - began < .2
    assert device.isUnsent(POWER) and device.isUnsent(AIR)
    device.dropUnsent(POWER, AIR)
    assert not device.isUnsent(AIR)
    slow.seconds = 0
    device.send_msg(Santoker.WARMUP, 0)
    device.stop()
    assert slow.packets[-1] == device.create_msg(Santoker.WARMUP, 0)


def test_the_driver_forgets_what_waits_when_the_link_goes() -> None:
    slow = SlowBLE(.2)
    device = connected(slow)
    device.sendInBackground()
    device.send_msg(POWER, 50)
    assert until(lambda: len(slow.packets) == 1)
    device.send_msg(AIR, 70)
    assert device._disconnected_handler is not None
    device._disconnected_handler()
    assert not device.isUnsent(AIR)
    assert until(lambda: not device.isUnsent(POWER))
    time.sleep(.05)
    assert slow.packets == [device.create_msg(POWER, 50)]
    slow.seconds = 0
    device.stop()


def test_nothing_waits_without_a_plan() -> None:
    device = Santoker()
    assert not device.isUnsent(POWER)
    device.dropUnsent(POWER)
    with patch.object(Santoker, 'send', Mock()) as send:
        device.send_msg(POWER, 50)
        send.assert_called_once()


def test_only_a_setting_is_replaced_by_a_newer_one(link: Link) -> None:
    slow = SlowBLE(0)
    device = connected(slow)
    device.sendInBackground()
    buttons = (1, 1, 2, 3, 1)
    link.free.clear()
    with patch.object(slow, 'send', side_effect=link.send):
        device.send_msg(Santoker.DRUM, 40)
        assert until(lambda: len(link.tried) == 1)
        for value in buttons:  # even two identical button presses are separate events
            device.send_msg(Santoker.CHARGE, value)
        for power in (10, 20, 30):
            device.send_msg(POWER, power)
        link.free.set()
        device.stop()
    assert link.sent == [device.create_msg(Santoker.DRUM, 40),
                         *(device.create_msg(Santoker.CHARGE, value) for value in buttons),
                         device.create_msg(POWER, 30)]


def test_offline_orders_do_not_cross_a_reconnection() -> None:
    slow = SlowBLE(0)
    device = connected(slow)
    device.sendInBackground()
    assert device._disconnected_handler is not None
    device._disconnected_handler()
    device.send_msg(POWER, 60)
    device._header_ready = True
    device.send_msg(AIR, 100)
    device.stop()
    assert slow.packets == [device.create_msg(AIR, 100)]


def test_warmup_on_cannot_overtake_a_failed_temperature_write() -> None:
    slow = SlowBLE(0)
    device = connected(slow)
    target = device.create_msg(Santoker.WARMUP_TEMP, 1850)
    on_queued = threading.Event()
    failed = False

    def send(packet: bytes) -> None:
        nonlocal failed
        if packet == target and not failed:
            failed = True
            assert on_queued.wait(3)
            raise TimeoutError
        slow.packets.append(packet)

    with patch.object(slow, 'send', side_effect=send):
        device.sendInBackground()
        assert device.requestWarmupOn(185)
        on_queued.set()
        device.stop()
    assert slow.packets == [target, device.create_msg(Santoker.WARMUP, 1)]


def test_off_replaces_on_even_while_the_target_is_stuck(link: Link) -> None:
    slow = SlowBLE(0)
    device = connected(slow)
    link.free.clear()
    with patch.object(slow, 'send', side_effect=link.send):
        device.sendInBackground()
        device.send_msg(Santoker.CHARGE, 1)
        assert until(lambda: len(link.tried) == 1)
        assert device.requestWarmupOn(185)
        assert device.setWarmup(False)
        link.free.set()
        device.stop()
    assert link.sent[1:] == [device.create_msg(Santoker.WARMUP, 0)]


def test_unchanged_off_report_can_confirm_off() -> None:
    handler = Mock()
    device = Santoker(warmup_handler=handler)
    device._header_ready = True
    device.register_reading(Santoker.WARMUP, bytes([0]))
    with patch.object(Santoker, 'send'):
        assert device.requestWarmupOn(185)
        assert device.setWarmup(False)
    handler.reset_mock()
    device.register_reading(Santoker.WARMUP, bytes([0]))
    device.register_reading(Santoker.WARMUP, bytes([0]))
    handler.assert_called_once_with(False)


def test_off_from_a_stopped_plan_still_retries_without_blocking_the_window() -> None:
    slow = SlowBLE(0)
    device = connected(slow)
    device.sendInBackground()
    assert device.requestWarmupOn(185)
    assert until(lambda: not device.isUnsent(Santoker.WARMUP))
    assert device._disconnected_handler is not None
    device._disconnected_handler()
    device.endBackgroundSending()
    device._header_ready = True
    slow.seconds = .2
    try:
        assert device.setWarmup(False)
        assert until(lambda: len(slow.packets) >= 3)
        assert device.isUnsent(Santoker.WARMUP)
        slow.seconds = 0
        assert until(lambda: not device.isUnsent(Santoker.WARMUP))
        assert slow.packets[2:] == [device.create_msg(Santoker.WARMUP, 0)] * 2
    finally:
        slow.seconds = 0
        device.stop()


def test_an_old_zero_cannot_confirm_heat_off_after_a_power_order(link: Link) -> None:
    slow = SlowBLE(0)
    device = connected(slow)
    device.sendInBackground()
    link.free.clear()
    with patch.object(slow, 'send', side_effect=link.send):
        device.send_msg(Santoker.CHARGE, 1)
        assert until(lambda: len(link.tried) == 1)
        device.send_msg(POWER, 55)
        device.register_reading(POWER, bytes([0]))
        device.register_reading(AIR, bytes([30]))
        link.free.set()
        assert until(lambda: not device.isUnsent(POWER))
        assert device.getControlAge(POWER) is None
        assert device.getControlAge(AIR) is not None
        device.stop()


def test_releasing_the_plan_cancels_queued_recovery_but_keeps_manual_commands(link: Link) -> None:
    slow = SlowBLE(0)
    device = connected(slow)
    link.free.clear()
    with patch.object(slow, 'send', side_effect=link.send):
        device.sendInBackground()
        device.send_msg(Santoker.CHARGE, 1)
        assert until(lambda: len(link.tried) == 1)
        assert device.setMachineOn(1)
        assert device.setHeatingOn(1)
        assert device.setDrum(70)
        assert device.setPower(50)
        device.send_msg(Santoker.HEATING_ON, 0)  # a button, not recovery
        device.dropUnsent(POWER, AIR)
        device.send_msg(AIR, 92)  # the owner takes over
        link.free.set()
        device.stop()
    assert link.sent[1:] == [device.create_msg(Santoker.HEATING_ON, 0), device.create_msg(AIR, 92)]
