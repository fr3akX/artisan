from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_PATH = REPOSITORY_ROOT / '.github' / 'workflows' / 'windows-installer.yml'


def _workflow() -> dict[str, Any]:
    return cast(
        dict[str, Any],
        yaml.load(WORKFLOW_PATH.read_text(encoding='utf-8'), Loader=yaml.BaseLoader),
    )


def test_windows_installer_workflow_runs_for_prs_and_on_demand_and_is_unsigned() -> None:
    workflow = _workflow()

    assert workflow['on'] == {'pull_request': {'branches': ['master']}, 'workflow_dispatch': ''}
    assert workflow['permissions'] == {'contents': 'read'}
    assert 'ARTISAN_KEY' not in workflow.get('env', {})

    job = workflow['jobs']['windows-installer']
    assert job['runs-on'] == 'windows-2022'
    assert job['timeout-minutes'] == '90'
    assert job['env']['BUILD_PYINSTALLER'] == 'True'
    assert job['env']['PYQT'] == '6'
    assert job['env']['PYUIC'] == 'pyuic6.exe'

    steps = job['steps']
    actions = {step['uses']: step for step in steps if 'uses' in step}
    assert 'actions/checkout@v6' in actions
    assert actions['actions/setup-python@v6']['with']['python-version'] == '3.14.6'
    artifact = actions['actions/upload-artifact@v4']['with']
    assert artifact['path'] == 'src/artisan-win*setup.exe'
    assert artifact['if-no-files-found'] == 'error'
    assert artifact['retention-days'] == '7'
    assert artifact['compression-level'] == '0'

    steps_by_name = {step['name']: step for step in steps}
    install = steps_by_name['Install Windows build dependencies']
    build = steps_by_name['Build Windows installer']
    signature = steps_by_name['Set build revision and empty signature']
    assert install['env'] == {'APPVEYOR': 'True'}
    assert build['env'] == {'APPVEYOR': 'True'}
    assert 'APPVEYOR' not in signature.get('env', {})
    assert 'generate_signature' in signature['run']
    assert 'build-win3-pi.bat' in build['run']


@pytest.mark.parametrize('event', ['pull_request', 'workflow_dispatch'])
def test_windows_installer_is_unsigned_without_a_key(event: str, tmp_path: Path) -> None:
    # Runs the workflow's own command: no event may ask for the signing key,
    # which only the official builds have.
    steps = _workflow()['jobs']['windows-installer']['steps']
    run = next(step['run'] for step in steps if 'generate_signature' in step.get('run', ''))
    command = next(line for line in run.splitlines() if 'generate_signature' in line)
    program, *arguments = shlex.split(command)
    assert program == 'python'

    source = REPOSITORY_ROOT / 'src'
    (tmp_path / 'artisanlib').mkdir()
    shutil.copy(source / 'generate_signature.py', tmp_path)
    init = tmp_path / 'artisanlib' / '__init__.py'
    shutil.copy(source / 'artisanlib' / '__init__.py', init)
    before = init.read_text(encoding='utf-8')

    env = {k: v for k, v in os.environ.items() if k not in {'APPVEYOR', 'ARTISAN_KEY'}}
    env.update(GITHUB_ACTIONS='true', GITHUB_EVENT_NAME=event)
    result = subprocess.run(
        [sys.executable, *arguments], cwd=tmp_path, env=env, capture_output=True, text=True, check=False
    )

    assert result.returncode == 0, result.stdout + result.stderr
    after = init.read_text(encoding='utf-8')
    assert re.findall(r'^__signature__ = (.*)$', after, re.MULTILINE) == ["''"]
    other_lines = [line for line in before.splitlines() if not line.startswith('__signature__')]
    assert [line for line in after.splitlines() if not line.startswith('__signature__')] == other_lines


def test_windows_pyinstaller_spec_uses_github_checkout_directory() -> None:
    spec = (REPOSITORY_ROOT / 'src' / 'artisan-win.spec').read_text(encoding='utf-8')

    github_condition = spec.index("if os.environ.get('GITHUB_ACTIONS')")
    appveyor_condition = spec.index("elif os.environ.get('APPVEYOR')")
    dynamic_source = spec.index('ARTISAN_SRC = os.getcwd()')
    assert github_condition < dynamic_source < appveyor_condition
