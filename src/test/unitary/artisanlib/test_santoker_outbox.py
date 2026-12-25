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
        self.tried.append(packet)
        assert self.free.wait(5)
        if self.error is not None:
            raise self.error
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
    link.error = OSError()
    link.online = False
    outbox.put(POWER, b'50')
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


def test_only_a_setting_is_replaced_by_a_newer_one() -> None:
    slow = SlowBLE(0)
    device = connected(slow)
    device.sendInBackground()
    with patch.object(slow, 'send', side_effect=lambda packet: (time.sleep(.05), slow.packets.append(packet))):
        device.send_msg(Santoker.DRUM, 40)
        for value in (1, 2, 3):  # what an event button of the owner may send
            device.send_msg(Santoker.CHARGE, value)
        for power in (10, 20, 30):
            device.send_msg(POWER, power)
        device.stop()
    assert slow.packets == [device.create_msg(Santoker.DRUM, 40),
                            *(device.create_msg(Santoker.CHARGE, value) for value in (1, 2, 3)),
                            device.create_msg(POWER, 30)]
