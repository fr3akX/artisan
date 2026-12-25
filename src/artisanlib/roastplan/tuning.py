#
# ABOUT
# Artisan roast plans: how the roaster answers power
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

"""How strongly and how late the roaster answers a change of power.

Two batches follow one plan without corrections. In the first, power goes 10
points up for 30 s and later 10 points down; in the second the other way round.
What else differs between the two is a slow drift, so their difference shows
what the power did.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite, sqrt
from statistics import linear_regression
from typing import Final

from artisanlib.roastplan.follower import STRENGTH, PowerStep
from artisanlib.roastplan.plan import PlanError

STEPS_1: Final = (PowerStep(80, 110, 10), PowerStep(130, 160, -10))
STEPS_2: Final = (PowerStep(80, 110, -10), PowerStep(130, 160, 10))

FIRST_S: Final = 70  # the seconds that are compared
LAST_S: Final = 229

# How the heater and the beans delay the power, in seconds
FAST_LAGS: Final = (5, 15, 25, 40)
SLOW_LAGS: Final = (20, 40, 60, 80, 100, 130, 160, 200)

WEAKEST: Final = 0.03  # °C in 60 s for a point of power
STRONGEST: Final = 0.8
LARGEST_DOUBT: Final = 0.25  # of the answer itself
LARGEST_REST_C: Final = 0.6  # what the answer leaves unexplained

AIM: Final = 0.25  # strength times effect that brings the beans back without swinging
WEAKEST_CORRECTION: Final = 0.5
STRONGEST_CORRECTION: Final = 4.0
TUNED_BAND: Final = 10
CAUTIOUS_BAND: Final = 5


@dataclass(frozen=True, slots=True)
class Response:
    """What two tuning batches say. When not usable, strength and band are the cautious ones."""

    effect60: float  # °C the beans move in 60 s for one lasting point of power
    seconds: int  # when half of that is felt
    usable: bool
    strength: float
    band: int


def measure(bt_1: Sequence[float], bt_2: Sequence[float]) -> Response:
    """The answer to power, from the bean readings of batches 1 and 2 by second after loading."""
    if min(len(bt_1), len(bt_2)) <= LAST_S:
        raise PlanError('Both tuning batches must reach 3:50 after loading.')
    try:
        difference = [float(bt_1[t] - bt_2[t]) for t in range(FIRST_S, LAST_S + 1)]
    except (TypeError, OverflowError) as exc:
        raise PlanError('Bean readings are missing or invalid in a tuning batch.') from exc
    if not all(isfinite(value) for value in difference):
        raise PlanError('Bean readings are missing in a tuning batch.')
    try:
        return _measure(difference)
    except OverflowError as exc:
        raise PlanError('The bean readings in a tuning batch are out of range.') from exc


def _measure(difference: list[float]) -> Response:
    difference = _without_drift(difference)

    apart = [_points(STEPS_1, t) - _points(STEPS_2, t) for t in range(LAST_S + 1)]
    fits = [
        (_fit(difference, _without_drift(_felt(apart, fast, slow)[FIRST_S:])), fast, slow)
        for fast in FAST_LAGS
        for slow in SLOW_LAGS
    ]
    (rest, answer, doubt), fast, slow = min(fits)
    minute = _felt([1.0] * 60, fast, slow)

    effect60 = answer * minute[-1]
    usable = WEAKEST <= effect60 <= STRONGEST and doubt <= LARGEST_DOUBT * answer and rest <= LARGEST_REST_C
    return Response(
        effect60=effect60,
        seconds=next(second for second, felt in enumerate(minute, 1) if felt >= minute[-1] / 2),
        usable=usable,
        strength=min(max(AIM / effect60, WEAKEST_CORRECTION), STRONGEST_CORRECTION) if usable else STRENGTH,
        band=TUNED_BAND if usable else CAUTIOUS_BAND,
    )


def _points(steps: Sequence[PowerStep], t: int) -> int:
    return sum(step.points for step in steps if step.from_s <= t < step.to_s)


def _felt(points: Sequence[float], fast: int, slow: int) -> list[float]:
    """The bean temperature that power brings, second by second: delayed twice, then added up."""
    heater = heat = bt = 0.0
    result: list[float] = []
    for value in points:
        heater += (value - heater) / fast
        heat += (heater - heat) / slow
        bt += heat / 60
        result.append(bt)
    return result


def _without_drift(values: Sequence[float]) -> list[float]:
    """The values without their own straight line."""
    line = linear_regression(range(len(values)), values)
    return [value - line.intercept - line.slope * i for i, value in enumerate(values)]


def _fit(difference: Sequence[float], felt: Sequence[float]) -> tuple[float, float, float]:
    """How many times 'felt' is in 'difference', by least squares, both without drift.

    Returns the root mean square of what is left, the answer, and its standard error.
    """
    size = sum(f * f for f in felt)
    answer = sum(d * f for d, f in zip(difference, felt, strict=True)) / size
    squares = sum((d - answer * f) ** 2 for d, f in zip(difference, felt, strict=True))
    count = len(felt)
    # three values were taken from the data: the answer and the two of the line
    return sqrt(squares / count), answer, sqrt(squares / (count - 3) / size)
