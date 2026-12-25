#
# ABOUT
# Sends to a Santoker roaster from a queue, so that nobody waits for a slow link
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

from collections import OrderedDict
from collections.abc import Callable, Collection
import logging
from threading import Condition, Thread
from typing import Final, NamedTuple

_log: Final[logging.Logger] = logging.getLogger(__name__)


class _Order(NamedTuple):
    key: object
    packet: bytes
    recovery: bool
    after: bytes | None


class Outbox:
    """Sends packets one after the other from a thread of its own.

    One packet waits for each setting. Button presses each have their own place.
    A packet that failed is tried again after the others, as long as the link is
    up, unless a newer setting waits or it was dropped.
    """

    def __init__(self, send: Callable[[bytes], None], online: Callable[[], bool], *, retry_s: float = 0.5) -> None:
        self._send = send
        self._online = online
        self._retry_s = retry_s
        self._waiting: OrderedDict[object, _Order] = OrderedDict()
        self._sending: _Order | None = None
        self._recalled = False  # the packet on its way must not be tried again
        self._closed = False
        self._changed = Condition()
        Thread(target=self._run, name='SantokerOutbox', daemon=True).start()

    def put(self, target: bytes | None, packet: bytes, *, recovery: bool = False, after: bytes | None = None) -> None:
        with self._changed:
            if not self._closed and self._online():
                key = object() if target is None else target
                self._waiting[key] = _Order(key, packet, recovery, after)
                self._changed.notify_all()

    def busy(self) -> bool:
        with self._changed:
            return self._sending is not None or bool(self._waiting)

    def unsent(self, target: bytes) -> bool:
        with self._changed:
            return target in self._waiting or (self._sending is not None and self._sending.key == target)

    def drop(self, targets: Collection[bytes] | None = None, *, with_recovery: bool = False) -> None:
        """Forget what waits for these targets, optionally including all automatic restoration."""
        def forget(order: _Order) -> bool:
            return targets is None or order.key in targets or (with_recovery and order.recovery)

        with self._changed:
            for order in list(self._waiting.values()):
                if forget(order):
                    del self._waiting[order.key]
            if self._sending is not None and forget(self._sending):
                self._recalled = True
            self._changed.notify_all()

    def close(self, wait_s: float) -> None:
        """Send what waits, but do not wait for it longer than this."""
        with self._changed:
            self._changed.wait_for(lambda: not self._waiting and self._sending is None, wait_s)
            self._closed = True
            self._waiting.clear()
            self._changed.notify_all()

    def _still_wanted(self, target: object) -> bool:
        return not self._recalled and not self._closed and target not in self._waiting and self._online()

    def _run(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._closed or bool(self._waiting))
                if self._closed:
                    return
                target, order = self._waiting.popitem(last=False)
                if order.after is not None and order.after in self._waiting:
                    # The target temperature must go through before warm-up ON, even on a retry.
                    self._waiting[target] = order
                    continue
                self._sending = order
                self._recalled = False
            failed = False
            try:
                self._send(order.packet)
            except Exception as e:  # pylint: disable=broad-except
                _log.warning('Not sent to the roaster: %s', type(e).__name__)
                failed = True
            with self._changed:
                self._sending = None
                again = failed and self._still_wanted(target)
                if again:
                    self._waiting[target] = order
                self._changed.notify_all()
                if again:
                    # anything new, or the end, cuts this short
                    self._changed.wait(self._retry_s)
