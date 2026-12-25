#
# ABOUT
# Making and choosing roast plans and measuring two tuning batches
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

from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import Mock

from PyQt6.QtCore import QEvent, QSettings, Qt
from PyQt6.QtGui import QAction, QStandardItemModel
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QMainWindow, QMessageBox, QPushButton, QScrollArea, QWidget
import pytest

# Import before creating any widgets. The module owns the process's QApplication.
from artisanlib.main import ApplicationWindow, UI_MODE
from artisanlib.roastplan.artisan import recorded_roast, spoils_tuning
from artisanlib.roastplan.dialogs import MakePlanDialog, RoastWithPlanDialog, TuningBatches, TuningResultDialog
from artisanlib.roastplan.follower import Follower
from artisanlib.roastplan.panel import PlanPanel
from artisanlib.roastplan.plan import PlanError
from artisanlib.roastplan.session import Mode, State
from artisanlib.roastplan.store import PlanStore
from artisanlib.roastplan.tuning import STEPS_1, STEPS_2, Response
from artisanlib.roastserver.inventory_store import InventoryRoastState
from artisanlib.santoker_controls import POWER

from .pretend import PretendRoaster, base_plan, roast
from .test_artisan import shows_a_finished_roast, window

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from artisanlib.roastplan.make import RecordedRoast


@pytest.fixture
def settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / 'test.ini'), QSettings.Format.IniFormat)


@pytest.fixture
def store(tmp_path: Path, settings: QSettings) -> PlanStore:
    return PlanStore(tmp_path, settings)


def _click(dialog: QDialog, text: str) -> None:
    next(b for b in dialog.findChildren(QPushButton) if b.text().replace('&', '') == text).click()
    QApplication.processEvents()


def _press(widget: QWidget, key: Qt.Key) -> None:
    cast(Any, QTest.keyClick)(widget, key)  # the stubs only know QWindow
    QApplication.processEvents()


def _words(dialog: QDialog) -> str:
    return ' '.join(label.text() for label in dialog.findChildren(QLabel) if label.isVisible())


def _roast() -> RecordedRoast:
    return recorded_roast(shows_a_finished_roast(window()))


def test_bad_development_stays_open_then_saves_the_edits(store: PlanStore) -> None:
    source = _roast()
    dialog = MakePlanDialog(source, 198.0, store)
    dialog.show()
    assert dialog.name.text() == source.title
    assert dialog.warmup.value() == 198.0
    assert dialog.development.value() == base_plan().development_s
    assert dialog.maximum.value() == pytest.approx(base_plan().max_drop_bt_c)
    assert 'First crack' in _words(dialog) and 'Drop' in _words(dialog)
    dialog.name.setText('Plan B')
    dialog.development.setValue(9)
    _click(dialog, 'Save plan')
    assert dialog.isVisible() and 'development time' in _words(dialog)
    assert dialog.name.text() == 'Plan B' and store.plans() == []
    dialog.development.setValue(67)
    dialog.warmup.setValue(201.5)
    dialog.maximum.setValue(205.5)
    _click(dialog, 'Save plan')
    assert dialog.result() == QDialog.DialogCode.Accepted
    (_, saved), = store.plans()
    assert (saved.name, saved.warmup_target_c, saved.development_s, saved.max_drop_bt_c) == (
        'Plan B', 201.5, 67, 205.5)


def test_make_plan_in_fahrenheit(store: PlanStore) -> None:
    dialog = MakePlanDialog(_roast(), 200.0, store, fahrenheit=True)
    dialog.show()
    assert dialog.warmup.value() == 392.0
    assert '°F' in dialog.maximum.suffix() and '°F' in _words(dialog)
    dialog.maximum.setValue(401.0)
    _click(dialog, 'Save plan')
    (_, plan), = store.plans()
    assert (plan.warmup_target_c, plan.max_drop_bt_c) == pytest.approx((200.0, 205.0))


def test_missing_marks_and_save_failure_are_visible(store: PlanStore, monkeypatch: pytest.MonkeyPatch) -> None:
    dialog = MakePlanDialog(replace(_roast(), charge=None, crack=None), 199.0, store)
    dialog.show()
    _click(dialog, 'Save plan')
    assert 'CHARGE, FC START' in _words(dialog)
    dialog.reject()

    monkeypatch.setattr(store, 'save', Mock(side_effect=OSError('read only')))
    dialog = MakePlanDialog(_roast(), 199.0, store)
    dialog.show()
    _click(dialog, 'Save plan')
    assert dialog.isVisible() and 'save' in _words(dialog).lower()
    dialog.reject()


def test_enter_does_what_the_dialog_is_for(store: PlanStore, settings: QSettings) -> None:
    create = MakePlanDialog(_roast(), 199.0, store)
    create.show()
    QApplication.processEvents()  # the focus is given once the window is active
    focused = create.focusWidget()
    assert focused is create.name and create.submit.isDefault()
    _press(focused, Qt.Key.Key_Return)
    assert create.result() == QDialog.DialogCode.Accepted
    assert len(store.plans()) == 1

    start = Mock(return_value=[])
    choose = RoastWithPlanDialog(store, TuningBatches(settings), start)
    choose.show()
    QApplication.processEvents()
    focused = choose.focusWidget()
    assert focused is choose.plans and choose.submit.isDefault()
    _press(focused, Qt.Key.Key_Return)
    start.assert_called_once_with(store.plans()[0][1], Mode.ROAST)


def test_no_plans_gives_the_next_step(store: PlanStore, settings: QSettings) -> None:
    start = Mock()
    dialog = RoastWithPlanDialog(store, TuningBatches(settings), start)
    dialog.show()
    assert 'Make plan from this roast' in _words(dialog)
    dialog.accept()
    assert dialog.isVisible()
    start.assert_not_called()
    dialog.reject()


def test_start_problems_stay_in_the_dialog(store: PlanStore, settings: QSettings) -> None:
    plan = base_plan()
    store.save(plan)
    start = Mock(side_effect=[['First problem.', 'Second problem.'], []])
    dialog = RoastWithPlanDialog(store, TuningBatches(settings), start)
    dialog.show()
    assert '200 g' in _words(dialog)
    assert [dialog.modes.itemText(i) for i in range(5)] == [
        'Roast', 'Only watch', 'Tuning batch 1', 'Tuning batch 2', 'Tuning batch 3']
    _click(dialog, 'Start')
    assert dialog.isVisible()
    assert 'First problem.' in _words(dialog) and 'Second problem.' in _words(dialog)
    start.assert_called_once_with(plan, Mode.ROAST)
    dialog.modes.setCurrentIndex(1)
    _click(dialog, 'Start')
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert (dialog.plan, dialog.mode) == (plan, Mode.WATCH_ONLY)
    start.assert_called_with(plan, Mode.WATCH_ONLY)


def test_all_start_problems_fit_even_with_many_alarms(store: PlanStore, settings: QSettings) -> None:
    store.save(base_plan())
    problems = [f'Alarm {i} would act on the roast by itself. Switch it off.' for i in range(1, 60)]
    dialog = RoastWithPlanDialog(store, TuningBatches(settings), Mock(return_value=problems))
    dialog.show()
    _click(dialog, 'Start')
    assert 'Alarm 59' in _words(dialog)
    scroll = dialog.findChild(QScrollArea)
    assert scroll is not None
    bar = scroll.verticalScrollBar()
    assert bar is not None and bar.maximum() > 0
    assert dialog.height() < 600
    dialog.reject()


def _batch(mode: Mode) -> RecordedRoast:
    plan = base_plan()
    steps = STEPS_1 if mode is Mode.TUNING_1 else STEPS_2
    run = roast(plan, PretendRoaster(), Follower(plan, steps=steps, corrections=False))
    return replace(_roast(), times=tuple(float(i) for i in range(len(run.bt) + 2)),
                   bt=(None, None, *run.bt), charge=2, drop=run.drop_s + 2, crack=run.crack_s + 2)


def _enabled(dialog: RoastWithPlanDialog, index: int) -> bool:
    model = dialog.modes.model()
    assert isinstance(model, QStandardItemModel)
    item = model.item(index)
    assert item is not None
    return item.isEnabled()


def test_third_batch_needs_two_measurements_of_the_same_plan(store: PlanStore, settings: QSettings) -> None:
    plan = base_plan()
    store.save(plan)
    batches = TuningBatches(settings)
    start = Mock(return_value=[])
    dialog = RoastWithPlanDialog(store, batches, start)
    dialog.show()
    assert not _enabled(dialog, 4)
    dialog.modes.setCurrentIndex(4)
    dialog.accept()
    start.assert_not_called()
    dialog.reject()

    one = _batch(Mode.TUNING_1)
    two = _batch(Mode.TUNING_2)
    assert batches.finish(plan, Mode.TUNING_1, one) is None
    after_restart = TuningBatches(settings)
    assert not after_restart.ready(plan, Mode.TUNING_3)
    other = replace(plan, development_s=plan.development_s + 1)
    with pytest.raises(PlanError, match='batch 1'):
        after_restart.finish(other, Mode.TUNING_2, two)
    response = after_restart.finish(plan, Mode.TUNING_2, two)
    assert response is not None and response.usable
    assert response.effect60 == pytest.approx(0.168, rel=0.15)
    assert after_restart.ready(plan, Mode.TUNING_3)
    assert not after_restart.ready(other, Mode.TUNING_3)
    dialog = RoastWithPlanDialog(store, TuningBatches(settings), start)
    dialog.show()
    assert _enabled(dialog, 4)
    dialog.modes.setCurrentIndex(4)
    _click(dialog, 'Start')
    start.assert_called_once_with(plan, Mode.TUNING_3)
    batches.finish(plan, Mode.TUNING_1, one)
    assert not batches.ready(plan, Mode.TUNING_3)


def test_short_and_incomplete_batches_cannot_tune(settings: QSettings) -> None:
    plan = base_plan()
    batches = TuningBatches(settings)
    one = _batch(Mode.TUNING_1)
    for bad in (replace(one, drop=200), replace(one, bt=(*one.bt[:100], *(None,) * 8, *one.bt[108:]))):
        with pytest.raises(PlanError):
            batches.finish(plan, Mode.TUNING_1, bad)
        assert not batches.ready(plan, Mode.TUNING_3)


def test_changing_plan_rechecks_the_tuning_choice(store: PlanStore, settings: QSettings) -> None:
    plan = base_plan()
    other = replace(plan, green_g=220)
    store.save(other)
    store.save(plan)
    batches = TuningBatches(settings)
    batches.finish(plan, Mode.TUNING_1, _batch(Mode.TUNING_1))
    batches.finish(plan, Mode.TUNING_2, _batch(Mode.TUNING_2))
    start = Mock(return_value=[])
    dialog = RoastWithPlanDialog(store, batches, start)
    dialog.show()
    assert dialog.plans.itemText(0) != dialog.plans.itemText(1)
    selected = next(i for i, (_, saved) in enumerate(store.plans()) if saved == plan)
    dialog.plans.setCurrentIndex(selected)
    assert _enabled(dialog, 4)
    dialog.modes.setCurrentIndex(4)
    dialog.plans.setCurrentIndex(1 - selected)
    assert not _enabled(dialog, 4)
    assert '220 g' in _words(dialog)
    dialog.accept()
    start.assert_not_called()
    dialog.reject()


@pytest.mark.parametrize('button', ['Accept', 'Keep'])
def test_tuning_result_explains_the_choice_and_waits_for_acceptance(store: PlanStore, button: str) -> None:
    dialog = TuningResultDialog(Response(0.17, 40, True, 1.47, 10), store)
    dialog.show()
    assert '10 points more power make the beans 1.7 °C hotter after a minute' in _words(dialog)
    assert '1.47' in _words(dialog)
    assert store.tuned() == (1.5, 10)
    _click(dialog, button)
    assert not dialog.isVisible()
    assert store.tuned() == ((1.47, 10) if button == 'Accept' else (1.5, 10))


@pytest.mark.parametrize('key', [Qt.Key.Key_Return, Qt.Key.Key_Space, Qt.Key.Key_Escape])
def test_a_key_meant_for_artisan_does_not_answer_the_tuning_result(store: PlanStore, key: Qt.Key) -> None:
    # It opens at DROP, when Artisan's own keys mark the end of cooling.
    dialog = TuningResultDialog(Response(0.17, 40, True, 1.47, 10), store)
    dialog.show()
    QApplication.processEvents()
    _press(dialog.focusWidget() or dialog, key)
    assert dialog.isVisible()
    assert store.tuned() == (1.5, 10)
    dialog.close()


def test_inconclusive_tuning_limits_corrections(store: PlanStore) -> None:
    dialog = TuningResultDialog(Response(0, 40, False, 1.5, 5), store)
    dialog.show()
    assert '5 points' in _words(dialog)
    assert store.tuned() == (1.5, 5)
    dialog.close()


@pytest.fixture
def artisan(tmp_path: Path, settings: QSettings, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    # Keep the real window, menu, session, store and panel. Replace the X3,
    # recorder and speaker so that the test cannot start a real device.
    aw = cast(Any, ApplicationWindow.__new__(ApplicationWindow))
    QMainWindow.__init__(aw)
    fields = cast(dict[str, Any], vars(shows_a_finished_roast(window())))
    for key, value in fields.items():
        setattr(aw, key, value)
    aw.app = Mock(artisanviewerMode=False)
    aw.roastPlanActions = None
    aw.qmc.statssummary = False
    aw.qmc.santokerWarmupTargetC = None
    aw.qmc.ToggleMonitor = lambda: setattr(aw.qmc, 'flagon', True)
    for name in ('editGraphAction', 'backgroundAction', 'flavorAction', 'switchAction', 'switchETBTAction'):
        setattr(aw, name, QAction(name, aw))
    aw.RoastMenu = aw.create_roast_menu(UI_MODE.PRODUCTION)
    aw.menuBar().addMenu(aw.RoastMenu)
    aw.speaker = Mock(available=True)
    monkeypatch.setattr('artisanlib.roastplan.artisan.Voice', Mock(return_value=aw.speaker))
    monkeypatch.setattr('artisanlib.roastplan.artisan.QSettings', lambda: settings)
    aw.startRoastPlan(tmp_path)
    aw.show()
    yield aw
    aw.roastPlanSession.stop()
    aw.hide()
    aw.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.mark.parametrize('saved_target', [None, 202.0])
def test_make_start_and_stop_with_the_menu_alone(artisan: Any, saved_target: float | None) -> None:
    aw = artisan
    aw.qmc.santokerWarmupTargetC = saved_target
    make, start, stop = aw.RoastMenu.actions()[-3:]
    make.trigger()
    create = aw.findChild(MakePlanDialog)
    assert create.isVisible()
    target = saved_target if saved_target is not None else aw.santokerWarmupController.desired_temp_c
    assert create.warmup.value() == target
    create.name.setText('Plan A')
    _click(create, 'Save plan')
    assert len(aw.roastPlanStore.plans()) == 1
    start.trigger()
    dialog = aw.findChild(RoastWithPlanDialog)
    assert dialog.isVisible() and dialog.plans.currentText() == 'Plan A'
    _click(dialog, 'Start')
    before_stop = aw.roastPlanSession.state
    assert before_stop is State.WARMING
    aw.setSantokerWarmupTarget.assert_called_once_with(target)
    aw.setSantokerWarmup.assert_called_once_with(True)
    aw.speaker.start.assert_called_once_with()
    aw.roastPlanSession.say.emit('Wait', True)
    aw.speaker.say.assert_called_once_with('Wait', True)
    panel = aw.findChild(PlanPanel)
    assert panel.isVisible() and stop.isEnabled() and not start.isEnabled()
    stop.trigger()
    assert aw.roastPlanSession.state is State.IDLE
    assert start.isEnabled() and not stop.isEnabled()
    aw.setSantokerWarmup.assert_called_with(False)
    start.trigger()
    assert not panel.isVisible()  # the previous panel must not cover the new dialog
    dialog = next(d for d in aw.findChildren(RoastWithPlanDialog) if d.isVisible())
    dialog.modes.setCurrentIndex(1)  # Only watch
    _click(dialog, 'Start')
    assert aw.roastPlanSession.active
    panel.stopPressed.emit()
    assert not aw.roastPlanSession.active
    assert aw.setSantokerWarmup.call_count == 2  # no warm-up in Only watch
    assert aw.speaker.start.call_count == 2
    aw.santokerSendMessage.assert_not_called()


def test_startup_prompt_cannot_block_a_plan_that_already_started(
        artisan: Any, settings: QSettings, monkeypatch: pytest.MonkeyPatch) -> None:
    # On a fresh installation the startup timer fires two seconds after the
    # window opens. Warm-up may already be on, with Stop plan on the panel.
    prompt = Mock(return_value=QMessageBox.StandardButton.Cancel)
    monkeypatch.setattr(QMessageBox, 'exec', prompt)
    monkeypatch.setattr('artisanlib.main.QSettings', Mock(return_value=settings, Status=QSettings.Status))
    artisan.resetDonateCounter = Mock()
    assert artisan.roastPlanSession.start(base_plan(), Mode.ROAST) == []
    artisan.donate()
    prompt.assert_not_called()
    artisan.resetDonateCounter.assert_not_called()
    artisan.roastPlanSession.stop()
    artisan.donate()
    prompt.assert_called_once_with()


@pytest.mark.parametrize('closing', [False, True])
def test_an_inventory_conflict_waits_for_the_end_of_the_plan(
        artisan: Any, monkeypatch: pytest.MonkeyPatch, closing: bool) -> None:
    later: list[Callable[[], None]] = []
    box = Mock()

    def postpone(_ms: int, slot: Callable[[], None]) -> None:
        later.append(slot)

    monkeypatch.setattr('artisanlib.main.QTimer.singleShot', postpone)
    monkeypatch.setattr('artisanlib.main.QMessageBox', box)
    conflict = Mock(spec=InventoryRoastState, conflict_id='c', lot_name='lot')
    conflict.balance.available_grams = 0
    assert artisan.roastPlanSession.start(base_plan(), Mode.ROAST) == []
    artisan.showInventoryConflict(conflict)
    later.pop()()
    box.assert_not_called()
    artisan.roastPlanSession.stop()
    artisan.roastserver_inventory_presentation_cleaned_up = closing
    later.pop()()
    if closing:
        box.assert_not_called()
    else:
        box.return_value.exec.assert_called_once_with()
    assert not later


def test_the_panel_shows_that_a_drop_was_taken_back(artisan: Any) -> None:
    aw = artisan
    assert aw.roastPlanSession.start(base_plan(), Mode.ROAST) == []
    aw.qmc.flagstart = True
    aw.qmc.timex, aw.qmc.temp1, aw.qmc.temp2 = [0.0, 1.0, 2.0], [240.0] * 3, [190.0] * 3
    aw.qmc.timeindex = [1, 0, 0, 0, 0, 0, 0, 0]
    aw.roastPlanSession.sampled()
    aw.qmc.timeindex[6] = 2
    aw.roastPlanSession.sampled()
    panel = aw.findChild(PlanPanel)
    assert 'Roast complete' in [label.text() for label in panel.findChildren(QLabel)]
    aw.qmc.timeindex[6] = 0
    aw.roastPlanSession.sampled()
    assert any('plan has ended' in label.text() for label in panel.findChildren(QLabel) if label.isVisible())


def test_direct_session_starts_also_get_the_panel_and_voice(artisan: Any) -> None:
    aw = artisan
    aw.speaker.start.assert_not_called()
    assert aw.roastPlanSession.start(base_plan(), Mode.ROAST) == []
    assert aw.findChild(PlanPanel).isVisible()
    aw.speaker.start.assert_called_once_with()
    aw.RoastMenu.actions()[-1].trigger()
    assert not aw.roastPlanSession.active


@pytest.mark.parametrize(('taken_over_s', 'counts'), [(100, False), (235, True)])
def test_taking_over_spoils_a_tuning_batch_only_while_it_is_measured(
        artisan: Any, settings: QSettings, taken_over_s: int, counts: bool) -> None:
    aw = artisan
    plan = base_plan()
    run = _batch(Mode.TUNING_1)
    assert run.charge is not None
    assert aw.roastPlanSession.start(plan, Mode.TUNING_1) == []
    aw.qmc.flagstart = True
    aw.qmc.timeindex = [run.charge, 0, 0, 0, 0, 0, 0, 0]
    for end in (run.charge + taken_over_s + 1, len(run.times)):
        aw.qmc.timex = list(run.times[:end])
        aw.qmc.temp2 = [-1 if v is None else v for v in run.bt[:end]]
        aw.qmc.temp1 = [240.0] * end
        if end == len(run.times):
            aw.qmc.timeindex[6] = run.drop
        aw.roastPlanSession.sampled()
        aw.roastPlanSession.outgoing(POWER, 25)
    assert aw.roastPlanSession.state is State.DONE
    assert aw.qmc.roastPlanRecord['taken_over']
    assert TuningBatches(settings).ready(plan, Mode.TUNING_2) is counts
    message = aw.findChild(QMessageBox)
    assert (message is None) is counts
    if message is not None:
        assert message.isVisible() and 'interrupted' in message.text()
        assert not message.isModal() and message.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        message.accept()


@pytest.mark.parametrize(('states', 'guard', 'spoiled'), [
    ([[-900.0, 'WARMING'], [-60.0, 'LOAD_NOW'], [0.4, 'PLAN_ROASTING'], [330.0, 'DONE']], [], False),
    ([[0.4, 'PLAN_ROASTING']], [[352.0, 'LATE_DROP', False]], False),
    ([[0.4, 'PLAN_ROASTING']], [[-70.0, 'NOBODY_LOADED', False]], False),
    ([[0.4, 'PLAN_ROASTING']], [[90.0, 'CONNECTION_LOST', False]], True),
    ([[0.4, 'PLAN_ROASTING'], [150.0, 'NOBODY'], [170.0, 'PLAN_ROASTING']], [], True),
    # loading went unnoticed, so the curve does not begin at the real loading
    ([[-20.0, 'NOBODY']], [], True),
])
def test_what_spoils_a_tuning_batch(states: list[list[object]], guard: list[list[object]], spoiled: bool) -> None:
    assert spoils_tuning({'states': states, 'guard': guard}) is spoiled


def test_result_opens_only_after_the_second_drop(artisan: Any) -> None:
    aw = artisan
    plan = base_plan()
    aw.roastPlanStore.save(plan)
    for index, mode in enumerate((Mode.TUNING_1, Mode.TUNING_2), start=2):
        aw.qmc.flagstart = False
        aw.qmc.roastPlanRecord = None
        aw.RoastMenu.actions()[-2].trigger()
        dialog = next(d for d in aw.findChildren(RoastWithPlanDialog) if d.isVisible())
        assert _enabled(dialog, index)
        dialog.modes.setCurrentIndex(index)
        _click(dialog, 'Start')
        assert aw.roastPlanSession.active
        run = _batch(mode)
        aw.qmc.flagstart = True
        aw.qmc.timex = list(run.times)
        aw.qmc.temp2 = [-1 if v is None else v for v in run.bt]
        aw.qmc.temp1 = [240.0] * len(run.times)
        aw.qmc.timeindex = [run.charge, 0, run.crack, 0, 0, 0, 0, 0]
        aw.roastPlanSession.sampled()
        assert aw.findChild(TuningResultDialog) is None
        aw.qmc.timeindex[6] = run.drop
        aw.roastPlanSession.sampled()
        assert aw.roastPlanSession.state is State.DONE
        if mode is Mode.TUNING_1:
            assert aw.findChild(TuningResultDialog) is None
    result = aw.findChild(TuningResultDialog)
    assert result is not None and result.isVisible() and not result.isModal()
    assert result.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    assert not aw.findChild(PlanPanel).isVisible()
    assert aw.roastPlanStore.tuned() == (1.5, 10)
    _click(result, 'Accept')
    assert aw.roastPlanStore.tuned() != (1.5, 10)
