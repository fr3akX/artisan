#
# ABOUT
# Compare three saved roasts with the same plan, without starting Artisan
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

"""Compare three consecutive .alog files. All times are from CHARGE and all temperatures in °C."""

from __future__ import annotations

import argparse
import ast
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
import json
from math import isfinite
from pathlib import Path
import sys
from typing import TYPE_CHECKING, Any, Final, cast

from artisanlib.roastplan.plan import Plan, PlanError, parse_plan, point_at

if TYPE_CHECKING:
    from artisanlib.atypes import ProfileData

# Same file size limit as roastserver.contract, without its optional dependencies.
_MAX_PROFILE_BYTES: Final = 16 * 1024 * 1024
_FROM_S: Final = 90.0
# Artisan saves BT to eight decimal places, including in Fahrenheit.
_PRECISION: Final = 1e-8


@dataclass(frozen=True, slots=True)
class _Roast:
    plan: Plan
    tapped: bool
    crack_s: float
    error_c: float
    error_at_s: float
    drop_c: float


def _number(value: object, label: str) -> float:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not -sys.float_info.max <= value <= sys.float_info.max):
        raise PlanError(f'Invalid {label}.')
    return float(value)


def _temperature(value: object, mode: str) -> float:
    bt = _number(value, 'bean temperature')
    if bt == -1:  # Artisan's missing reading, in either unit
        raise PlanError('A bean temperature reading is missing.')
    return (bt - 32) * (5 / 9) if mode == 'F' else bt


def _record(record: dict[str, Any] | None) -> tuple[Plan, bool, float]:
    if not isinstance(record, dict) or type(record.get('version')) is not int or record['version'] != 1:
        raise PlanError('A version 1 roast plan record is required.')
    try:
        text = json.dumps(record.get('plan'), allow_nan=False, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise PlanError('The recorded plan is unreadable.') from exc
    plan = parse_plan(text)
    crack = record.get('crack')
    if not isinstance(crack, dict):
        raise PlanError('The first crack record is missing.')
    # The tap may be between samples. A predicted mark in Artisan looks just
    # like a tap, so use the session record for both timing and provenance.
    marks = cast(dict[str, object], crack)
    heard = marks.get('heard_s')
    time_s = heard if heard is not None else marks.get('predicted_s')
    return plan, heard is not None, _number(time_s, 'time to first crack')


def _largest_error(plan: Plan, readings: list[tuple[float, float]], crack_s: float) -> tuple[float, float]:
    # The difference of two linear segments is linear. Checking both curves'
    # knots and the two ends catches the largest error even on different grids.
    times = {_FROM_S, crack_s}
    for points in (readings, plan.curve):
        times.update(t for t, _ in points if _FROM_S <= t <= crack_s)
    return max((abs(point_at(readings, t) - plan.bt_at(t)), t) for t in times)


def _measure(profile: ProfileData) -> _Roast:
    plan, tapped, crack_s = _record(profile.get('roastPlanRecord'))
    mode = profile.get('mode')
    if mode not in ('C', 'F'):
        raise PlanError('The temperature unit must be C or F.')
    times = profile.get('timex')
    bt = profile.get('temp2')
    marks = profile.get('timeindex')
    if not isinstance(times, list) or not isinstance(bt, list) or len(times) != len(bt):
        raise PlanError('The bean readings must match the sample times.')
    if not isinstance(marks, list) or len(marks) < 7:
        raise PlanError('The CHARGE and DROP marks are missing.')
    charge, drop = marks[0], marks[6]
    if type(charge) is not int or type(drop) is not int or not 0 <= charge < drop < len(times):
        raise PlanError('Check the positions of CHARGE and DROP.')

    loaded_s = _number(times[charge], 'CHARGE time')
    elapsed = [_number(t, 'sample time') - loaded_s for t in times[charge:drop + 1]]
    if not isfinite(elapsed[-1]) or any(b <= a for a, b in pairwise(elapsed)):
        raise PlanError('Sample times must increase from CHARGE to DROP.')
    if not _FROM_S <= crack_s < elapsed[-1]:
        raise PlanError('First crack must be at least 90 s after CHARGE and before DROP.')
    if elapsed[bisect_left(elapsed, _FROM_S)] > crack_s:
        raise PlanError('No bean readings from 90 s to first crack.')

    # Include the two samples bracketing each endpoint only when needed.
    first = bisect_right(elapsed, _FROM_S) - 1
    last = bisect_left(elapsed, crack_s)
    readings = [(elapsed[i], _temperature(bt[charge + i], mode)) for i in range(first, last + 1)]
    error, when = _largest_error(plan, readings, crack_s)
    return _Roast(plan, tapped, crack_s, error, when, _temperature(bt[drop], mode))


def _show(value: float, limit: int) -> str:
    # Do not round a small failure down to the stated limit.
    if value > limit + _PRECISION and round(value, 2) == limit:
        return f'over {limit}'
    return f'{round(value, 2):g}'


def judge(profiles: Sequence[dict[str, Any]]) -> list[tuple[str, bool]]:
    """Return one result per goal. Refuse incomparable or incomplete profiles."""
    if len(profiles) != 3:
        raise PlanError('Choose three consecutive roasts of the same plan.')
    roasts: list[_Roast] = []
    seen: set[str] = set()
    for index, profile in enumerate(profiles, 1):
        identifier = profile.get('roastUUID')
        if isinstance(identifier, str) and identifier:
            if identifier in seen:
                raise PlanError('Choose three different roasts.')
            seen.add(identifier)
        try:
            roasts.append(_measure(cast('ProfileData', profile)))
        except PlanError as exc:
            raise PlanError(f'Roast {index}. {exc}') from exc
    if any(roast.plan != roasts[0].plan for roast in roasts[1:]):
        raise PlanError('All three roasts must use the same plan.')

    tapped = sum(roast.tapped for roast in roasts)
    cracks = [roast.crack_s for roast in roasts]
    crack_spread = max(cracks) - min(cracks)
    drops = [roast.drop_c for roast in roasts]
    drop_spread = max(drops) - min(drops)
    number, worst = max(enumerate(roasts, 1), key=lambda item: item[1].error_c)
    return [
        (f'First crack tapped in {tapped} of 3 roasts', tapped == 3),
        (f'First crack times differ by {_show(crack_spread, 15)} s (limit 15 s)', crack_spread <= 15 + _PRECISION),
        (f'Beans from 90 s to first crack, largest difference from plan {_show(worst.error_c, 3)} °C '
         f'in roast {number} at {worst.error_at_s:g} s (limit 3 °C)', worst.error_c <= 3 + _PRECISION),
        (f'Drop temperatures differ by {_show(drop_spread, 3)} °C (limit 3 °C)', drop_spread <= 3 + _PRECISION),
    ]


def _read(path: Path) -> dict[str, Any]:
    try:
        if not path.is_file():
            raise OSError
        with path.open('rb') as file:
            data = file.read(_MAX_PROFILE_BYTES + 1)
        if len(data) > _MAX_PROFILE_BYTES:
            raise PlanError(f'{path.name} is larger than 16 MiB.')
        # Native .alog files are the UTF-8 representation of a Python dictionary.
        profile: object = ast.literal_eval(data.decode('utf-8-sig'))
    except PlanError:
        raise
    except (OSError, ValueError, SyntaxError, RecursionError, OverflowError) as exc:
        raise PlanError(f'Could not read {path.name} as an Artisan profile.') from exc
    if not isinstance(profile, dict):
        raise PlanError(f'{path.name} must contain one Artisan profile.')
    return cast(dict[str, Any], profile)


def main() -> int:
    parser = argparse.ArgumentParser(description='Compare three consecutive roasts of one plan.')
    parser.add_argument('profiles', metavar='FILE.alog', type=Path, nargs=3)
    args = parser.parse_args()
    try:
        paths: list[Path] = args.profiles
        profiles = [_read(path) for path in paths]
        if len({path.resolve() for path in paths}) != 3:
            raise PlanError('Choose three different profile files.')
        checks = judge(profiles)
    except PlanError as exc:
        parser.error(str(exc))
    for label, ok in checks:
        print('Pass' if ok else 'Fail', label, sep='  ')
    passed = all(ok for _, ok in checks)
    print('The same roast' if passed else 'Not yet')
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
