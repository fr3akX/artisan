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
from typing import Final

_log: Final[logging.Logger] = logging.getLogger(__name__)


class Outbox:
    """Sends packets one after the other from a thread of its own.

    One packet waits for each target. A newer one takes the place of one that was not
    sent yet. A packet that failed is tried again after the others, as long as the link
    is up, unless a newer one waits or it was dropped.
    """

    def __init__(self, send: Callable[[bytes], None], online: Callable[[], bool], *, retry_s: float = 0.5) -> None:
        self._send = send
        self._online = online
        self._retry_s = retry_s
        self._waiting: OrderedDict[bytes, bytes] = OrderedDict()
        self._sending: bytes | None = None
        self._recalled = False  # the packet on its way must not be tried again
        self._closed = False
        self._changed = Condition()
        Thread(target=self._run, name='SantokerOutbox', daemon=True).start()

    def put(self, target: bytes, packet: bytes) -> None:
        with self._changed:
            if not self._closed:
                self._waiting[target] = packet
                self._changed.notify_all()

    def unsent(self, target: bytes) -> bool:
        with self._changed:
            return target in self._waiting or self._sending == target

    def drop(self, targets: Collection[bytes] | None = None) -> None:
        """Forget what waits for these targets, or for all."""
        with self._changed:
            for target in list(self._waiting):
                if targets is None or target in targets:
                    del self._waiting[target]
            if targets is None or self._sending in targets:
                self._recalled = True
            self._changed.notify_all()

    def close(self, wait_s: float) -> None:
        """Send what waits, but do not wait for it longer than this."""
        with self._changed:
            self._changed.wait_for(lambda: not self._waiting and self._sending is None, wait_s)
            self._closed = True
            self._waiting.clear()
            self._changed.notify_all()

    def _still_wanted(self, target: bytes) -> bool:
        return not self._recalled and not self._closed and target not in self._waiting and self._online()

    def _run(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._closed or bool(self._waiting))
                if self._closed:
                    return
                target, packet = self._waiting.popitem(last=False)
                self._sending = target
                self._recalled = False
            failed = False
            try:
                self._send(packet)
            except Exception as e:  # pylint: disable=broad-except
                _log.warning('Not sent to the roaster: %s', type(e).__name__)
                failed = True
            with self._changed:
                self._sending = None
                again = failed and self._still_wanted(target)
                if again:
                    self._waiting[target] = packet
                self._changed.notify_all()
                if again:
                    # anything new, or the end, cuts this short
                    self._changed.wait(self._retry_s)
