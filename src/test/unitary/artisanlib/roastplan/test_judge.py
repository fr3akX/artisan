#
# ABOUT
# Checking the comparison of three completed planned roasts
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

import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

from artisanlib.roastplan.judge import judge
from artisanlib.roastplan.plan import PlanError, dump_plan

from .test_plan import a_plan


def profile(*, charge: int = 12, crack: int = 270, drop_c: float = 199, fahrenheit: bool = False,
            tapped: bool = True) -> dict[str, Any]:
    plan = a_plan()
    drop = charge + crack + plan.development_s
    times = [float(t) + 0.75 for t in range(drop + 5)]
    bt = [plan.bt_at(t - charge) for t in range(len(times))]
    bt[drop] = drop_c
    return {
        'mode': 'F' if fahrenheit else 'C',
        'timex': times, 'temp2': [c * 1.8 + 32 for c in bt] if fahrenheit else bt,
        'timeindex': [charge, 0, charge + crack, 0, 0, 0, drop, 0],
        'roastPlanRecord': {
            'version': 1, 'mode': 'ROAST', 'plan': json.loads(dump_plan(plan)),
            'crack': {'predicted_s': crack - 3 if tapped else crack, 'heard_s': crack if tapped else None},
        },
    }


def failures(one: dict[str, Any]) -> list[str]:
    return [label.lower() for label, ok in judge([profile(), one, profile()]) if not ok]


def test_three_good_roasts_at_the_limits() -> None:
    first = profile(charge=0, crack=260)
    first['temp2'][100] += 3
    last = profile(charge=45, crack=275, drop_c=202, fahrenheit=True)
    before = repr([first, last])
    checks = judge([first, profile(), last])
    assert len(checks) == 4
    assert all(ok for _, ok in checks)
    assert repr([first, last]) == before


def test_crack_sixteen_seconds_apart() -> None:
    (failed,) = failures(profile(crack=286))
    assert 'crack' in failed and '16' in failed


def test_predicted_crack_is_not_a_tap() -> None:
    (failed,) = failures(profile(tapped=False))
    assert 'tap' in failed


@pytest.mark.parametrize('when', [90, 100, 270])
@pytest.mark.parametrize('error', [-3.5, 3.5])
def test_three_and_a_half_degrees_off(when: int, error: float) -> None:
    roast = profile()
    roast['temp2'][12 + when] += error
    (failed,) = failures(roast)
    assert 'bean' in failed and '3.5' in failed and str(when) in failed


def test_drop_three_point_four_degrees_apart() -> None:
    (failed,) = failures(profile(fahrenheit=True, drop_c=195.6))
    assert 'drop' in failed and '3.4' in failed


def test_do_not_round_away_a_failure() -> None:
    (failed,) = failures(profile(drop_c=202.001))
    assert 'over 3' in failed


def test_outside_the_window_is_ignored() -> None:
    roast = profile()
    roast['temp2'][12 + 89] = -1
    roast['temp2'][12 + 271] = 220
    roast['temp2'][-1] = -1
    assert not failures(roast)


def test_use_the_tap_time_even_between_samples() -> None:
    roast = profile()
    roast['roastPlanRecord']['crack']['heard_s'] = 270.5
    roast['temp2'][12 + 271] = 200
    (failed,) = failures(roast)
    assert 'bean' in failed


def test_compare_at_the_start_between_samples() -> None:
    roast = profile()
    roast['timex'][12 + 90] += 0.25
    roast['temp2'][12 + 89] -= 20
    (failed,) = failures(roast)
    assert 'bean' in failed


def test_check_the_plan_between_readings() -> None:
    roast = profile()
    curve = roast['roastPlanRecord']['plan']['curve']
    curve.insert(11, [100.5, a_plan().bt_at(100.5) + 4])
    (failed,) = [label for label, ok in judge([roast] * 3) if not ok]
    assert 'bean' in failed.lower()


@pytest.mark.parametrize(('field', 'value'), [('name', 'Plan B'), ('band', 5), ('development_s', 60)])
def test_mixed_plans_are_refused(field: str, value: object) -> None:
    other = profile()
    other['roastPlanRecord']['plan'][field] = value
    with pytest.raises(PlanError, match='same plan'):
        judge([profile(), profile(), other])


@pytest.mark.parametrize('count', [0, 1, 2, 4])
def test_needs_three(count: int) -> None:
    with pytest.raises(PlanError, match='three'):
        judge([profile()] * count)


def test_copies_of_the_same_roast_do_not_count_twice() -> None:
    roast = profile()
    roast['roastUUID'] = '00000000-0000-4000-8000-000000000001'
    with pytest.raises(PlanError, match='different roasts'):
        judge([roast, profile(), dict(roast)])


def test_nothing_recorded_over_the_interval() -> None:
    roast = profile()
    roast['timex'] = [0, 60, 300, 360]
    roast['temp2'] = [189, 119, 199, 205]
    roast['timeindex'] = [0, 0, 2, 0, 0, 0, 3, 0]
    with pytest.raises(PlanError, match='readings'):
        judge([profile(), roast, profile()])


@pytest.mark.parametrize(('key', 'value'), [
    ('roastPlanRecord', None), ('roastPlanRecord', {'version': 2}), ('mode', 'K'),
    ('timeindex', [-1, 0, 1, 0, 0, 0, 123]), ('timeindex', [0, 0, 1, 0, 0, 0, 0]),
    ('timeindex', [0, 0, 1, 0, 0, 0, 9999]), ('timeindex', []), ('timex', []), ('temp2', []),
])
def test_unusable_profile(key: str, value: object) -> None:
    roast = profile()
    roast[key] = value
    with pytest.raises(PlanError):
        judge([profile(), roast, profile()])


@pytest.mark.parametrize('bad', [True, -1, 89.9, 342, float('nan'), '270'])
def test_invalid_tap(bad: object) -> None:
    roast = profile()
    roast['roastPlanRecord']['crack']['heard_s'] = bad
    with pytest.raises(PlanError, match='(?i)crack'):
        judge([profile(), roast, profile()])


@pytest.mark.parametrize(('key', 'index', 'value'), [
    ('timex', 120, 115), ('timex', 102, float('inf')),
    ('temp2', 123, float('nan')), ('temp2', 112, None), ('temp2', 112, -1), ('temp2', 354, -1),
    ('timeindex', 0, False),
])
def test_bad_readings_and_indices(key: str, index: int, value: object) -> None:
    roast = profile()
    roast[key][index] = value
    with pytest.raises(PlanError):
        judge([profile(), roast, profile()])


def run_judge(paths: list[Path]) -> subprocess.CompletedProcess[str]:
    # No site packages. The comparison must work without the GUI or a server.
    return subprocess.run(
        [sys.executable, '-S', '-m', 'artisanlib.roastplan.judge', *paths],
        capture_output=True, text=True, check=False, timeout=15,
    )


def test_standalone_command(tmp_path: Path) -> None:
    paths = [tmp_path / f'roast {i}.alog' for i in range(3)]
    for i, path in enumerate(paths):
        path.write_text(repr(profile(charge=10 * i)), encoding='utf-8')
    result = run_judge(paths)
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.splitlines()) == 5
    assert result.stdout.splitlines()[-1] == 'The same roast'
    repeated = run_judge([paths[0], paths[1], paths[0]])
    assert repeated.returncode == 2 and 'different' in repeated.stderr
    paths[1].write_text(repr(profile(tapped=False)), encoding='utf-8')
    result = run_judge(paths)
    assert result.returncode == 1
    assert result.stdout.splitlines()[-1] == 'Not yet'
    assert any('tap' in line and 'fail' in line.lower() for line in result.stdout.splitlines())
    paths[1].write_text(repr(profile()).replace('Plan A', 'Plan B'), encoding='utf-8')
    result = run_judge(paths)
    assert result.returncode == 2 and 'same plan' in result.stderr


@pytest.mark.parametrize('text', ['[1, 2, 3]', 'open("wrong")', '{', ''])
def test_unreadable_profile_is_reported_without_traceback(tmp_path: Path, text: str) -> None:
    bad = tmp_path / 'bad.alog'
    bad.write_text(text, encoding='utf-8')
    result = run_judge([bad] * 3)
    assert result.returncode == 2
    assert 'bad.alog' in result.stderr and 'Traceback' not in result.stderr
