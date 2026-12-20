#
# ABOUT
# Artisan Roast Server live link: rules for remote commands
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

"""What a remote command may do, given what Artisan shows.

A command from the phone does what Artisan's own button or slider would do,
with four differences: it never undoes (a second DROP changes nothing), it
never acts late, it never acts while somebody is needed at the computer, and
it is refused unless remote control is switched on. The sentences here are
shown on the phone; they are plain English and not translated.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Final

from artisanlib.roastserver.live_protocol import (
    COMMAND_BUDGET_MS,
    WARMUP_MAX_C,
    WARMUP_MIN_C,
    Command,
    RoasterView,
)


class Do(Enum):
    """What Artisan is asked to do for an accepted command."""

    MONITOR_ON = 'ON'
    MONITOR_OFF = 'OFF'
    START = 'START'
    CHARGE = 'CHARGE'
    DRY_END = 'DRY END'
    FC_START = 'FC START'
    FC_END = 'FC END'
    SC_START = 'SC START'
    SC_END = 'SC END'
    DROP = 'DROP'
    COOL_END = 'COOL END'
    RESET = 'RESET'
    SLIDER = 'SLIDER'
    WARMUP_ON = 'WARM-UP ON'
    WARMUP_OFF = 'WARM-UP OFF'
    WARMUP_TARGET = 'WARM-UP TARGET'
    # Accepted, and already so: nothing to press.
    NOTHING = ''


@dataclass(frozen=True, slots=True)
class Decision:
    do: Do | None
    code: str | None
    message: str | None

    @property
    def ok(self) -> bool:
        return self.code is None


# The event actions, with their slot in `RoasterView.events`.
_EVENTS: Final[dict[str, tuple[int, Do]]] = {
    'charge': (0, Do.CHARGE),
    'dry_end': (1, Do.DRY_END),
    'fc_start': (2, Do.FC_START),
    'fc_end': (3, Do.FC_END),
    'sc_start': (4, Do.SC_START),
    'sc_end': (5, Do.SC_END),
    'drop': (6, Do.DROP),
    'cool_end': (7, Do.COOL_END),
}
_ACTIONS: Final = frozenset(
    {
        'monitor_on',
        'monitor_off',
        'start',
        'reset',
        'slider',
        'warmup_on',
        'warmup_off',
        'warmup_target',
        *_EVENTS,
    }
)
_SAVE_FIRST: Final = 'The last roast is not saved. Save or discard it at the computer first.'
_STILL_STOPPING: Final = 'Artisan is still switching OFF. Try again in a moment.'


def _accept(do: Do) -> Decision:
    return Decision(do, None, None)


def _refuse(code: str, message: str) -> Decision:
    return Decision(None, code, message)


def _slider(command: Command, view: RoasterView) -> Decision:
    index, value = command.slider_index, command.slider_value
    if index is None or value is None:
        return _refuse('unknown_action', 'The slider value is missing.')
    spec = next((slider for slider in view.sliders if slider.index == index), None)
    if spec is None:
        return _refuse('out_of_range', 'Artisan has no such slider.')
    if not spec.minimum <= value <= spec.maximum:
        return _refuse(
            'out_of_range',
            f'{spec.name} goes from {spec.minimum:g} to {spec.maximum:g}.',
        )
    # The slider would move and say "done" while nothing reaches the roaster.
    if not view.monitoring:
        return _refuse('not_possible_now', 'Artisan is OFF. Switch it ON first.')
    if not view.roaster_ready:
        return _refuse('roaster_not_ready', 'The roaster has not answered yet.')
    return _accept(Do.SLIDER)


def _warmup(command: Command, view: RoasterView) -> Decision:
    if command.action == 'warmup_target' and command.target_c is None:
        return _refuse('unknown_action', 'The warm-up target is missing.')
    if not view.warmup_available:
        return _refuse('not_possible_now', 'This roaster setup has no warm-up.')
    if command.action == 'warmup_off':
        # Always possible, as in Artisan: also with the roaster silent or after CHARGE.
        return _accept(Do.NOTHING if view.warmup_on is False else Do.WARMUP_OFF)
    if not view.roaster_ready:
        return _refuse('roaster_not_ready', 'The roaster has not answered yet.')
    if view.charged:
        return _refuse('not_possible_now', 'Warm-up is only possible before CHARGE.')
    if command.target_c is not None:
        if not WARMUP_MIN_C <= command.target_c <= WARMUP_MAX_C:
            return _refuse(
                'out_of_range',
                f'The warm-up target must be {WARMUP_MIN_C:g} to {WARMUP_MAX_C:g} °C.',
            )
        return _accept(Do.WARMUP_TARGET)
    return _accept(Do.NOTHING if view.warmup_on is True else Do.WARMUP_ON)


def _event(command: Command, view: RoasterView) -> Decision:
    slot, do = _EVENTS[command.action]
    if slot < len(view.events) and view.events[slot] is not None:
        # Artisan's buttons toggle; a remote command never undoes.
        return _accept(Do.NOTHING)
    if not view.recording or view.samples < 2:
        return _refuse('not_possible_now', f'{do.value} needs a running roast.')
    return _accept(do)


def _for_action(command: Command, view: RoasterView) -> Decision:
    action = command.action
    if action in _EVENTS:
        return _event(command, view)
    if action == 'slider':
        return _slider(command, view)
    if action in {'warmup_on', 'warmup_off', 'warmup_target'}:
        return _warmup(command, view)
    if action == 'monitor_on':
        if view.monitoring:
            return _accept(Do.NOTHING)
        if view.stopping:
            return _refuse('not_possible_now', _STILL_STOPPING)
        if view.unsaved:
            return _refuse('needs_attention', _SAVE_FIRST)
        return _accept(Do.MONITOR_ON)
    if action == 'monitor_off':
        return _accept(Do.MONITOR_OFF if view.monitoring else Do.NOTHING)
    if action == 'start':
        if view.recording:
            return _accept(Do.NOTHING)
        if view.stopping:
            return _refuse('not_possible_now', _STILL_STOPPING)
        if view.unsaved:
            return _refuse('needs_attention', _SAVE_FIRST)
        return _accept(Do.START)
    # reset
    if view.recording:
        return _refuse('not_possible_now', 'Stop the roast first.')
    if view.monitoring or view.stopping:
        # Artisan hides RESET while ON: it disconnects the devices.
        return _refuse('not_possible_now', 'Switch Artisan OFF first.')
    if view.unsaved:
        return _refuse('needs_attention', _SAVE_FIRST)
    return _accept(Do.RESET)


def decide(command: Command, view: RoasterView, total_age_ms: int | None) -> Decision:
    """Whether `command` may act now, and what it then does.

    `total_age_ms` is the command's age at this moment, with every leg of its
    way counted; None while the hub's clock is not known, which is not "new".
    """
    if command.action == 'probe':
        # Measures the round trip; touches nothing, so nothing can forbid it.
        return _accept(Do.NOTHING)
    if command.action not in _ACTIONS:
        return _refuse('unknown_action', 'This Artisan does not know that command.')
    if command.action == 'slider' and (command.slider_index is None or command.slider_value is None):
        return _refuse('unknown_action', 'The slider value is missing.')
    if command.action == 'warmup_target' and command.target_c is None:
        return _refuse('unknown_action', 'The warm-up target is missing.')
    if total_age_ms is None or total_age_ms > COMMAND_BUDGET_MS:
        return _refuse('expired', 'The command arrived too late.')
    if not view.remote_control:
        return _refuse('remote_control_off', 'Remote control is switched off in Artisan.')
    if view.dialog_open:
        return _refuse(
            'needs_attention',
            'A window is waiting for an answer on the computer.',
        )
    return _for_action(command, view)
