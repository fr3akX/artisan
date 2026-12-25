#
# ABOUT
# Plan files and tuning settings in temporary storage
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

import os
import re
from pathlib import Path
from unittest.mock import patch

import pytest
from PyQt6.QtCore import QSettings

from artisanlib.roastplan.plan import MAX_PLAN_BYTES
from artisanlib.roastplan.store import PlanStore
from artisanlib.roastplan.tuning import Response

from .test_plan import a_plan


def settings(folder: Path) -> QSettings:
    return QSettings(str(folder / 'test.ini'), QSettings.Format.IniFormat)


def test_save_and_read(tmp_path: Path) -> None:
    store = PlanStore(tmp_path, settings(tmp_path))
    assert store.plans() == []
    plan = a_plan(name='../../Plān A?')
    path = store.save(plan)
    assert path.parent == tmp_path / 'roastplans'
    assert re.fullmatch(r'Plan-A-[0-9a-f]{8}\.json', path.name)
    assert store.plans() == [(path, plan)]


def test_newest_first_even_with_the_same_name(tmp_path: Path) -> None:
    store = PlanStore(tmp_path, settings(tmp_path))
    older, newer = a_plan(), a_plan(band=0)
    old = store.save(older)
    new = store.save(newer)
    os.utime(old, (10, 10))
    os.utime(new, (20, 20))
    assert old != new
    assert store.plans() == [(new, newer), (old, older)]


@pytest.mark.parametrize('bad', [b'broken', b'\xff', b' ' * (MAX_PLAN_BYTES + 1)], ids=['json', 'utf8', 'size'])
def test_bad_files_are_logged_and_skipped(tmp_path: Path, caplog: pytest.LogCaptureFixture, bad: bytes) -> None:
    store = PlanStore(tmp_path, settings(tmp_path))
    plan = a_plan()
    path = store.save(plan)
    (path.parent / 'broken.json').write_bytes(bad)
    assert store.plans() == [(path, plan)]
    assert 'broken.json' in caplog.text


def test_failed_rename_leaves_old_plan(tmp_path: Path) -> None:
    store = PlanStore(tmp_path, settings(tmp_path))
    old = store.save(a_plan())
    with patch.object(Path, 'replace', side_effect=OSError('Interrupted')), pytest.raises(OSError):
        store.save(a_plan(band=0))
    assert list(old.parent.iterdir()) == [old]
    assert store.plans() == [(old, a_plan())]


def test_tuned(tmp_path: Path) -> None:
    config = settings(tmp_path)
    store = PlanStore(tmp_path, config)
    assert store.tuned() == (1.5, 10)
    store.set_tuned(Response(0.2, 42, True, 1.25, 10))
    config.sync()
    assert PlanStore(tmp_path, settings(tmp_path)).tuned() == (1.25, 10)
    store.set_tuned(Response(0, 42, False, 1.5, 5))
    assert store.tuned() == (1.5, 5)


@pytest.mark.parametrize(('strength', 'band'), [
    ('invalid', 5), (True, 5), (4.1, 5), (0.4, 5), ('nan', 5), ('inf', 5),
    (2, 'invalid'), (2, 11), (2, -1), (2, 1.5), (2, False), (2, None),
])
def test_bad_settings_use_defaults(tmp_path: Path, strength: object, band: object) -> None:
    config = settings(tmp_path)
    config.setValue('roastplan/strength', strength)
    config.setValue('roastplan/band', band)
    assert PlanStore(tmp_path, config).tuned() == (1.5, 10)


def test_accepts_settings_read_as_text(tmp_path: Path) -> None:
    config = settings(tmp_path)
    config.setValue('roastplan/strength', '2.5')
    config.setValue('roastplan/band', '5')
    assert PlanStore(tmp_path, config).tuned() == (2.5, 5)


def test_suffix_collision_does_not_replace_a_plan(tmp_path: Path) -> None:
    store = PlanStore(tmp_path, settings(tmp_path))
    with patch('secrets.token_hex', side_effect=['00000001', '00000001', '00000002']):
        old = store.save(a_plan())
        new = store.save(a_plan(band=0))
    assert old != new
    assert dict(store.plans()) == {old: a_plan(), new: a_plan(band=0)}
