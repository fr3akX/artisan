#
# ABOUT
# Local roast plans and tuning settings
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

import logging
import re
import secrets
import unicodedata
from pathlib import Path
from typing import Final, Protocol

from artisanlib.roastplan.follower import STRENGTH
from artisanlib.roastplan.plan import MAX_PLAN_BYTES, Plan, PlanError, dump_plan, parse_plan
from artisanlib.roastplan.tuning import STRONGEST_CORRECTION, TUNED_BAND, WEAKEST_CORRECTION, Response

_log = logging.getLogger(__name__)
_STRENGTH_KEY: Final = 'roastplan/strength'
_BAND_KEY: Final = 'roastplan/band'
_DEFAULT: Final = (STRENGTH, TUNED_BAND)


class _Settings(Protocol):
    """The two QSettings operations used by this store."""

    def value(self, key: str) -> object: ...
    def setValue(self, key: str, value: object) -> None: ...


class PlanStore:
    def __init__(self, folder: Path, settings: _Settings) -> None:
        self._directory = folder / 'roastplans'
        self._settings = settings

    def plans(self) -> list[tuple[Path, Plan]]:
        found: list[tuple[int, Path, Plan]] = []
        for path in self._directory.glob('*.json'):
            try:
                if not path.is_file() or path.is_symlink():
                    continue
                with path.open('rb') as stream:
                    data = stream.read(MAX_PLAN_BYTES + 1)
                if len(data) > MAX_PLAN_BYTES:
                    raise PlanError('The plan file is too large.')
                plan = parse_plan(data.decode('utf-8'))
                found.append((path.stat().st_mtime_ns, path, plan))
            except (OSError, UnicodeError, PlanError) as exc:
                _log.warning('Skipping roast plan %s: %s', path, exc)
        found.sort(key=lambda entry: entry[0], reverse=True)
        return [(path, plan) for _, path, plan in found]

    def save(self, plan: Plan) -> Path:
        data = dump_plan(plan).encode('utf-8')
        plain = unicodedata.normalize('NFKD', plan.name).encode('ascii', 'ignore').decode('ascii')
        stem = re.sub('[^a-zA-Z0-9]+', '-', plain).strip('-') or 'Plan'
        self._directory.mkdir(parents=True, exist_ok=True)
        while True:
            path = self._directory / f'{stem}-{secrets.token_hex(4)}.json'
            temporary = path.with_suffix('.tmp')
            try:
                stream = temporary.open('xb')
            except FileExistsError:
                continue
            try:
                with stream:
                    if path.exists() or path.is_symlink():
                        continue
                    stream.write(data)
                temporary.replace(path)
                return path
            finally:
                temporary.unlink(missing_ok=True)

    def tuned(self) -> tuple[float, int]:
        strength = self._settings.value(_STRENGTH_KEY)
        band = self._settings.value(_BAND_KEY)
        # Native and INI backends can return numbers or their text representations.
        if (not isinstance(strength, (str, int, float)) or isinstance(strength, bool)
                or not isinstance(band, (str, int)) or isinstance(band, bool)):
            return _DEFAULT
        try:
            gain, limit = float(strength), int(band)
        except (ValueError, OverflowError):
            return _DEFAULT
        if WEAKEST_CORRECTION <= gain <= STRONGEST_CORRECTION and 0 <= limit <= TUNED_BAND:
            return gain, limit
        return _DEFAULT

    def set_tuned(self, response: Response) -> None:
        self._settings.setValue(_STRENGTH_KEY, response.strength)
        self._settings.setValue(_BAND_KEY, response.band)
