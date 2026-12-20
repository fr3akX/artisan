from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest

from artisanlib.roastserver.live_protocol import (
    MAX_HISTORY_SAMPLES,
    Command,
    HubClock,
    Ping,
    ProtocolError,
    RoasterView,
    SliderSpec,
    hello_frame,
    history_frame,
    live_url,
    parse_hub_frame,
    pong_frame,
    result_frame,
    state_frame,
    steady_ms,
)

COMMAND_ID = '0b6f1c1e-6a3c-4d0e-9a53-0d2f3a8f6b11'
AIR = SliderSpec(index=0, name='Air', minimum=0, maximum=100, step=1)


def view(**changes: Any) -> RoasterView:
    base = RoasterView(
        monitoring=True,
        recording=True,
        samples=403,
        elapsed_s=402.0,
        events=(31.0, None, None, None, None, None, None, None),
        bt=187.4,
        et=221.0,
        bt_ror=8.2,
        et_ror=None,
        sliders=(AIR,),
        slider_values=((0, 40.0),),
        warmup_available=True,
        warmup_on=False,
        warmup_target_c=200.0,
        roaster_ready=True,
        charged=True,
        unsaved=False,
        dialog_open=False,
        remote_control=True,
        display_unit='C',
    )
    return replace(base, **changes)


def same(left: Any, right: Any) -> bool:
    """JSON equality that takes 40 and 40.0 as the same number."""
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return float(left) == float(right)
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(same(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right, strict=True))
    return bool(left == right)


def test_live_url() -> None:
    assert live_url('https://roast.example') == 'wss://roast.example/api/v1/live/station'
    assert live_url('http://127.0.0.1:8000') == 'ws://127.0.0.1:8000/api/v1/live/station'
    with pytest.raises(ValueError, match='origin'):
        live_url('ftp://roast.example')
    with pytest.raises(ValueError, match='origin'):
        live_url('https://roast.example/path')


def test_cautious_clock_matches_the_server_vectors() -> None:
    clock = HubClock()
    assert clock.hub_now_at_least(600) is None

    clock.on_ping(10_000, 500)
    assert clock.hub_now_at_least(500) == 10_000
    assert clock.hub_now_at_least(600) == 10_100
    # A ping that was stuck for 8 s must not pull the clock back.
    clock.on_ping(15_000, 13_500)
    assert clock.hub_now_at_least(13_500) == 22_987
    # A prompt one moves it forward again.
    clock.on_ping(30_000, 20_400)
    assert clock.hub_now_at_least(20_400) == 30_000

    drifting = HubClock()
    drifting.on_ping(9_500, 0)
    drifting.on_ping(609_000, 600_000)
    assert drifting.hub_now_at_least(600_000) == 609_000

    restarted = HubClock()
    restarted.on_ping(100, 50_000)
    assert restarted.hub_now_at_least(50_250) == 350
    assert restarted.hub_now_at_least(49_000) == 0


def test_parses_command_and_ping() -> None:
    command = parse_hub_frame(
        json.dumps(
            {
                'type': 'command',
                'id': COMMAND_ID,
                'action': 'slider',
                'value': {'index': 0, 'value': 45},
                'by': 'Maris',
                'age_ms': 120,
                't': 12300,
            }
        )
    )
    assert command == Command(
        id=COMMAND_ID,
        action='slider',
        slider_index=0,
        slider_value=45.0,
        target_c=None,
        by='Maris',
        age_ms=120,
        t=12300,
    )
    target = parse_hub_frame(
        json.dumps(
            {
                'type': 'command',
                'id': COMMAND_ID.upper(),
                'action': 'warmup_target',
                'value': {'target_c': 205.5},
                'by': 'Ma\x07ris\n' + 'x' * 60,
                'age_ms': 0,
                't': 5,
                'later_addition': True,
            }
        )
    )
    assert isinstance(target, Command)
    assert target.id == COMMAND_ID
    assert target.target_c == 205.5
    assert target.slider_index is None
    assert target.by == 'Maris' + 'x' * 35
    plain = parse_hub_frame(
        json.dumps({'type': 'command', 'id': COMMAND_ID, 'action': 'drop', 'value': None, 'by': 'M', 'age_ms': 1, 't': 2})
    )
    assert isinstance(plain, Command)
    assert (plain.action, plain.slider_index, plain.slider_value, plain.target_c) == ('drop', None, None, None)
    # An action this Artisan does not know still parses; the rules answer it.
    unknown = parse_hub_frame(
        json.dumps({'type': 'command', 'id': COMMAND_ID, 'action': 'fly', 'value': None, 'by': 'M', 'age_ms': 1, 't': 2})
    )
    assert isinstance(unknown, Command)
    assert unknown.action == 'fly'

    assert parse_hub_frame('{"type":"ping","t":12345,"rtt_ms":38}') == Ping(t=12345, rtt_ms=38)
    assert parse_hub_frame('{"type":"ping","t":0,"rtt_ms":null}') == Ping(t=0, rtt_ms=None)


def test_unknown_type_is_skipped_and_bad_frames_raise() -> None:
    assert parse_hub_frame('{"type":"future","anything":1}') is None
    bad = [
        'nope',
        '[]',
        '{"no_type":1}',
        '{"type":"command","action":"drop","by":"M","age_ms":1,"t":2}',
        '{"type":"command","id":"not-a-uuid","action":"drop","by":"M","age_ms":1,"t":2}',
        '{"type":"command","id":"' + COMMAND_ID + '","action":"drop","by":"M","age_ms":-1,"t":2}',
        '{"type":"command","id":"' + COMMAND_ID + '","action":"drop","by":"M","age_ms":1}',
        '{"type":"command","id":"' + COMMAND_ID + '","action":"slider","value":{"index":"a","value":1},"by":"M","age_ms":1,"t":2}',
        '{"type":"ping","t":"soon"}',
        '{"type":"ping","t":true}',
    ]
    for text in bad:
        with pytest.raises(ProtocolError):
            parse_hub_frame(text)


def test_frames_match_the_contract() -> None:
    hello = json.loads(
        hello_frame(
            artisan_version='4.1.0',
            instance='3f0c2a52-9d0b-4a51-8d4e-7b8f5a1f2c33',
            display_unit='C',
            remote_control=True,
            sliders=(AIR,),
            warmup_available=True,
        )
    )
    assert same(
        hello,
        {
            'type': 'hello',
            'protocol': 1,
            'artisan_version': '4.1.0',
            'instance': '3f0c2a52-9d0b-4a51-8d4e-7b8f5a1f2c33',
            'display_unit': 'C',
            'remote_control': True,
            'sliders': [{'index': 0, 'name': 'Air', 'min': 0, 'max': 100, 'step': 1}],
            'warmup': {'available': True, 'min_c': 100, 'max_c': 300},
        },
    )

    state_text = state_frame(42, view(), 'roast-1')
    state = json.loads(state_text)
    assert same(
        state,
        {
            'type': 'state',
            'seq': 42,
            'monitoring': True,
            'recording': True,
            'remote_control': True,
            'roast': {
                'id': 'roast-1',
                'elapsed_s': 402.0,
                'events': {
                    'charge': 31.0,
                    'dry_end': None,
                    'fc_start': None,
                    'fc_end': None,
                    'sc_start': None,
                    'sc_end': None,
                    'drop': None,
                    'cool_end': None,
                },
            },
            'readings': {'bt': 187.4, 'et': 221.0, 'bt_ror': 8.2, 'et_ror': None},
            'sliders': [{'index': 0, 'value': 40}],
            'warmup': {'on': False, 'target_c': 200.0, 'can_change': False},
            'attention': None,
        },
    )
    assert '"seq": 42' in state_text or '"seq":42' in state_text

    idle = json.loads(
        state_frame(
            7,
            view(recording=False, elapsed_s=None, events=(None,) * 8, charged=False, warmup_on=None, unsaved=True),
            None,
        )
    )
    assert idle['roast'] == {'id': None, 'elapsed_s': None, 'events': dict.fromkeys(
        ('charge', 'dry_end', 'fc_start', 'fc_end', 'sc_start', 'sc_end', 'drop', 'cool_end')
    )}
    assert idle['warmup'] == {'on': None, 'target_c': 200.0, 'can_change': True}
    assert idle['attention'] == 'The last roast is not saved.'

    assert same(
        json.loads(history_frame('roast-1', [(0.0, 24.1, 25.0, None), (1.0, 24.2, 25.1, 0.0)])),
        {'type': 'history', 'roast_id': 'roast-1', 'samples': [[0.0, 24.1, 25.0, None], [1.0, 24.2, 25.1, 0.0]]},
    )
    assert json.loads(result_frame(COMMAND_ID, False, 'not_possible_now', 'DROP needs a running roast.')) == {
        'type': 'result',
        'id': COMMAND_ID,
        'ok': False,
        'code': 'not_possible_now',
        'message': 'DROP needs a running roast.',
    }
    assert json.loads(result_frame(COMMAND_ID, True)) == {
        'type': 'result',
        'id': COMMAND_ID,
        'ok': True,
        'code': None,
        'message': None,
    }
    assert pong_frame(12345) in ('{"type": "pong", "t": 12345}', '{"type":"pong","t":12345}')


def test_state_keeps_numbers_inside_the_wire_limits() -> None:
    # Not-a-number and values the hub would refuse become "unknown" instead of closing the link.
    wild = json.loads(
        state_frame(
            1,
            view(bt=float('nan'), et=float('inf'), bt_ror=5000.0, et_ror=-5000.0, warmup_target_c=float('nan')),
            'roast-1',
        )
    )
    assert wild['readings'] == {'bt': None, 'et': None, 'bt_ror': None, 'et_ror': None}
    assert wild['warmup']['target_c'] is None
    long_text = json.loads(state_frame(1, view(dialog_open=True), 'r' * 100))
    assert len(long_text['roast']['id']) == 64
    assert long_text['attention'] == 'A window is waiting for an answer on the computer.'


def test_history_is_thinned_to_the_limit() -> None:
    samples = [(float(second), 100.0, 150.0, None) for second in range(25_000)]
    frame = json.loads(history_frame('roast-1', samples))
    times = [sample[0] for sample in frame['samples']]
    assert len(times) <= MAX_HISTORY_SAMPLES
    assert len(times) > MAX_HISTORY_SAMPLES // 2
    assert times[0] == 0.0
    assert times[-1] == 24_999.0
    assert times == sorted(times)
    short = json.loads(history_frame('roast-1', samples[:5]))
    assert len(short['samples']) == 5


def test_sender_name_is_plain_text() -> None:
    # Artisan shows the name in its message line and log, which render markup.
    command = parse_hub_frame(
        json.dumps({'type': 'command', 'id': COMMAND_ID, 'action': 'drop', 'value': None, 'by': '<b>Ma&ris</b>', 'age_ms': 1, 't': 2})
    )
    assert isinstance(command, Command)
    assert command.by == 'bMaris/b'


def test_steady_clock_counts_while_the_computer_sleeps() -> None:
    import sys
    import time

    first = steady_ms()
    second = steady_ms()
    assert 0 <= second - first < 1000
    if sys.platform.startswith('linux'):
        # CLOCK_BOOTTIME keeps counting through suspend; time.monotonic does not.
        boottime = time.clock_gettime_ns(time.CLOCK_BOOTTIME) // 1_000_000
        assert abs(steady_ms() - boottime) < 1000


def test_view_knows_when_artisan_is_stopping() -> None:
    assert view().stopping is False
    assert view(stopping=True).stopping is True
