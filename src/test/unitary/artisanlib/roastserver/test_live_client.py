from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import inspect
import json

from artisanlib.roastserver.live_client import (
    ConnectionEnded,
    ConnectRefused,
    LinkStatus,
    LiveClient,
)
from artisanlib.roastserver.live_protocol import Command, result_frame, steady_ms

ORIGIN = 'https://roast.example'
URL = 'wss://roast.example/api/v1/live/station'
HELLO = '{"type":"hello","protocol":1}'
COMMAND_ID = '0b6f1c1e-6a3c-4d0e-9a53-0d2f3a8f6b11'


class FakeConnection:
    """One connection as the hub's side sees it; no sockets."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.incoming: asyncio.Queue[str | BaseException] = asyncio.Queue()
        self.closed = False

    async def send(self, text: str) -> None:
        if self.closed:
            raise ConnectionEnded(None)
        self.sent.append(text)

    async def recv(self) -> str:
        item = await self.incoming.get()
        if isinstance(item, BaseException):
            raise item
        return item

    async def close(self) -> None:
        self.closed = True

    def hub_sends(self, frame: dict[str, object]) -> None:
        self.incoming.put_nowait(json.dumps(frame))

    def hub_closes(self, code: int | None) -> None:
        self.incoming.put_nowait(ConnectionEnded(code))

    def kinds(self) -> list[str]:
        return [str(json.loads(text)['type']) for text in self.sent]


class FakeHub:
    def __init__(self, outcomes: list[BaseException | None] | None = None) -> None:
        # What successive connection attempts meet: an error, or None for success.
        self.outcomes = list(outcomes or [])
        self.attempts: list[tuple[str, str]] = []
        self.connections: list[FakeConnection] = []

    async def connect(self, url: str, credential: str) -> FakeConnection:
        self.attempts.append((url, credential))
        outcome = self.outcomes.pop(0) if self.outcomes else None
        if outcome is not None:
            raise outcome
        connection = FakeConnection()
        self.connections.append(connection)
        return connection


class Scene:
    """A client with everything around it faked, and what it reported."""

    def __init__(self, hub: FakeHub, credential: Callable[[str], str | None] | None = None) -> None:
        self.hub = hub
        self.now = 0
        self.pauses: list[float] = []
        self.commands: list[tuple[Command, int | None]] = []
        self.statuses: list[LinkStatus] = []
        self.history_requests = 0
        self.client = LiveClient(
            connector=hub.connect,
            read_credential=credential or (lambda _origin: 'secret'),
            on_command=lambda command, age: self.commands.append((command, age)),
            on_status=self.statuses.append,
            want_history=self._want_history,
            clock_ms=lambda: self.now,
            sleep=self._sleep,
        )
        self.task: asyncio.Task[None] | None = None

    def _want_history(self) -> None:
        self.history_requests += 1

    async def _sleep(self, seconds: float) -> None:
        self.pauses.append(seconds)
        await asyncio.sleep(0)

    def start(self) -> None:
        self.task = asyncio.get_running_loop().create_task(self.client.run())

    async def finish(self) -> None:
        self.client.stop()
        assert self.task is not None
        await asyncio.wait_for(self.task, 2)


async def until(condition: Callable[[], bool]) -> None:
    for _ in range(4000):
        if condition():
            return
        await asyncio.sleep(0.0005)
    raise AssertionError('condition not reached')


def shows(scene: Scene, status: LinkStatus) -> Callable[[], bool]:
    """Whether `status` is the latest the client reported."""

    def latest() -> bool:
        return scene.statuses[-1:] == [status]

    return latest


async def connected(scene: Scene, count: int = 1) -> FakeConnection:
    await until(lambda: len(scene.hub.connections) >= count and 'hello' in scene.hub.connections[count - 1].kinds())
    return scene.hub.connections[count - 1]


def run(scenario: Callable[[], Awaitable[None]]) -> None:
    asyncio.run(asyncio.wait_for(scenario(), 10))


def state(seq: int) -> str:
    return json.dumps({'type': 'state', 'seq': seq})


def command_frame(command_id: str = COMMAND_ID, *, age_ms: int = 120, t: int = 10_050) -> dict[str, object]:
    return {'type': 'command', 'id': command_id, 'action': 'drop', 'value': None, 'by': 'Maris', 'age_ms': age_ms, 't': t}


def test_hello_then_history_then_state() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.client.offer_state(state(1))
        scene.start()
        connection = await connected(scene)
        assert scene.hub.attempts == [(URL, 'secret')]
        await until(lambda: scene.history_requests == 1)
        # The state waits until the station has said whether there is a curve to resend.
        await asyncio.sleep(0.01)
        assert connection.kinds() == ['hello']
        scene.client.offer_history('{"type":"history","roast_id":"r","samples":[]}')
        await until(lambda: len(connection.sent) == 3)
        assert connection.kinds() == ['hello', 'history', 'state']
        scene.client.offer_state(state(2))
        await until(lambda: len(connection.sent) == 4)
        assert json.loads(connection.sent[3])['seq'] == 2
        assert scene.statuses[-1] is LinkStatus.CONNECTED
        await scene.finish()

    run(scenario)


def test_no_curve_to_resend_lets_the_state_through() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        connection = await connected(scene)
        scene.client.offer_history(None)
        scene.client.offer_state(state(1))
        await until(lambda: len(connection.sent) == 2)
        assert connection.kinds() == ['hello', 'state']
        await scene.finish()

    run(scenario)


def test_state_is_not_held_for_ever_when_no_history_answer_comes() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        connection = await connected(scene)
        scene.client.offer_state(state(1))
        await asyncio.sleep(0.01)
        assert connection.kinds() == ['hello']
        scene.now = 2001
        scene.client.offer_state(state(2))
        await until(lambda: len(connection.sent) == 2)
        assert json.loads(connection.sent[1])['seq'] == 2
        await scene.finish()

    run(scenario)


def test_only_the_newest_state_is_sent_after_a_gap() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        for seq in (1, 2, 3):
            scene.client.offer_state(state(seq))
        scene.start()
        connection = await connected(scene)
        scene.client.offer_history(None)
        await until(lambda: len(connection.sent) == 2)
        await asyncio.sleep(0.01)
        assert [json.loads(text).get('seq') for text in connection.sent] == [None, 3]
        await scene.finish()

    run(scenario)


def test_ping_is_answered_and_feeds_the_clock() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        connection = await connected(scene)
        scene.now = 500
        connection.hub_sends({'type': 'ping', 't': 10_000, 'rtt_ms': None})
        await until(lambda: 'pong' in connection.kinds())
        assert json.loads(connection.sent[-1]) == {'type': 'pong', 't': 10_000}
        await scene.finish()

    run(scenario)


def test_command_age_includes_the_time_on_the_way() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        connection = await connected(scene)
        scene.now = 500
        connection.hub_sends({'type': 'ping', 't': 10_000, 'rtt_ms': None})
        await until(lambda: 'pong' in connection.kinds())
        # The hub wrote the command at its 10 050; here its clock is at least 10 200.
        scene.now = 700
        connection.hub_sends(command_frame(age_ms=120, t=10_050))
        await until(lambda: len(scene.commands) == 1)
        command, age = scene.commands[0]
        assert (command.id, command.action, command.by) == (COMMAND_ID, 'drop', 'Maris')
        assert age == 270
        # A command stamped later than our estimate of the hub's clock adds nothing.
        connection.hub_sends(command_frame('1b6f1c1e-6a3c-4d0e-9a53-0d2f3a8f6b11', age_ms=5, t=10_900))
        await until(lambda: len(scene.commands) == 2)
        assert scene.commands[1][1] == 5
        await scene.finish()

    run(scenario)


def test_command_before_any_ping_has_no_age() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        connection = await connected(scene)
        connection.hub_sends(command_frame())
        await until(lambda: len(scene.commands) == 1)
        assert scene.commands[0][1] is None
        await scene.finish()

    run(scenario)


def test_repeated_command_id_is_answered_once_more_not_passed_on() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        connection = await connected(scene)
        connection.hub_sends(command_frame())
        await until(lambda: len(scene.commands) == 1)
        # A repeat while the first is still being carried out: not passed on, no answer yet.
        connection.hub_sends(command_frame())
        await asyncio.sleep(0.01)
        assert len(scene.commands) == 1
        assert 'result' not in connection.kinds()

        first = result_frame(COMMAND_ID, True)
        scene.client.send_result(COMMAND_ID, first)
        await until(lambda: connection.kinds().count('result') == 1)
        connection.hub_sends(command_frame())
        await until(lambda: connection.kinds().count('result') == 2)
        assert len(scene.commands) == 1
        assert connection.sent[-1] == first
        await scene.finish()

    run(scenario)


def test_reconnects_with_growing_pauses_and_resets_after_success() -> None:
    async def scenario() -> None:
        failures: list[BaseException | None] = [OSError('down'), OSError('down'), OSError('down'), None, OSError('down'), None]
        scene = Scene(FakeHub(failures))
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        first = await connected(scene)
        assert scene.pauses == [1, 2, 4]
        # The connection held for half a minute: it worked.
        scene.now = 30_001
        first.hub_closes(1001)
        await connected(scene, 2)
        # After a connection that worked, the pauses start small again.
        assert scene.pauses == [1, 2, 4, 1, 2]
        assert LinkStatus.CONNECTING in scene.statuses
        await scene.finish()

    run(scenario)


def test_pauses_stop_growing_at_thirty_seconds() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub([OSError('down')] * 7 + [None]))
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        await connected(scene)
        assert scene.pauses == [1, 2, 4, 8, 16, 30, 30]
        await scene.finish()

    run(scenario)


def test_refused_sign_in_stops_until_configured_again() -> None:
    async def scenario() -> None:
        for status in (401, 403):
            scene = Scene(FakeHub([ConnectRefused(status)]))
            scene.client.configure(ORIGIN, HELLO)
            scene.start()
            await until(shows(scene, LinkStatus.REFUSED))
            await asyncio.sleep(0.01)
            assert len(scene.hub.attempts) == 1
            assert scene.pauses == []
            # New settings or a new sign-in: try again.
            scene.client.configure(ORIGIN, HELLO)
            await connected(scene)
            assert scene.statuses[-1] is LinkStatus.CONNECTED
            await scene.finish()

    run(scenario)


def test_ended_sign_in_and_duplicate_station_stop() -> None:
    async def scenario() -> None:
        for code, status in ((4401, LinkStatus.REFUSED), (4410, LinkStatus.DUPLICATE)):
            scene = Scene(FakeHub())
            scene.client.configure(ORIGIN, HELLO)
            scene.start()
            connection = await connected(scene)
            connection.hub_closes(code)
            await until(shows(scene, status))
            await asyncio.sleep(0.01)
            assert len(scene.hub.attempts) == 1
            await scene.finish()

    run(scenario)


def test_another_station_retries_slowly_and_role_change_at_once() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        first = await connected(scene)
        first.hub_closes(4409)
        second = await connected(scene, 2)
        assert scene.pauses == [30]
        second.hub_closes(4403)
        await connected(scene, 3)
        assert scene.pauses == [30]
        await scene.finish()

    run(scenario)


def test_missing_credential_stops_without_connecting() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub(), credential=lambda _origin: None)
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        await until(shows(scene, LinkStatus.NO_CREDENTIAL))
        await asyncio.sleep(0.01)
        assert scene.hub.attempts == []
        assert scene.pauses == []
        await scene.finish()

    run(scenario)


def test_keyring_trouble_is_tried_again_not_taken_as_a_refusal() -> None:
    calls = 0

    def flaky(_origin: str) -> str | None:
        nonlocal calls
        calls += 1
        if calls <= 3:
            raise RuntimeError('keyring is locked')
        return 'secret'

    async def scenario() -> None:
        scene = Scene(FakeHub(), credential=flaky)
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        await connected(scene)
        # Three failed reads, each followed by a growing pause; the server was never told "refused".
        assert scene.pauses == [1, 2, 4]
        assert LinkStatus.REFUSED not in scene.statuses
        assert LinkStatus.NO_CREDENTIAL not in scene.statuses
        assert scene.hub.attempts == [(URL, 'secret')]
        await scene.finish()

    run(scenario)


def test_bad_frame_from_the_hub_reconnects_and_unknown_type_is_ignored() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        first = await connected(scene)
        first.hub_sends({'type': 'something_new', 'x': 1})
        first.hub_sends({'type': 'ping', 't': 1, 'rtt_ms': None})
        await until(lambda: 'pong' in first.kinds())
        first.incoming.put_nowait('not json')
        await connected(scene, 2)
        assert first.closed
        assert scene.commands == []
        await scene.finish()

    run(scenario)


def test_changed_hello_is_sent_again_without_reconnecting() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        connection = await connected(scene)
        other = '{"type":"hello","protocol":1,"remote_control":true}'
        scene.client.configure(ORIGIN, other)
        await until(lambda: connection.kinds().count('hello') == 2)
        assert connection.sent[-1] == other
        assert len(scene.hub.attempts) == 1
        # The same hello again changes nothing.
        scene.client.configure(ORIGIN, other)
        await asyncio.sleep(0.01)
        assert connection.kinds().count('hello') == 2
        await scene.finish()

    run(scenario)


def test_turning_the_link_off_closes_the_connection() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        connection = await connected(scene)
        scene.client.configure(None, None)
        await until(lambda: connection.closed)
        await until(lambda: scene.statuses[-1:] == [LinkStatus.OFF])
        # Another server: a new connection there.
        scene.client.configure('http://127.0.0.1:8000', HELLO)
        await connected(scene, 2)
        assert scene.hub.attempts[-1] == ('ws://127.0.0.1:8000/api/v1/live/station', 'secret')
        await scene.finish()

    run(scenario)


def test_stop_ends_run_and_closes() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        connection = await connected(scene)
        await scene.finish()
        assert connection.closed
        # Stopping while waiting to reconnect, and before ever starting, works too.
        waiting = Scene(FakeHub([ConnectRefused(401)]))
        waiting.client.configure(ORIGIN, HELLO)
        waiting.start()
        await until(lambda: waiting.statuses[-1:] == [LinkStatus.REFUSED])
        await waiting.finish()

    run(scenario)


def test_results_and_states_offered_while_down_do_not_pile_up() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub([OSError('down')]))
        scene.client.configure(ORIGIN, HELLO)
        # A result for a command of a connection that is gone has nobody to go to.
        scene.client.send_result(COMMAND_ID, result_frame(COMMAND_ID, True))
        scene.start()
        connection = await connected(scene)
        scene.client.offer_history(None)
        scene.client.offer_state(state(9))
        await until(lambda: 'state' in connection.kinds())
        assert 'result' not in connection.kinds()
        await scene.finish()

    run(scenario)


def test_default_clock_counts_through_sleep() -> None:
    assert inspect.signature(LiveClient.__init__).parameters['clock_ms'].default is steady_ms


def test_command_that_waited_out_a_sleep_is_seen_as_old() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        connection = await connected(scene)
        scene.now = 500
        connection.hub_sends({'type': 'ping', 't': 10_000, 'rtt_ms': None})
        await until(lambda: connection.kinds().count('pong') == 1)
        # The computer sleeps for ten minutes. A ping and a command sent at the
        # start of the sleep are delivered together when it wakes.
        scene.now = 600_500
        connection.hub_sends({'type': 'ping', 't': 15_000, 'rtt_ms': None})
        connection.hub_sends(command_frame(age_ms=100, t=15_050))
        await until(lambda: len(scene.commands) == 1)
        age = scene.commands[0][1]
        assert age is not None
        assert age > 590_000
        await scene.finish()

    run(scenario)


def test_silent_connection_is_given_up() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        first = await connected(scene)
        scene.client.offer_history(None)
        scene.now = 10_000
        first.hub_sends({'type': 'ping', 't': 1, 'rtt_ms': None})
        await until(lambda: 'pong' in first.kinds())
        # The hub pings every 5 s. Fifteen seconds without one: the line is dead,
        # whatever TCP still believes.
        scene.now = 25_000
        scene.client.offer_state(state(1))
        await asyncio.sleep(0.01)
        assert not first.closed
        scene.now = 25_001
        scene.client.offer_state(state(2))
        await connected(scene, 2)
        assert scene.hub.connections[0].closed
        await scene.finish()

    run(scenario)


def test_quick_closes_do_not_reset_the_pause() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        for count in (1, 2, 3, 4):
            connection = await connected(scene, count)
            connection.hub_closes(1001)
        await connected(scene, 5)
        # A hub that takes the connection and drops it at once is not "working".
        assert scene.pauses == [1, 2, 4, 8]
        await scene.finish()

    run(scenario)


def test_frames_the_hub_refuses_are_not_repeated_every_second() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        first = await connected(scene)
        first.hub_closes(1008)
        second = await connected(scene, 2)
        second.hub_closes(1009)
        third = await connected(scene, 3)
        third.hub_closes(4429)
        await connected(scene, 4)
        assert scene.pauses == [30, 30, 30]
        await scene.finish()

    run(scenario)


def test_history_is_asked_again_and_goes_first_after_a_reconnect() -> None:
    async def scenario() -> None:
        scene = Scene(FakeHub())
        scene.client.configure(ORIGIN, HELLO)
        scene.start()
        first = await connected(scene)
        scene.client.offer_history(None)
        scene.client.offer_state(state(1))
        await until(lambda: 'state' in first.kinds())
        assert scene.history_requests == 1

        scene.now = 40_000
        first.hub_closes(1001)
        second = await connected(scene, 2)
        await until(lambda: scene.history_requests == 2)
        # The roast went on meanwhile: the state waits for the curve.
        scene.client.offer_state(state(7))
        await asyncio.sleep(0.01)
        assert second.kinds() == ['hello']
        scene.client.offer_history('{"type":"history","roast_id":"r","samples":[[0,1,2,null]]}')
        await until(lambda: len(second.sent) == 3)
        assert second.kinds() == ['hello', 'history', 'state']
        assert json.loads(second.sent[2])['seq'] == 7
        await scene.finish()

    run(scenario)
