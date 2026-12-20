#
# ABOUT
# Artisan Roast Server live link wire protocol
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

"""Frames of the live link, protocol 1, as the station (Artisan) speaks it.

The binding description is the server's ``docs/live-link-v1.md``. Artisan keeps
one WebSocket to the Roast Server, sends what the roaster is doing and receives
commands. Every frame is one JSON object with a ``type``. Temperatures on the
wire are degrees Celsius; ``t`` and ``age_ms`` are milliseconds of the hub's
own clock. Nothing here touches Qt or the network.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import json
import math
import sys
import time
from typing import Final, cast
from uuid import UUID

PROTOCOL: Final = 1
# A command older than this must not act any more.
COMMAND_BUDGET_MS: Final = 3000
MAX_HISTORY_SAMPLES: Final = 10_800
WARMUP_MIN_C: Final = 100.0
WARMUP_MAX_C: Final = 300.0

_LIVE_PATH: Final = '/api/v1/live/station'
_MAX_SLIDERS: Final = 8
_MAX_NAME_CHARS: Final = 40
_MAX_ID_CHARS: Final = 64
_MAX_TEXT_CHARS: Final = 300
# What the hub accepts; anything outside is sent as "unknown" rather than
# having the hub close the connection over one wild reading.
_TEMPERATURE_C: Final = (-100.0, 1000.0)
_RATE_C_PER_MIN: Final = (-1000.0, 1000.0)
_SECONDS: Final = (0.0, 100_000.0)
_SLIDER: Final = (-100_000.0, 100_000.0)
_EVENT_NAMES: Final = (
    'charge',
    'dry_end',
    'fc_start',
    'fc_end',
    'sc_start',
    'sc_end',
    'drop',
    'cool_end',
)

Sample = tuple[float, float | None, float | None, float | None]


class ProtocolError(ValueError):
    """A frame from the hub that is not valid for this protocol."""


@dataclass(frozen=True, slots=True)
class SliderSpec:
    index: int
    name: str
    minimum: float
    maximum: float
    step: float


@dataclass(frozen=True, slots=True)
class RoasterView:
    """What Artisan shows right now, in wire units (degrees Celsius).

    It is both what the link says about the roaster and what the rules for
    remote commands decide on.
    """

    monitoring: bool
    recording: bool
    # Number of samples recorded so far.
    samples: int
    # Seconds since START.
    elapsed_s: float | None
    # Seconds since START of CHARGE, DRY END, FC START, FC END, SC START,
    # SC END, DROP and COOL END; None until marked.
    events: tuple[float | None, ...]
    bt: float | None
    et: float | None
    bt_ror: float | None
    et_ror: float | None
    # The sliders that send a command, and their positions as (index, value).
    sliders: tuple[SliderSpec, ...]
    slider_values: tuple[tuple[int, float], ...]
    warmup_available: bool
    warmup_on: bool | None
    warmup_target_c: float | None
    # The roaster has answered, so it takes commands.
    roaster_ready: bool
    charged: bool
    # The last roast has changes that are not saved.
    unsaved: bool
    # A window on the computer is waiting for an answer.
    dialog_open: bool
    remote_control: bool
    display_unit: str
    # Artisan was switched OFF and is still stopping its sampler; until that
    # is done its own ON and START buttons are disabled.
    stopping: bool = False

    @property
    def warmup_can_change(self) -> bool:
        return self.warmup_available and self.roaster_ready and not self.charged

    @property
    def attention(self) -> str | None:
        """Why somebody is needed at the computer, if so."""
        if self.dialog_open:
            return 'A window is waiting for an answer on the computer.'
        if self.unsaved and not self.recording:
            return 'The last roast is not saved.'
        return None


@dataclass(frozen=True, slots=True)
class Command:
    id: str
    action: str
    slider_index: int | None
    slider_value: float | None
    target_c: float | None
    # Who sent it, as free text for the message line.
    by: str
    # Its age when the hub wrote it, and the hub's clock at that moment.
    age_ms: int
    t: int


@dataclass(frozen=True, slots=True)
class Ping:
    t: int
    rtt_ms: int | None


def steady_ms() -> int:
    """Milliseconds of a clock that keeps counting while the computer sleeps.

    The age of a command is judged against the hub's clock as learnt from its
    pings. With a clock that stands still during sleep (`time.monotonic` on
    Linux and macOS), pings and a command that waited out the sleep would
    look as if they had just been sent.
    """
    clock = getattr(time, 'CLOCK_MONOTONIC' if sys.platform == 'darwin' else 'CLOCK_BOOTTIME', None)
    if clock is not None and hasattr(time, 'clock_gettime_ns'):
        try:
            return time.clock_gettime_ns(clock) // 1_000_000
        except OSError:
            pass
    # Windows: the performance counter behind time.monotonic counts through sleep.
    return time.monotonic_ns() // 1_000_000


def live_url(origin: str) -> str:
    """The station address of a canonical Roast Server origin."""
    for scheme, socket_scheme in (('https://', 'wss://'), ('http://', 'ws://')):
        if origin.startswith(scheme):
            host = origin[len(scheme) :]
            if host and not any(mark in host for mark in '/?#'):
                return f'{socket_scheme}{host}{_LIVE_PATH}'
    raise ValueError('not a canonical origin')


class HubClock:
    """The hub's clock, learnt from its pings so that no delayed ping fools it.

    A ping (and a command beside it) that the network held up would make the
    hub's clock look earlier than it is, and the command fresh. So the ping
    that travelled fastest decides: the largest "hub time minus local time"
    seen is kept, fading by 1 ms per second so that two drifting clocks are
    still followed.
    """

    __slots__ = ('_difference', '_recorded_ms')

    def __init__(self) -> None:
        self._difference: int | None = None
        self._recorded_ms: int = 0

    def _faded(self, local_ms: int) -> int | None:
        if self._difference is None:
            return None
        return self._difference - max(0, local_ms - self._recorded_ms) // 1000

    def on_ping(self, hub_t: int, local_ms: int) -> None:
        shown = hub_t - local_ms
        kept = self._faded(local_ms)
        if kept is None or kept <= shown:
            self._difference = shown
            self._recorded_ms = local_ms

    def hub_now_at_least(self, local_ms: int) -> int | None:
        """A time the hub's clock has certainly reached; None before any ping."""
        kept = self._faded(local_ms)
        if kept is None:
            return None
        return max(0, local_ms + kept)


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _clean_name(text: str) -> str:
    # The name ends up in Artisan's message line and log, which render markup.
    return ''.join(char for char in text if char.isprintable() and char not in '<>&')[:_MAX_NAME_CHARS]


def _parse_command(frame: dict[str, object]) -> Command:
    raw_id = frame.get('id')
    action = frame.get('action')
    by = frame.get('by')
    age_ms = frame.get('age_ms')
    t = frame.get('t')
    if not isinstance(raw_id, str) or not isinstance(action, str) or not isinstance(by, str):
        raise ProtocolError('command without id, action or sender')
    try:
        command_id = str(UUID(raw_id))
    except ValueError as error:
        raise ProtocolError('command id is not a UUID') from error
    if not isinstance(age_ms, int) or isinstance(age_ms, bool) or age_ms < 0:
        raise ProtocolError('command without a valid age')
    if not isinstance(t, int) or isinstance(t, bool) or t < 0:
        raise ProtocolError('command without the hub time')
    slider_index: int | None = None
    slider_value: float | None = None
    target_c: float | None = None
    raw_value = frame.get('value')
    if isinstance(raw_value, dict):
        value = cast('dict[str, object]', raw_value)
        if action == 'slider':
            index = value.get('index')
            position = value.get('value')
            if not isinstance(index, int) or isinstance(index, bool) or not isinstance(position, (int, float)) or isinstance(position, bool):
                raise ProtocolError('slider command with a wrong value')
            slider_index = index
            slider_value = float(position)
        elif action == 'warmup_target':
            target = value.get('target_c')
            if not isinstance(target, (int, float)) or isinstance(target, bool):
                raise ProtocolError('warm-up target with a wrong value')
            target_c = float(target)
    elif raw_value is not None:
        raise ProtocolError('command value is not an object')
    return Command(
        id=command_id,
        action=action,
        slider_index=slider_index,
        slider_value=slider_value,
        target_c=target_c,
        by=_clean_name(by),
        age_ms=age_ms,
        t=t,
    )


def parse_hub_frame(text: str) -> Command | Ping | None:
    """A frame from the hub; None for a type this Artisan does not know."""
    try:
        loaded: object = json.loads(text)
    except ValueError as error:
        raise ProtocolError('frame is not JSON') from error
    if not isinstance(loaded, dict):
        raise ProtocolError('frame is not an object with a type')
    frame = cast('dict[str, object]', loaded)
    kind = frame.get('type')
    if not isinstance(kind, str):
        raise ProtocolError('frame is not an object with a type')
    if kind == 'ping':
        t = frame.get('t')
        rtt_ms = frame.get('rtt_ms')
        if not isinstance(t, int) or isinstance(t, bool) or t < 0:
            raise ProtocolError('ping without the hub time')
        if rtt_ms is not None and not _is_int(rtt_ms):
            raise ProtocolError('ping with a wrong round trip')
        return Ping(t=t, rtt_ms=rtt_ms if isinstance(rtt_ms, int) else None)
    if kind == 'command':
        return _parse_command(frame)
    return None


def _within(value: float | None, bounds: tuple[float, float]) -> float | None:
    """The value if the hub would accept it, else None ("unknown")."""
    if value is None or not _is_number(value) or not math.isfinite(value):
        return None
    if not bounds[0] <= value <= bounds[1]:
        return None
    return float(value)


def _dump(frame: dict[str, object]) -> str:
    return json.dumps(frame, allow_nan=False, separators=(',', ':'))


def hello_frame(
    *,
    artisan_version: str,
    instance: str,
    display_unit: str,
    remote_control: bool,
    sliders: Sequence[SliderSpec],
    warmup_available: bool,
) -> str:
    return _dump(
        {
            'type': 'hello',
            'protocol': PROTOCOL,
            'artisan_version': artisan_version[:_MAX_NAME_CHARS],
            'instance': instance[:_MAX_ID_CHARS],
            'display_unit': 'F' if display_unit == 'F' else 'C',
            'remote_control': remote_control,
            'sliders': [
                {
                    'index': slider.index,
                    'name': slider.name[:_MAX_NAME_CHARS],
                    'min': slider.minimum,
                    'max': slider.maximum,
                    'step': slider.step,
                }
                for slider in list(sliders)[:_MAX_SLIDERS]
            ],
            'warmup': {
                'available': warmup_available,
                'min_c': WARMUP_MIN_C,
                'max_c': WARMUP_MAX_C,
            },
        }
    )


def state_frame(seq: int, view: RoasterView, roast_id: str | None) -> str:
    events = list(view.events) + [None] * len(_EVENT_NAMES)
    attention = view.attention
    return _dump(
        {
            'type': 'state',
            'seq': seq,
            'monitoring': view.monitoring,
            'recording': view.recording,
            'remote_control': view.remote_control,
            'roast': {
                'id': None if roast_id is None else roast_id[:_MAX_ID_CHARS],
                'elapsed_s': _within(view.elapsed_s, _SECONDS),
                'events': {name: _within(events[slot], _SECONDS) for slot, name in enumerate(_EVENT_NAMES)},
            },
            'readings': {
                'bt': _within(view.bt, _TEMPERATURE_C),
                'et': _within(view.et, _TEMPERATURE_C),
                'bt_ror': _within(view.bt_ror, _RATE_C_PER_MIN),
                'et_ror': _within(view.et_ror, _RATE_C_PER_MIN),
            },
            'sliders': [
                {'index': index, 'value': value}
                for index, value in view.slider_values[:_MAX_SLIDERS]
                if _within(value, _SLIDER) is not None
            ],
            'warmup': {
                'on': view.warmup_on,
                'target_c': _within(view.warmup_target_c, _TEMPERATURE_C),
                'can_change': view.warmup_can_change,
            },
            'attention': None if attention is None else attention[:_MAX_TEXT_CHARS],
        }
    )


def history_frame(roast_id: str, samples: Sequence[Sample]) -> str:
    """The curve so far, thinned evenly to what the hub keeps."""
    kept = list(samples)
    if len(kept) > MAX_HISTORY_SAMPLES:
        step = math.ceil(len(kept) / (MAX_HISTORY_SAMPLES - 1))
        last = kept[-1]
        kept = kept[::step]
        if kept[-1] is not last:
            kept.append(last)
    rows: list[list[float | None]] = []
    for t, bt, et, bt_ror in kept:
        seconds = _within(t, _SECONDS)
        if seconds is None:
            continue
        rows.append(
            [
                seconds,
                _within(bt, _TEMPERATURE_C),
                _within(et, _TEMPERATURE_C),
                _within(bt_ror, _RATE_C_PER_MIN),
            ]
        )
    return _dump({'type': 'history', 'roast_id': roast_id[:_MAX_ID_CHARS], 'samples': rows})


def result_frame(command_id: str, ok: bool, code: str | None = None, message: str | None = None) -> str:
    return _dump(
        {
            'type': 'result',
            'id': command_id,
            'ok': ok,
            'code': code,
            'message': None if message is None else message[:_MAX_TEXT_CHARS],
        }
    )


def pong_frame(t: int) -> str:
    return _dump({'type': 'pong', 't': t})
