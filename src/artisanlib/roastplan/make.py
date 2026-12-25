#
# ABOUT
# Artisan roast plans: a recorded roast becomes a plan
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

"""A recorded roast becomes a plan.

The recorded slider moves are cleaned first: the X3 reports its settings back,
late and with 1 for 0, and a hand on a slider passes values nobody meant.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from math import isfinite
from operator import itemgetter
from typing import Final

from artisanlib.roastplan.plan import HARD_LIMIT_C, Move, Plan, PlanError, check_plan, point_at

AIR: Final = 0  # slider numbers
POWER: Final = 3

LONGEST_HOLE_S: Final = 5.0  # in the readings
JITTER_S: Final = 2.0  # a move followed by another this soon was not meant
LATEST_OPENING_S: Final = 15.0  # a first move up to then stands for the value at loading
CRACK_MOVES_S: Final = 3.0  # moves this shortly before first crack belong to it
SPARE_C: Final = 4.0  # the beans may get this much hotter than at the recorded drop
BAND: Final = 10


@dataclass(frozen=True, slots=True)
class RecordedRoast:
    """A finished roast. 'charge', 'crack' and 'drop' are positions in 'times'."""

    title: str
    roast_uuid: str | None
    coffee: str | None
    bean_lot: str | None
    green_g: int
    times: tuple[float, ...]
    bt: tuple[float | None, ...]
    et: tuple[float | None, ...]
    charge: int | None
    crack: int | None
    drop: int | None
    controls: tuple[tuple[float, int, int], ...]  # time as in 'times', slider, value


def make_plan(
    roast: RecordedRoast,
    *,
    name: str,
    warmup_target_c: float,
    development_s: int | None = None,
    max_drop_bt_c: float | None = None,
) -> Plan:
    """The plan that repeats 'roast'. Raises PlanError when the roast does not allow one."""
    if roast.charge is None or roast.crack is None or roast.drop is None:
        marks = (('CHARGE', roast.charge), ('FC START', roast.crack), ('DROP', roast.drop))
        missing = ', '.join(mark for mark, position in marks if position is None)
        raise PlanError(f'This roast cannot become a plan. Not marked: {missing}.')
    if not 0 <= roast.charge < roast.crack < roast.drop < len(roast.times):
        raise PlanError('Check the order and positions of CHARGE, FC START and DROP.')
    if not len(roast.times) == len(roast.bt) == len(roast.et):
        raise PlanError('The temperature readings do not match the sample times.')
    if not all(isfinite(t) for t in roast.times) or any(b <= a for a, b in pairwise(roast.times)):
        raise PlanError('The sample times must increase throughout the roast.')
    if any(not isfinite(t) for t, slider, _ in roast.controls if slider in (AIR, POWER)):
        raise PlanError('A power or air move has an invalid time.')
    loaded = roast.times[roast.charge]
    crack = roast.times[roast.crack] - loaded
    drop = roast.times[roast.drop] - loaded
    if not isfinite(drop):
        raise PlanError('The recorded drop time is invalid.')

    bt = _readings(roast.times, roast.bt, loaded)
    if not bt:
        raise PlanError('The bean temperature readings are missing.')
    _refuse_holes(bt, drop)
    et = _readings(roast.times, roast.et, loaded)
    if not any(abs(t) <= LONGEST_HOLE_S for t, _ in et):
        raise PlanError('The environment temperature at loading is missing.')

    power, power_after = _split(_moves(roast.controls, POWER, loaded, drop, 'power'), crack)
    air, air_after = _split(_moves(roast.controls, AIR, loaded, drop, 'air'), crack)

    if max_drop_bt_c is None:
        max_drop_bt_c = round(min(point_at(bt, drop) + SPARE_C, HARD_LIMIT_C - 1), 1)
    plan = Plan(
        name=name,
        coffee=roast.coffee,
        bean_lot=roast.bean_lot,
        green_g=roast.green_g,
        source_roast=roast.roast_uuid,
        start_bt_c=round(point_at(bt, 0), 1),
        start_et_c=round(point_at(et, 0), 1),
        warmup_target_c=warmup_target_c,
        curve=tuple((float(t), _mean_over_5_s(bt, t)) for t in range(int(drop) + 1)),
        power=power,
        air=air,
        crack_bt_c=round(point_at(bt, crack), 1),
        crack_s=round(crack, 1),
        power_after=power_after,
        air_after=air_after,
        development_s=round(drop - crack) if development_s is None else development_s,
        max_drop_bt_c=max_drop_bt_c,
        band=BAND,
    )
    check_plan(plan)
    return plan


def _readings(
    times: Sequence[float], values: Sequence[float | None], loaded: float
) -> list[tuple[float, float]]:
    """The readings that exist, by seconds after loading."""
    return [(t - loaded, value) for t, value in zip(times, values, strict=True) if value is not None and isfinite(value)]


def _refuse_holes(bt: Sequence[tuple[float, float]], drop: float) -> None:
    for before, after in pairwise([0.0, *(t for t, _ in bt if 0 < t < drop), drop]):
        if after - before > LONGEST_HOLE_S:
            clock = f'{int(before) // 60}:{int(before) % 60:02d}'
            raise PlanError(f'The bean temperature is missing for {after - before:.0f} s at {clock}.')


def _mean_over_5_s(bt: Sequence[tuple[float, float]], t: float) -> float:
    return round(sum(point_at(bt, t + shift) for shift in (-2, -1, 0, 1, 2)) / 5, 2)


def _moves(
    controls: Sequence[tuple[float, int, int]], slider: int, loaded: float, drop: float, what: str
) -> list[tuple[float, int]]:
    """The meant moves of one slider from loading to the drop. The first one is at 0."""
    moves = [
        (t - loaded, 0 if value == 1 else value)
        for t, which, value in sorted(controls, key=itemgetter(0))
        if which == slider and t - loaded < drop
    ]
    moves = _changes(_meant(_changes(moves)))

    in_force = [value for t, value in moves if t <= 0]
    later = [(t, value) for t, value in moves if t > 0]
    if not in_force:
        if not later or later[0][0] > LATEST_OPENING_S:
            raise PlanError(f'The roast does not say what the {what} at loading was.')
        in_force = [later.pop(0)[1]]
    return [(0.0, in_force[-1]), *later]


def _meant(moves: Sequence[tuple[float, int]]) -> list[tuple[float, int]]:
    """Moves in quick succession become one: the last value, from when it was first set."""
    runs: list[list[tuple[float, int]]] = []
    for move in moves:
        if runs and move[0] - runs[-1][-1][0] <= JITTER_S:
            runs[-1].append(move)
        else:
            runs.append([move])
    return [next(move for move in run if move[1] == run[-1][1]) for run in runs]


def _changes(moves: Sequence[tuple[float, int]]) -> list[tuple[float, int]]:
    """Without the moves that set the value that is already set."""
    return [move for i, move in enumerate(moves) if i == 0 or move[1] != moves[i - 1][1]]


def _split(moves: Sequence[tuple[float, int]], crack: float) -> tuple[tuple[Move, ...], tuple[Move, ...]]:
    """The moves by the clock from loading, and those by the clock from first crack."""
    border = crack - CRACK_MOVES_S
    until = tuple(Move(round(t, 1), value) for t, value in moves if t <= border)
    # by time, so that of two moves just before the crack only the last is left
    after = {round(max(0.0, t - crack), 1): value for t, value in moves if t > border}
    return until, tuple(Move(t, value) for t, value in after.items())
