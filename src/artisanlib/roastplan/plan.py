#
# ABOUT
# Reading and checking roast plans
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

"""A roast plan: what Artisan needs to repeat a roast.

A plan is a JSON file. Temperatures are °C. Times are seconds after loading,
except in "power_after" and "air_after", which count from first crack and take
over from "power" and "air" there. Whoever writes a plan, a plan outside the
limits below is refused with a sentence for the person roasting.
"""

import json
import sys
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import asdict, dataclass, fields
from operator import itemgetter
from typing import Any, Final, TypeGuard, cast

HARD_LIMIT_C: Final = 215.0
PLAN_VERSION: Final = 1
MAX_PLAN_BYTES: Final = 1_048_576


class PlanError(ValueError):
    """A reason the plan cannot be used, for the person roasting."""


@dataclass(frozen=True, slots=True)
class Move:
    at_s: float
    value: int


def value_at(moves: Sequence[Move], t: float, before: int) -> int:
    for move in reversed(moves):
        if move.at_s <= t:
            return move.value
    return before


def point_at(points: Sequence[tuple[float, float]], t: float) -> float:
    """The value on the line through the points, whose times rise. Both ends are held."""
    i = bisect_right(points, t, key=itemgetter(0))
    if i == 0:
        return points[0][1]
    if i == len(points):
        return points[-1][1]
    left, low = points[i - 1]
    right, high = points[i]
    return low + (high - low) * ((t - left) / (right - left))


@dataclass(frozen=True, slots=True)
class Plan:
    name: str
    coffee: str | None
    bean_lot: str | None
    green_g: int
    source_roast: str | None
    start_bt_c: float
    start_et_c: float
    warmup_target_c: float
    curve: tuple[tuple[float, float], ...]
    power: tuple[Move, ...]
    air: tuple[Move, ...]
    crack_bt_c: float
    crack_s: float
    power_after: tuple[Move, ...]
    air_after: tuple[Move, ...]
    development_s: int
    max_drop_bt_c: float
    band: int

    @property
    def total_s(self) -> float:
        return self.crack_s + self.development_s

    def bt_at(self, t: float) -> float:
        return point_at(self.curve, t)

    def power_at(self, t: float) -> int:
        return value_at(self.power, t, self.power[0].value)

    def air_at(self, t: float) -> int:
        return value_at(self.air, t, self.air[0].value)


def _finite(value: object) -> bool:
    # JSON booleans are also Python integers. Huge integers can overflow isfinite.
    return (isinstance(value, (float, int)) and not isinstance(value, bool)
            and -sys.float_info.max <= value <= sys.float_info.max)


def _number(value: float, label: str, low: float, high: float) -> None:
    if not _finite(value) or not low <= value <= high:
        raise PlanError(f'The {label} must be between {low:g} and {high:g}.')


def _whole(value: int, label: str, low: int, high: int) -> None:
    if type(value) is not int or not low <= value <= high:
        raise PlanError(f'The {label} must be a whole number between {low} and {high}.')


def _check_moves(moves: tuple[Move, ...], label: str, *, opening: bool) -> None:
    if len(moves) > 60:
        raise PlanError(f'The plan allows at most 60 {label} moves.')
    if opening and (not moves or moves[0].at_s != 0):
        raise PlanError(f'The first {label} move must be at 0 seconds.')
    previous = 0.0
    for move in moves:
        if not _finite(move.at_s) or move.at_s < previous:
            raise PlanError(f'The {label} moves must be in time order from 0 seconds onward.')
        _whole(move.value, f'{label} setting', 0, 100)
        previous = move.at_s


def _valid_text(text: object) -> bool:
    return isinstance(text, str) and not any(0xD800 <= ord(c) <= 0xDFFF for c in text)


def check_plan(plan: Plan) -> None:
    if not _valid_text(plan.name) or not 1 <= len(plan.name) <= 80:
        raise PlanError('The plan name must have 1 to 80 characters.')
    for label, text in (('coffee', plan.coffee),
                        ('bean lot', plan.bean_lot), ('source roast', plan.source_roast)):
        if text is not None and not _valid_text(text):
            raise PlanError(f'The {label} must be valid text.')
    _whole(plan.green_g, 'green weight in grams', 1, 2000)
    _number(plan.start_bt_c, 'starting bean temperature in °C', 100, 300)
    _number(plan.start_et_c, 'starting environment temperature in °C', 100, 300)
    _number(plan.warmup_target_c, 'warm-up target in °C', 100, 300)
    _number(plan.crack_bt_c, 'first crack temperature in °C', 150, 210)
    _number(plan.crack_s, 'time to first crack in seconds', 90, 1500)
    _whole(plan.development_s, 'development time in seconds', 10, 300)
    _number(plan.max_drop_bt_c, 'maximum drop temperature in °C', plan.crack_bt_c + 1, 214)
    _whole(plan.band, 'correction limit in points', 0, 10)

    if not plan.curve or plan.curve[0][0] != 0:
        raise PlanError('The bean temperature curve must start at 0 seconds.')
    previous = -1.0
    for time_s, bt in plan.curve:
        if not _finite(time_s) or time_s <= previous:
            raise PlanError('Each time on the curve must be later than the previous one.')
        if time_s - previous > 10:
            raise PlanError('The curve has a gap longer than 10 seconds.')
        _number(bt, 'bean temperature on the curve in °C', 20, 300)
        previous = time_s
    if previous < plan.crack_s:
        raise PlanError('The curve must reach first crack.')

    _check_moves(plan.power, 'power', opening=True)
    _check_moves(plan.air, 'air', opening=True)
    _check_moves(plan.power_after, 'power after first crack', opening=False)
    _check_moves(plan.air_after, 'air after first crack', opening=False)


def _check_size(text: str) -> None:
    if len(text) > MAX_PLAN_BYTES or len(text.encode('utf-8', errors='surrogatepass')) > MAX_PLAN_BYTES:
        raise PlanError('The plan file is too large. It must fit in 1 MiB.')


def dump_plan(plan: Plan) -> str:
    check_plan(plan)
    text = json.dumps({'version': PLAN_VERSION, **asdict(plan)}, ensure_ascii=False, indent=2, allow_nan=False)
    _check_size(text)
    return text


def _array(value: object) -> TypeGuard[list[Any]]:
    return isinstance(value, list)


def _curve(points: object) -> tuple[tuple[float, float], ...]:
    if not _array(points):
        raise PlanError('The plan needs a bean temperature curve.')
    result: list[tuple[float, float]] = []
    for point in points:
        if not _array(point) or len(point) != 2:
            raise PlanError('Each point on the curve needs a time and a bean temperature.')
        t, bt = point
        result.append((t, bt))
    return tuple(result)


def _moves(items: object, label: str) -> tuple[Move, ...]:
    if not _array(items):
        raise PlanError(f'The plan needs a list of {label} moves.')
    result: list[Move] = []
    for item in items:
        if not isinstance(item, dict) or 'at_s' not in item or 'value' not in item:
            raise PlanError(f'Each {label} move needs a time and a setting.')
        move = cast(dict[str, Any], item)
        result.append(Move(move['at_s'], move['value']))
    return tuple(result)


def parse_plan(text: str) -> Plan:
    _check_size(text)
    nonfinite = False

    def read_float(token: str) -> float:
        nonlocal nonfinite
        value = float(token)
        if not _finite(value):
            nonfinite = True
        return value

    try:
        raw = json.loads(text, parse_constant=read_float, parse_float=read_float)
    except (ValueError, RecursionError) as exc:
        raise PlanError('The plan file could not be read as JSON.') from exc
    if not isinstance(raw, dict):
        raise PlanError('The file must contain one roast plan.')
    data = cast(dict[str, Any], raw)
    if type(data.get('version')) is not int or data['version'] != PLAN_VERSION:
        raise PlanError('This plan version is missing or unsupported.')
    for key in ('coffee', 'bean_lot', 'source_roast'):
        if key not in data:
            raise PlanError(f'The plan is missing the {key.replace("_", " ")} field.')
    # Missing required values go through the same field-specific checks as invalid values.
    values: dict[str, Any] = {field.name: data.get(field.name) for field in fields(Plan)}
    values['curve'] = _curve(values['curve'])
    for key in ('power', 'air', 'power_after', 'air_after'):
        values[key] = _moves(values[key], key.replace('_after', ' after first crack'))
    plan = Plan(**values)
    check_plan(plan)
    # Give field-specific errors first, then catch invalid numbers even in extensions.
    if nonfinite:
        raise PlanError('The plan contains an invalid number.')
    return plan
