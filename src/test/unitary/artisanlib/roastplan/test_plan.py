#
# ABOUT
# Tests for roast plan files and limits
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

import json
from dataclasses import replace
from typing import Any

import pytest

from artisanlib.roastplan.plan import MAX_PLAN_BYTES, Move, Plan, PlanError, check_plan, dump_plan, parse_plan, value_at


def a_plan(**changes: Any) -> Plan:
    return replace(Plan(
        name='Plan A', coffee=None, bean_lot=None, green_g=200, source_roast=None,
        start_bt_c=189.0, start_et_c=243.3, warmup_target_c=190.0,
        curve=tuple((float(t), 109 + 80 * abs(t - 30) / (30 if t < 30 else 240)) for t in range(0, 271, 10))
              + ((270.5, 190.0),),
        power=(Move(0, 50), Move(10, 60), Move(115, 55), Move(180, 50),
               Move(200, 45), Move(220, 40), Move(235, 35)),
        air=(Move(0, 60), Move(14, 70), Move(190, 80)),
        crack_bt_c=190.0, crack_s=270.5, power_after=(Move(0, 0),), air_after=(),
        development_s=72, max_drop_bt_c=204.8, band=10,
    ), **changes)


def test_round_trip() -> None:
    plan = a_plan(name='Plan Ā', source_roast='123')
    text = dump_plan(plan)
    assert json.loads(text)['version'] == 1
    assert parse_plan(text) == plan
    assert plan.total_s == pytest.approx(342.5)


def test_values_between_moves() -> None:
    plan = a_plan()
    assert plan.power_at(9.9) == 50
    assert plan.power_at(10) == 60
    assert plan.air_at(500) == 80
    assert plan.bt_at(5) == pytest.approx((plan.curve[0][1] + plan.curve[1][1]) / 2)
    assert plan.bt_at(-5) == pytest.approx(plan.curve[0][1])
    assert plan.bt_at(500) == pytest.approx(plan.curve[-1][1])
    assert value_at((), 20, 42) == 42
    assert value_at((Move(3, 10),), 2, 42) == 42
    assert value_at((Move(3, 10), Move(3, 20)), 3, 42) == 20


_INVALID: list[tuple[str, object, str]] = [
    ('version', 2, 'version'), ('version', True, 'version'),
    ('name', '', 'name'), ('name', 'x' * 81, 'name'), ('name', 9, 'name'),
    ('coffee', 42, 'coffee'), ('bean_lot', [], 'bean lot'), ('source_roast', {}, 'source roast'),
    ('green_g', 0, 'weight'), ('green_g', 2001, 'weight'), ('green_g', True, 'weight'),
    ('start_bt_c', 99.9, 'bean'), ('start_bt_c', 300.1, 'bean'),
    ('start_et_c', 99.9, 'environment'), ('start_et_c', 300.1, 'environment'),
    ('warmup_target_c', 99.9, 'warm-up'), ('warmup_target_c', 300.1, 'warm-up'),
    ('curve', [], 'curve'), ('curve', [[1, 150]], 'curve'),
    ('curve', [[0, 150], [0, 150]], 'curve'), ('curve', [[0, 150], [11, 150]], 'curve'),
    ('curve', [[0, 150]], 'curve'), ('curve', [[0, 19.9]], 'curve'),
    ('curve', [[0, 300.1]], 'curve'), ('curve', [[0]], 'curve'),
    ('curve', [[0, 150], [float('nan'), 160]], 'curve'),
    ('power', [], 'power'), ('air', [], 'air'),
    ('power', [{'at_s': 1, 'value': 50}], 'power'), ('air', [{'at_s': 1, 'value': 50}], 'air'),
    ('power_after', [{'at_s': -1, 'value': 0}], 'power'),
    ('air_after', [{'at_s': 4, 'value': 20}, {'at_s': 3, 'value': 10}], 'air'),
    ('air_after', [{'at_s': 0, 'value': 50}] * 61, 'air'),
    ('power', [{'at_s': 0, 'value': -1}], 'power'), ('air', [{'at_s': 0, 'value': 101}], 'air'),
    ('power', [{'at_s': 0, 'value': 55.5}], 'power'), ('air', [{'at_s': 0, 'value': True}], 'air'),
    ('power_after', [{'at_s': float('inf'), 'value': 50}], 'power'),
    ('air_after', [{}], 'air'), ('power_after', None, 'power'),
    ('crack_bt_c', 149.9, 'crack'), ('crack_bt_c', 210.1, 'crack'),
    ('crack_s', 89.9, 'crack'), ('crack_s', 1500.1, 'crack'),
    ('development_s', 9, 'development'), ('development_s', 301, 'development'),
    ('development_s', 10.1, 'development'), ('max_drop_bt_c', 190.9, 'drop'),
    ('max_drop_bt_c', 214.5, 'drop'), ('band', -1, 'correction'), ('band', 11, 'correction'),
    ('band', 1.1, 'correction'), ('band', float('nan'), 'correction'),
    ('start_bt_c', float('inf'), 'bean'), ('start_et_c', '200', 'environment'),
]


@pytest.mark.parametrize(('field', 'value', 'words'), _INVALID)
def test_refuses(field: str, value: object, words: str) -> None:
    data = json.loads(dump_plan(a_plan()))
    data[field] = value
    with pytest.raises(PlanError, match=f'(?i){words}'):
        parse_plan(json.dumps(data))


@pytest.mark.parametrize(('field', 'value'), [
    ('name', 'x'), ('name', 'x' * 80), ('green_g', 1), ('green_g', 2000),
    ('start_bt_c', 100), ('start_bt_c', 300), ('start_et_c', 100), ('start_et_c', 300),
    ('warmup_target_c', 100), ('warmup_target_c', 300),
    ('curve', [[t, 20] for t in range(0, 281, 10)]), ('curve', [[t, 300] for t in range(0, 281, 10)]),
    ('crack_bt_c', 150), ('crack_s', 90), ('development_s', 10), ('development_s', 300),
    ('max_drop_bt_c', 191), ('max_drop_bt_c', 214), ('band', 0), ('band', 10),
])
def test_accepts_the_limits(field: str, value: object) -> None:
    data = json.loads(dump_plan(a_plan()))
    data[field] = value
    assert json.loads(dump_plan(parse_plan(json.dumps(data))))[field] == value


def test_accepts_the_latest_and_hottest_crack() -> None:
    curve = tuple((float(t), 150.0) for t in range(0, 1501, 10))
    check_plan(a_plan(curve=curve, crack_s=1500, crack_bt_c=210, max_drop_bt_c=211))


def test_limits_are_readable_numbers() -> None:
    crack = 190.3 - 1e-14
    with pytest.raises(PlanError, match=r'between 191\.3 and 214\.'):
        check_plan(a_plan(crack_bt_c=crack, max_drop_bt_c=190.0))


def test_refuses_bad_files() -> None:
    data = json.loads(dump_plan(a_plan()))
    del data['development_s']
    with pytest.raises(PlanError, match='(?i)development'):
        parse_plan(json.dumps(data))
    for text in ('broken', '[]', 'null', '[' * 2000, '1' * 5000):
        with pytest.raises(PlanError, match='(?i)plan'):
            parse_plan(text)
    with pytest.raises(PlanError, match='(?i)large'):
        parse_plan('ā' * (MAX_PLAN_BYTES // 2 + 1))


def test_unknown_fields_are_ignored() -> None:
    plan = a_plan()
    data = json.loads(dump_plan(plan))
    data['extra'] = 1
    assert parse_plan(json.dumps(data)) == plan


def test_checks_plans_made_in_memory() -> None:
    check_plan(a_plan(band=0, power=(Move(0, 100),) * 60, max_drop_bt_c=191))
    with pytest.raises(PlanError, match='(?i)curve'):
        check_plan(a_plan(curve=((0, 150), (11, 150))))
    with pytest.raises(PlanError, match='(?i)power'):
        check_plan(a_plan(power=(Move(0, 101),)))


def test_rejects_nonfinite_numbers_even_in_extensions() -> None:
    data = json.loads(dump_plan(a_plan()))
    data['extra'] = [float('-inf')]
    with pytest.raises(PlanError, match='number'):
        parse_plan(json.dumps(data))


def test_cannot_save_an_oversized_plan() -> None:
    with pytest.raises(PlanError, match='large'):
        dump_plan(a_plan(source_roast='a' * MAX_PLAN_BYTES))
