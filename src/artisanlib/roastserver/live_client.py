#
# ABOUT
# Artisan Roast Server live link socket client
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

"""The station's socket to the Roast Server's live link.

`LiveClient.run` lives on an asyncio loop of its own thread. Everything the
rest of Artisan calls (`configure`, `offer_state`, `offer_history`,
`send_result`, `stop`) returns at once and may be called from any thread: the
link never makes the window wait. A lost connection is retried with growing
pauses and changes nothing at the roaster.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from contextlib import suppress
from enum import Enum
import logging
import ssl
import threading
import time
from typing import TYPE_CHECKING, Final, Protocol

from artisanlib import __version__
from artisanlib.roastserver.live_protocol import (
    Command,
    HubClock,
    Ping,
    ProtocolError,
    live_url,
    parse_hub_frame,
    pong_frame,
)

if TYPE_CHECKING:
    from websockets.asyncio.client import ClientConnection

_log: Final[logging.Logger] = logging.getLogger(__name__)

_FIRST_PAUSE_S: Final = 1.0
_LONGEST_PAUSE_S: Final = 30.0
# Another Artisan holds the link; ask again now and then.
_ANOTHER_STATION_PAUSE_S: Final = 30.0
# How long a state waits for the answer whether there is a curve to resend.
_HISTORY_PATIENCE_MS: Final = 2000
_REMEMBERED_COMMANDS: Final = 64
_MAX_FRAME_BYTES: Final = 64 * 1024

_CLOSE_SIGNED_OUT: Final = 4401
_CLOSE_ROLE_CHANGED: Final = 4403
_CLOSE_ANOTHER_STATION: Final = 4409
_CLOSE_REPLACED: Final = 4410


class Connection(Protocol):
    async def send(self, text: str) -> None: ...

    async def recv(self) -> str: ...

    async def close(self) -> None: ...


class ConnectRefused(Exception):
    """The server answered the connection request with an HTTP error."""

    def __init__(self, status: int) -> None:
        super().__init__(f'connection refused with status {status}')
        self.status: Final = status


class ConnectionEnded(Exception):
    """The connection closed; `code` is the close code if one arrived."""

    def __init__(self, code: int | None) -> None:
        super().__init__(f'connection ended with code {code}')
        self.code: Final = code


Connector = Callable[[str, str], Awaitable[Connection]]


class LinkStatus(Enum):
    OFF = 'off'
    CONNECTING = 'connecting'
    CONNECTED = 'connected'
    # The sign-in was not accepted; nothing is tried until it changes.
    REFUSED = 'refused'
    # The same Artisan is connected from somewhere else.
    DUPLICATE = 'duplicate'


class _Outcome(Enum):
    # The settings changed or the client is stopping.
    RECONSIDER = 1
    # Could not connect.
    FAILED = 2
    # A connection that worked has ended.
    ENDED = 3
    RETRY_NOW = 4
    ANOTHER_STATION = 5
    REFUSED = 6
    DUPLICATE = 7


class _SocketConnection:
    """A `websockets` connection as the client's `Connection`."""

    def __init__(self, socket: ClientConnection) -> None:
        self._socket = socket

    async def send(self, text: str) -> None:
        from websockets.exceptions import ConnectionClosed  # pylint: disable=import-outside-toplevel

        try:
            await self._socket.send(text)
        except ConnectionClosed as closed:
            raise ConnectionEnded(closed.rcvd.code if closed.rcvd is not None else None) from closed

    async def recv(self) -> str:
        from websockets.exceptions import ConnectionClosed  # pylint: disable=import-outside-toplevel

        try:
            message = await self._socket.recv()
        except ConnectionClosed as closed:
            raise ConnectionEnded(closed.rcvd.code if closed.rcvd is not None else None) from closed
        if not isinstance(message, str):
            raise ProtocolError('binary frame')
        return message

    async def close(self) -> None:
        await self._socket.close()


async def websockets_connector(url: str, credential: str) -> Connection:
    """Open the station socket with the `websockets` library.

    Like the connector's HTTP client it trusts certifi's certificates and
    ignores system proxies. The hub pings on its own, so the library's
    keepalive and compression are off; small frames go out at once (asyncio
    sets TCP_NODELAY on its transports).
    """
    import certifi  # pylint: disable=import-outside-toplevel
    from websockets.asyncio.client import connect  # pylint: disable=import-outside-toplevel
    from websockets.exceptions import InvalidStatus  # pylint: disable=import-outside-toplevel

    context = ssl.create_default_context(cafile=certifi.where()) if url.startswith('wss://') else None
    try:
        socket = await connect(
            url,
            additional_headers={'Authorization': f'Bearer {credential}'},
            user_agent_header=f'Artisan/{__version__}',
            proxy=None,
            ssl=context,
            compression=None,
            ping_interval=None,
            max_size=_MAX_FRAME_BYTES,
            open_timeout=10,
            close_timeout=2,
        )
    except InvalidStatus as refused:
        raise ConnectRefused(refused.response.status_code) from None
    return _SocketConnection(socket)


def _steady_ms() -> int:
    return time.monotonic_ns() // 1_000_000


class LiveClient:
    def __init__(
        self,
        *,
        connector: Connector,
        read_credential: Callable[[str], str | None],
        on_command: Callable[[Command, int | None], None],
        on_status: Callable[[LinkStatus], None],
        want_history: Callable[[], None],
        clock_ms: Callable[[], int] = _steady_ms,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """`read_credential` may block (it asks the keyring) and runs on a
        worker thread. `on_command`, `on_status` and `want_history` are called
        on the client's own thread and must return at once. `on_command` gets
        the command and its age with the way here counted, or None while the
        hub's clock is not known."""
        self._connector = connector
        self._read_credential = read_credential
        self._on_command = on_command
        self._on_status = on_status
        self._want_history = want_history
        self._clock_ms = clock_ms
        self._sleep = sleep
        self._lock = threading.Lock()
        # Shared with the callers' threads, under the lock.
        self._origin: str | None = None
        self._hello: str | None = None
        self._configured = 0
        self._state: str | None = None
        self._history_answered = False
        self._history: str | None = None
        self._results: list[tuple[str, str]] = []
        self._stopped = False
        # The loop's own.
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._control: asyncio.Event | None = None
        self._status: LinkStatus | None = None
        self._clock = HubClock()
        self._seen: OrderedDict[str, str | None] = OrderedDict()

    # -- called from any thread ------------------------------------------

    def configure(self, origin: str | None, hello: str | None) -> None:
        """Where to connect and what to say first; None turns the link off.
        Calling it again makes a link that had given up try once more."""
        with self._lock:
            self._origin = origin
            self._hello = hello
            self._configured += 1
        self._poke(control=True)

    def offer_state(self, text: str) -> None:
        """The newest state. Only the newest is kept until it can be sent."""
        with self._lock:
            self._state = text
        self._poke()

    def offer_history(self, text: str | None) -> None:
        """The answer to `want_history`: the curve so far, or None."""
        with self._lock:
            self._history_answered = True
            self._history = text
        self._poke()

    def send_result(self, command_id: str, text: str) -> None:
        with self._lock:
            self._results.append((command_id, text))
        self._poke()

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
        self._poke(control=True)

    def _poke(self, control: bool = False) -> None:
        loop, wake, changed = self._loop, self._wake, self._control
        if loop is None or wake is None or changed is None:
            return
        with suppress(RuntimeError):  # the loop has closed
            if control:
                loop.call_soon_threadsafe(changed.set)
            loop.call_soon_threadsafe(wake.set)

    # -- on the client's own loop ----------------------------------------

    def _set_status(self, status: LinkStatus) -> None:
        if status is not self._status:
            self._status = status
            self._on_status(status)

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        control = self._control = asyncio.Event()
        pause = _FIRST_PAUSE_S
        gave_up_at: int | None = None
        while True:
            control.clear()
            with self._lock:
                stopped, origin, hello, configured = self._stopped, self._origin, self._hello, self._configured
            if stopped:
                break
            if origin is None or hello is None:
                self._set_status(LinkStatus.OFF)
                await control.wait()
                continue
            if gave_up_at == configured:
                await control.wait()
                continue
            gave_up_at = None
            self._set_status(LinkStatus.CONNECTING)
            outcome = await self._attempt(origin)
            if outcome is _Outcome.REFUSED:
                self._set_status(LinkStatus.REFUSED)
                gave_up_at = configured
            elif outcome is _Outcome.DUPLICATE:
                self._set_status(LinkStatus.DUPLICATE)
                gave_up_at = configured
            elif outcome is _Outcome.ANOTHER_STATION:
                self._set_status(LinkStatus.CONNECTING)
                pause = _FIRST_PAUSE_S
                await self._pause(_ANOTHER_STATION_PAUSE_S)
            elif outcome is _Outcome.RETRY_NOW:
                pause = _FIRST_PAUSE_S
            elif outcome in {_Outcome.FAILED, _Outcome.ENDED}:
                self._set_status(LinkStatus.CONNECTING)
                if outcome is _Outcome.ENDED:
                    pause = _FIRST_PAUSE_S
                await self._pause(pause)
                pause = min(pause * 2, _LONGEST_PAUSE_S)
        self._set_status(LinkStatus.OFF)

    async def _pause(self, seconds: float) -> None:
        """Wait before the next attempt, unless the settings change first."""
        control = self._control
        assert control is not None
        waiting = asyncio.ensure_future(self._sleep(seconds))
        changed = asyncio.ensure_future(control.wait())
        try:
            await asyncio.wait({waiting, changed}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (waiting, changed):
                if not task.done():
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task

    async def _attempt(self, origin: str) -> _Outcome:
        loop = asyncio.get_running_loop()
        try:
            credential = await loop.run_in_executor(None, self._read_credential, origin)
            url = live_url(origin)
        except Exception:  # pylint: disable=broad-except
            # The keyring is a boundary that fails in its own ways; the secret is never logged.
            _log.warning('live link: the credential could not be read')
            return _Outcome.REFUSED
        if not credential:
            return _Outcome.REFUSED
        try:
            connection = await self._connector(url, credential)
        except ConnectRefused as refused:
            if refused.status in {401, 403}:
                return _Outcome.REFUSED
            return _Outcome.FAILED
        except Exception:  # pylint: disable=broad-except
            return _Outcome.FAILED
        self._set_status(LinkStatus.CONNECTED)
        try:
            return await self._serve(connection, origin)
        except ConnectionEnded as ended:
            return self._ended(ended.code)
        except Exception:  # pylint: disable=broad-except
            return _Outcome.ENDED
        finally:
            with suppress(Exception):
                await connection.close()

    @staticmethod
    def _ended(code: int | None) -> _Outcome:
        if code == _CLOSE_SIGNED_OUT:
            return _Outcome.REFUSED
        if code == _CLOSE_REPLACED:
            return _Outcome.DUPLICATE
        if code == _CLOSE_ANOTHER_STATION:
            return _Outcome.ANOTHER_STATION
        if code == _CLOSE_ROLE_CHANGED:
            return _Outcome.RETRY_NOW
        return _Outcome.ENDED

    async def _serve(self, connection: Connection, origin: str) -> _Outcome:
        wake = self._wake
        assert wake is not None
        self._clock = HubClock()
        connected_at = self._clock_ms()
        with self._lock:
            said = self._hello
            # What belonged to an earlier connection has nobody to go to.
            self._history_answered = False
            self._history = None
            self._results.clear()
        if said is None:
            return _Outcome.RECONSIDER
        await connection.send(said)
        self._want_history()
        history_settled = False
        wake.set()
        receiving = asyncio.ensure_future(connection.recv())
        woken = asyncio.ensure_future(wake.wait())
        try:
            while True:
                await asyncio.wait({receiving, woken}, return_when=asyncio.FIRST_COMPLETED)
                if receiving.done():
                    text = receiving.result()
                    receiving = asyncio.ensure_future(connection.recv())
                    await self._handle(connection, parse_hub_frame(text))
                if woken.done():
                    wake.clear()
                    woken = asyncio.ensure_future(wake.wait())
                    with self._lock:
                        if self._stopped or self._origin != origin or self._hello is None:
                            return _Outcome.RECONSIDER
                        hello = self._hello
                        history: str | None = None
                        if not history_settled:
                            if self._history_answered:
                                history_settled = True
                                history, self._history = self._history, None
                            elif self._clock_ms() - connected_at > _HISTORY_PATIENCE_MS:
                                history_settled = True
                        results, self._results = self._results, []
                        state: str | None = None
                        if history_settled:
                            state, self._state = self._state, None
                    if hello != said:
                        said = hello
                        await connection.send(hello)
                    if history is not None:
                        await connection.send(history)
                    for command_id, result in results:
                        self._remember(command_id, result)
                        await connection.send(result)
                    if state is not None:
                        await connection.send(state)
        finally:
            for task in (receiving, woken):
                if not task.done():
                    task.cancel()
                    with suppress(asyncio.CancelledError, ConnectionEnded, ProtocolError):
                        await task
                elif not task.cancelled():
                    # Take a late failure so asyncio does not report it as never retrieved.
                    task.exception()

    def _remember(self, command_id: str, result: str | None) -> None:
        self._seen[command_id] = result
        self._seen.move_to_end(command_id)
        while len(self._seen) > _REMEMBERED_COMMANDS:
            self._seen.popitem(last=False)

    async def _handle(self, connection: Connection, frame: Command | Ping | None) -> None:
        if isinstance(frame, Ping):
            self._clock.on_ping(frame.t, self._clock_ms())
            await connection.send(pong_frame(frame.t))
            return
        if frame is None:
            return
        if frame.id in self._seen:
            # A repeat is never carried out again; it gets the first answer once that exists.
            first = self._seen[frame.id]
            if first is not None:
                await connection.send(first)
            return
        self._remember(frame.id, None)
        hub_now = self._clock.hub_now_at_least(self._clock_ms())
        total_age = None if hub_now is None else frame.age_ms + max(0, hub_now - frame.t)
        try:
            self._on_command(frame, total_age)
        except Exception:  # pylint: disable=broad-except
            _log.exception('live link: handing over a command failed')
