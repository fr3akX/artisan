#
# ABOUT
# Make and run roast plans and review the result of the two tuning batches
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

"""The choices before a planned roast and the result of two tuning batches."""

from __future__ import annotations

from collections import Counter
import hashlib
from itertools import pairwise
import json
import logging
from math import isfinite
from typing import TYPE_CHECKING, Final, cast, override

from PyQt6.QtCore import Qt, pyqtSlot
from PyQt6.QtGui import QKeyEvent, QStandardItemModel
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame, QLabel, QLineEdit,
    QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)

from artisanlib.roastplan.make import LONGEST_HOLE_S, SPARE_C, RecordedRoast, make_plan
from artisanlib.roastplan.plan import HARD_LIMIT_C, Plan, PlanError, dump_plan, point_at
from artisanlib.roastplan.session import Mode
from artisanlib.roastplan.tuning import LAST_S, Response, measure
from artisanlib.util import fromCtoFstrict, fromFtoCstrict

if TYPE_CHECKING:
    from collections.abc import Callable

    from PyQt6.QtCore import QSettings

    from artisanlib.roastplan.store import PlanStore

_log = logging.getLogger(__name__)
_MODES: Final = {
    Mode.ROAST: 'Roast',
    Mode.WATCH_ONLY: 'Only watch',
    Mode.TUNING_1: 'Tuning batch 1',
    Mode.TUNING_2: 'Tuning batch 2',
    Mode.TUNING_3: 'Tuning batch 3',
}


def _tr(text: str) -> str:
    return QApplication.translate('RoastPlan', text)


def _clock(t: float) -> str:
    minutes, seconds = divmod(round(t), 60)
    return f'{minutes}:{seconds:02d}'


def _label(text: str = '') -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _temperature(celsius: float, fahrenheit: bool) -> str:
    return f'{fromCtoFstrict(celsius):.1f} °F' if fahrenheit else f'{celsius:.1f} °C'


def _samples(roast: RecordedRoast) -> list[tuple[float, float]]:
    """Valid bean readings relative to CHARGE. Do not count the time spent cooling."""
    start, end = roast.charge, roast.drop
    if start is None or end is None or not 0 <= start < end < len(roast.times):
        return []
    return [(t - roast.times[start], bt)
            for t, bt in zip(roast.times[start:end + 1], roast.bt[start:end + 1], strict=False)
            if bt is not None and isfinite(bt)]


class TuningBatches:
    """Keep the first curve across restarts without copying plan or lot names into settings."""

    def __init__(self, settings: QSettings) -> None:
        self._settings = settings

    @staticmethod
    def _key(plan: Plan) -> str:
        # Even two plans with identical titles may have different power steps.
        return 'roastplan/tuning/' + hashlib.sha256(dump_plan(plan).encode('utf-8')).hexdigest()

    def _first(self, plan: Plan) -> list[float] | None:
        raw = self._settings.value(self._key(plan))
        if not isinstance(raw, str) or not raw.startswith('['):
            return None
        try:
            values = cast(list[object], json.loads(raw))
            if len(values) != LAST_S + 1:
                return None
            curve: list[float] = []
            for value in values:
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
                    return None
                curve.append(float(value))
            return curve
        except (ValueError, RecursionError, OverflowError):
            return None

    def ready(self, plan: Plan, mode: Mode) -> bool:
        if mode is Mode.TUNING_3:
            saved = self._settings.value(self._key(plan))
            return isinstance(saved, str) and saved == 'measured'
        if mode is Mode.TUNING_2:
            return self._first(plan) is not None
        return True

    def finish(self, plan: Plan, mode: Mode, roast: RecordedRoast) -> Response | None:
        samples = _samples(roast)
        if not samples or samples[-1][0] < LAST_S:
            raise PlanError(_tr('Both tuning batches must reach 3:50 after loading.'))
        if (not 0 <= samples[0][0] <= LONGEST_HOLE_S or any(not isfinite(t) for t, _ in samples)
                or any(b <= a or (a < LAST_S and b - a > LONGEST_HOLE_S) for (a, _), (b, _) in pairwise(samples))):
            raise PlanError(_tr('Check the times and missing bean readings in this tuning batch.'))
        # Artisan records at irregular intervals. The response model takes one value per second.
        curve = [point_at(samples, t) for t in range(LAST_S + 1)]
        key = self._key(plan)
        if mode is Mode.TUNING_1:
            self._settings.setValue(key, json.dumps(curve, allow_nan=False))
            return None
        first = self._first(plan)
        if mode is not Mode.TUNING_2 or first is None:
            raise PlanError(_tr('Run tuning batch 1 with this plan first.'))
        response = measure(first, curve)
        self._settings.setValue(key, 'measured')
        return response


class _PlanDialog(QDialog):
    def __init__(self, parent: QWidget | None, title: str, action: str) -> None:
        super().__init__(parent)
        self.setWindowTitle(_tr(title))
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(16)
        self.form = QFormLayout()
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.form.setHorizontalSpacing(20)
        self.form.setVerticalSpacing(12)
        layout.addLayout(self.form)
        self.details = _label()
        layout.addWidget(self.details)
        self.error = _label()
        self.error.setObjectName('planError')
        self.error.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.error.setStyleSheet('background: #ffedd5; color: #7c2d12; padding: 10px; border-radius: 4px;')
        self._errors = QScrollArea()
        self._errors.setFrameShape(QFrame.Shape.NoFrame)
        self._errors.setWidgetResizable(True)
        self._errors.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._errors.setWidget(self.error)
        self._errors.hide()
        layout.addWidget(self._errors)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        submit = buttons.addButton(_tr(action), QDialogButtonBox.ButtonRole.AcceptRole)
        assert submit is not None
        self.submit = submit
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.submit.setDefault(True)  # has no effect before the button is in the dialog

    def problem(self, text: str) -> None:
        self.error.setText(text)
        # A long list of alarm numbers must leave the buttons on screen.
        height = self.error.heightForWidth(self.minimumWidth() - 64)
        self.error.setMinimumHeight(height)
        self._errors.setFixedHeight(min(180, height))
        self._errors.show()
        scrollbar = self._errors.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.setValue(0)
        self.adjustSize()


class MakePlanDialog(_PlanDialog):
    def __init__(self, roast: RecordedRoast, target_c: float, store: PlanStore, parent: QWidget | None = None,
                 *, fahrenheit: bool = False) -> None:
        super().__init__(parent, 'Make plan from this roast', 'Save plan')
        self._roast = roast
        self._store = store
        self._fahrenheit = fahrenheit
        self.name = QLineEdit(roast.title)
        self.name.selectAll()
        self.warmup = self._degrees(target_c)
        self.development = QSpinBox()
        self.development.setRange(0, 3600)  # let make_plan explain out-of-range values
        self.development.setSuffix(_tr(' s'))
        self.maximum = self._degrees(0.0)
        self.form.addRow(_tr('Name'), self.name)
        self.form.addRow(_tr('Warm-up target'), self.warmup)
        self.form.addRow(_tr('Development time'), self.development)
        self.form.addRow(_tr('Maximum drop temperature'), self.maximum)
        self.name.setFocus()  # or Qt gives it to Cancel, and Enter cancels
        self._prefill()

    def _degrees(self, celsius: float) -> QDoubleSpinBox:
        box = QDoubleSpinBox()
        box.setDecimals(1)
        box.setRange(0.0, 999.0)
        box.setSuffix(' °F' if self._fahrenheit else ' °C')
        box.setValue(fromCtoFstrict(celsius) if self._fahrenheit else celsius)
        return box

    def _celsius(self, box: QDoubleSpinBox) -> float:
        return round(fromFtoCstrict(box.value()), 1) if self._fahrenheit else box.value()

    def _prefill(self) -> None:
        roast = self._roast
        charge, crack, drop = roast.charge, roast.crack, roast.drop
        if (charge is None or crack is None or drop is None or not 0 <= charge < crack < drop < len(roast.times)
                or not all(isfinite(t) for t in roast.times)):
            # Use the same explanation as the plan builder, including all missing marks.
            try:
                self._build()
            except PlanError as error:
                self.problem(_tr(str(error)))
            return
        first = roast.times[crack] - roast.times[charge]
        total = roast.times[drop] - roast.times[charge]
        self.development.setValue(round(total - first))
        points = _samples(roast)
        if not points:
            self.problem(_tr('The bean temperature readings are missing.'))
            return
        crack_bt, drop_bt = point_at(points, first), point_at(points, total)
        maximum = round(min(drop_bt + SPARE_C, HARD_LIMIT_C - 1), 1)
        self.maximum.setValue(fromCtoFstrict(maximum) if self._fahrenheit else maximum)
        self.details.setText(_tr('First crack  {0}  ·  {1}\nDrop  {2}  ·  {3}').format(
            _clock(first), _temperature(crack_bt, self._fahrenheit), _clock(total), _temperature(drop_bt, self._fahrenheit)))

    def _build(self) -> Plan:
        return make_plan(self._roast, name=self.name.text().strip(), warmup_target_c=self._celsius(self.warmup),
                         development_s=self.development.value(), max_drop_bt_c=self._celsius(self.maximum))

    @override
    @pyqtSlot()
    def accept(self) -> None:
        try:
            self._store.save(self._build())
        except PlanError as error:
            self.problem(_tr(str(error)))
        except OSError:
            _log.exception('Could not save roast plan')
            self.problem(_tr('Could not save the plan. Check the data folder and try again.'))
        else:
            super().accept()


class RoastWithPlanDialog(_PlanDialog):
    def __init__(self, store: PlanStore, batches: TuningBatches, start: Callable[[Plan, Mode], list[str]],
                 parent: QWidget | None = None, *, fahrenheit: bool = False) -> None:
        super().__init__(parent, 'Roast with plan', 'Start')
        self.plan: Plan | None = None
        self.mode: Mode | None = None
        self._start = start
        self._batches = batches
        self._fahrenheit = fahrenheit
        self._choices = store.plans()
        self.plans = QComboBox()
        self.plans.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        names = Counter(plan.name for _, plan in self._choices)
        for path, plan in self._choices:
            self.plans.addItem(plan.name if names[plan.name] == 1 else f'{plan.name} · {path.stem[-8:]}')
        self.modes = QComboBox()
        self.modes.addItems([_tr(label) for label in _MODES.values()])
        self.form.addRow(_tr('Plan'), self.plans)
        self.form.addRow(_tr('Mode'), self.modes)
        self.plans.setFocus()
        self.plans.currentIndexChanged.connect(self._selection)
        self.modes.currentIndexChanged.connect(self._explain)
        self._selection()

    def _selected(self) -> Plan | None:
        row = self.plans.currentIndex()
        return self._choices[row][1] if 0 <= row < len(self._choices) else None

    @pyqtSlot()
    def _selection(self) -> None:
        plan = self._selected()
        self._errors.hide()
        self.submit.setEnabled(plan is not None)
        self.modes.setEnabled(plan is not None)
        if plan is None:
            self.details.setText(_tr('No saved plans. Open a finished roast and choose “Make plan from this roast…”.'))
            return
        model = self.modes.model()
        assert isinstance(model, QStandardItemModel)
        for index, mode in enumerate(_MODES):
            item = model.item(index)
            if item is not None:
                item.setEnabled(self._batches.ready(plan, mode))
        # Never turn an unavailable tuning choice silently into a normal roast.
        self._explain()

    @pyqtSlot()
    def _explain(self) -> None:
        plan = self._selected()
        if plan is None:
            return
        self._errors.hide()
        mode = tuple(_MODES)[self.modes.currentIndex()]
        ready = self._batches.ready(plan, mode)
        self.submit.setEnabled(ready)
        if not ready:
            note = _tr('Choose another mode. Complete the earlier tuning batches with this plan first.')
        elif mode is Mode.WATCH_ONLY:
            note = _tr('You roast by hand. The plan watches and sends no commands.')
        elif mode is Mode.TUNING_1:
            note = _tr('Power goes up 10 points, then down 10. Run batch 2 with this same plan.')
        elif mode is Mode.TUNING_2:
            note = _tr('Power goes down 10 points, then up 10. The two batches will be compared after DROP.')
        elif mode is Mode.TUNING_3:
            note = _tr('Check how this plan roasts with the current corrections.')
        else:
            note = _tr('Start switches on warm-up. Stay at the roaster.')
        self.details.setText(_tr('{0} g  ·  Warm-up {1}  ·  Development {2} s\nMaximum drop {3}').format(
            plan.green_g, _temperature(plan.warmup_target_c, self._fahrenheit),
            plan.development_s, _temperature(plan.max_drop_bt_c, self._fahrenheit)) + '\n\n' + note)

    @override
    @pyqtSlot()
    def accept(self) -> None:
        plan = self._selected()
        if plan is None or self.modes.currentIndex() < 0:
            return
        mode = tuple(_MODES)[self.modes.currentIndex()]
        if not self._batches.ready(plan, mode):
            self._selection()
            return
        self.submit.setEnabled(False)
        try:
            problems = self._start(plan, mode)
        except Exception:  # pylint: disable=broad-except
            _log.exception('Could not open the roast plan controls')
            problems = [_tr('Could not start the plan. Check the roaster.')]
        if problems:
            self.problem('\n'.join(problems))
            self.submit.setEnabled(True)
            return
        self.plan, self.mode = plan, mode
        super().accept()


class TuningResultDialog(QDialog):
    """Shown after DROP. Accept changes future roasts, Keep leaves the settings alone."""

    def __init__(self, response: Response, store: PlanStore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(_tr('Tuning result'))
        self.setMinimumWidth(430)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(16)
        buttons = QDialogButtonBox()
        if response.usable:
            layout.addWidget(_label(_tr(
                '10 points more power make the beans {0:.1f} °C hotter after a minute. '
                'Half of the change takes {1} seconds.').format(10 * response.effect60, response.seconds)))
            layout.addWidget(_label(_tr('Proposed strength {0:.2f} instead of {1:.2f}. '
                                        'Corrections up to {2} points.').format(
                response.strength, store.tuned()[0], response.band)))
            buttons.addButton(_tr('Accept'), QDialogButtonBox.ButtonRole.AcceptRole)
            buttons.addButton(_tr('Keep'), QDialogButtonBox.ButtonRole.RejectRole)
            self.accepted.connect(lambda: store.set_tuned(response))
            for button in buttons.buttons():
                button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)  # or Qt gives the focus to a button
            self.setFocus()
        else:
            store.set_tuned(response)
            layout.addWidget(_label(_tr('The two batches did not give a clear answer. Corrections are now limited '
                                        'to {0} points.').format(response.band)))
            buttons.addButton(QDialogButtonBox.StandardButton.Close)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @override
    def keyPressEvent(self, a0: QKeyEvent | None) -> None:
        # It opens at DROP. A key meant for Artisan must not answer and lose two batches of measuring.
        if a0 is not None:
            a0.ignore()
