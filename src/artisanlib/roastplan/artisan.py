#
# ABOUT
# The roast plan inside Artisan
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

"""Join a roast plan to Artisan's window.

The adapter presses Artisan's own buttons and sliders, as the live link does.
PlanActions connects the menus and the panel to the same session.
Everything here runs on the window's thread.
"""

from __future__ import annotations

import json
import logging
import re
from typing import TYPE_CHECKING, Any, Final, cast

from PyQt6.QtCore import QObject, QSettings, Qt, pyqtSlot
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox

from artisanlib.roastplan.dialogs import MakePlanDialog, RoastWithPlanDialog, TuningBatches, TuningResultDialog
from artisanlib.roastplan.make import AIR, POWER, RecordedRoast
from artisanlib.roastplan.panel import PlanPanel
from artisanlib.roastplan.plan import PlanError, parse_plan
from artisanlib.roastplan.session import Mode, PlanSession, Shown, State
from artisanlib.roastplan.store import PlanStore
from artisanlib.roastplan.tuning import LAST_S
from artisanlib.roastplan.voice import Voice
from artisanlib.roastserver.live_protocol import Command
from artisanlib.roastserver.live_rules import Do
from artisanlib.roastserver.live_station import ArtisanRoaster, reading
from artisanlib.santoker_controls import AIR as AIR_TARGET, POWER as POWER_TARGET
from artisanlib.weight import convertWeight, weight_units

if TYPE_CHECKING:
    from pathlib import Path

    from artisanlib.main import ApplicationWindow
    from artisanlib.roastplan.plan import Plan
    from artisanlib.roastserver.live_protocol import RoasterView

_log = logging.getLogger(__name__)
_X3: Final = 134  # Artisan's number of the Santoker device
_TARGETS: Final = {POWER: POWER_TARGET, AIR: AIR_TARGET}
_IO_COMMAND: Final = 11  # slider action mapped to I/O by fireslideraction_internal
_SLIDER_COMMAND: Final = re.compile(r'santoker\(\s*([0-9a-fA-F]{2})\s*,\s*\{\}\s*\)\s*;?')
_OTHER_WEIGHT_G: Final = 10
_OLD_REPORT_S: Final = 2.5
# Alarm actions that move a slider, toggle recording, mark FC START, DROP or CHARGE,
# switch Artisan off, or use the PID, its target or playback. See 'tgraphcanvas.processAlarm'.
_MEDDLING: Final = frozenset({3, 4, 5, 6, 7, 9, 13, 15, 16, 17, 18, 19, 20, 21, 22})


def _tr(text: str) -> str:
    return QApplication.translate('RoastPlan', text)


def _command(*, target_c: float | None = None) -> Command:
    return Command(id='', action='', slider_index=None, slider_value=None, target_c=target_c, by='', age_ms=0, t=0)


def _green_g(aw: ApplicationWindow) -> float:
    amount, _, unit = aw.qmc.weight
    return convertWeight(amount, weight_units.index(unit), 0)


class ArtisanPlanRoaster:
    """What the session sees of Artisan and the roaster, and how it acts on them."""

    def __init__(self, aw: ApplicationWindow) -> None:
        self._aw = aw
        self._artisan = ArtisanRoaster(aw)

    def view(self) -> RoasterView:
        return self._artisan.view()

    def press(self, do: Do) -> bool:
        qmc = self._aw.qmc
        if do is not Do.FC_START:
            done = self._artisan.perform(do, _command())
            if do is Do.MONITOR_ON:
                self.plan_active(qmc.plan_active)  # there is a device now
            if do is Do.WARMUP_OFF:
                # Artisan takes the wish, but sends it only when the roaster can hear it.
                return done and not self._aw.santokerWarmupController.off_owed()
            return done
        if qmc.timeindex[2] > 0:
            return True  # like DROP, a second press would undo the mark
        session = self._aw.roastPlanSession
        crack_s = None if session is None else session.crack_elapsed_s
        qmc.autoFCsIdx = 0 if crack_s is None else self._sample_at(crack_s)
        try:
            return self._artisan.perform(do, _command())
        finally:
            qmc.autoFCsIdx = 0

    def _sample_at(self, elapsed_s: float) -> int:
        times = self._aw.qmc.timex
        return min(range(len(times)), key=lambda i: abs(times[i] - elapsed_s), default=0)

    def set_warmup_target(self, target_c: float) -> bool:
        return self._artisan.perform(Do.WARMUP_TARGET, _command(target_c=target_c))

    def set_slider(self, slider: int, value: int) -> None:
        if type(value) is not int or not 0 <= value <= 100:
            raise ValueError('The X3 needs a percentage from 0 to 100.')
        # A normal slider action starts an EventActionThread. It could deliver
        # an old power request after a takeover or a heat cut. Hand the checked
        # X3 order to the same nonblocking send slot now, even when unchanged.
        # Then move and record the slider without firing a second command.
        self._aw.santokerSendMessage(_TARGETS[slider], value)
        self._aw.addEvent_internal(value, slider, True, False, True)

    def bt_age_s(self) -> float | None:
        device = self._aw.santoker
        return None if device is None else device.getBTAge()

    def connected(self) -> bool:
        device = self._aw.santoker
        return device is not None and device.isHeaderReady()

    def reported(self, slider: int) -> int | None:
        device = self._aw.santoker
        if device is None or not device.isHeaderReady() or device.isUnsent(_TARGETS[slider]):
            return None
        age = device.getControlAge(_TARGETS[slider])
        if age is None or age > _OLD_REPORT_S:
            return None  # says nothing about what the roaster does now
        if slider == POWER:
            return device.getPower() if device.isPowerFresh() else None
        return device.getAir() if device.isAirFresh() else None

    def release_recovery(self) -> None:
        self._aw.santokerControlController.release()
        if self._aw.santoker is not None:
            self._aw.santoker.dropUnsent(*_TARGETS.values())

    def rearm_recovery(self) -> None:
        self._aw.santokerControlController.mark_charge(self._aw.santoker)

    def mark_drop_at(self, elapsed_s: float) -> None:
        qmc = self._aw.qmc
        if qmc.timeindex[6] > 0:
            return  # Artisan's DROP button would take the mark away
        before = qmc.autoDropIdx
        qmc.autoDropIdx = self._sample_at(elapsed_s)
        try:
            self._artisan.perform(Do.DROP, _command())
        finally:
            qmc.autoDropIdx = before

    def plan_active(self, active: bool) -> None:
        was_active = self._aw.qmc.plan_active
        self._aw.qmc.plan_active = active
        if self._aw.santoker is None:
            return
        if active:
            # A write over a bad link takes seconds. The countdown, the voice and the guard must not wait for it.
            self._aw.santoker.sendInBackground()
        elif was_active:
            self._aw.santoker.endBackgroundSending()

    def keep_record(self, record: dict[str, object]) -> None:
        # After RESET the record's roast is gone, and the next one must not get it.
        if self._aw.qmc.timeindex[0] > -1:
            self._aw.qmc.roastPlanRecord = record

    # -- before the start --------------------------------------------------

    def problems(self, plan: Plan) -> list[str]:
        """One sentence for each thing that has to change before 'plan' can start."""
        aw = self._aw
        qmc = aw.qmc
        found: list[str] = []
        if not self._set_up():
            found.append(_tr('Artisan is not set up for the Santoker X3. Load its machine settings, with warm-up on.'))
        if qmc.flagstart:
            found.append(_tr('A roast is being recorded. Finish it first.'))
        else:
            if self.view().unsaved:
                found.append(_tr('The last roast is not saved. Save it first.'))
            if not self._bean_lot_ready():
                found.append(_tr('The inventory would refuse this roast. Choose a bean lot and check the green weight.'))
        if not qmc.autoChargeFlag:
            found.append(_tr('Artisan does not notice loading by itself. Switch on automatic CHARGE under Config, Events.'))
        if qmc.chargeTimerFlag:
            found.append(_tr('Artisan marks CHARGE by a timer. Switch the CHARGE timer off under Config, Events.'))
        if aw.pidcontrol.pidActive or aw.pidcontrol.pidOnCHARGE:
            found.append(_tr("Artisan's PID is on, or starts at CHARGE. Switch it off."))
        if qmc.backgroundPlaybackEvents or qmc.backgroundPlaybackDROP:
            found.append(_tr('Artisan plays back the background roast. Switch the playback off.'))
        found.extend(
            _tr('Alarm {0} would act on the roast by itself. Switch it off.').format(number)
            for number, (enabled, action) in enumerate(zip(qmc.alarmflag, qmc.alarmaction, strict=False), 1)
            if enabled and (action in _MEDDLING or (action == 2 and self._control_button(qmc.alarmstrings[number - 1]))))
        green_g = _green_g(aw)
        if green_g > 0 and abs(green_g - plan.green_g) > _OTHER_WEIGHT_G:
            found.append(_tr('The plan is for {0} g of green coffee, but {1:g} g is set.').format(plan.green_g, green_g))
        return found

    def _control_button(self, buttons: str) -> bool:
        # processAlarm accepts a list of button numbers with optional ">value".
        # recordextraevent moves the matching slider even with no action set.
        aw = self._aw
        for button in buttons.partition('#')[0].split(','):
            try:
                index = int(button.partition('>')[0]) - 1
            except ValueError:
                continue
            if 0 <= index < len(aw.extraeventstypes) and (
                    aw.extraeventstypes[index] not in (4, 9) or aw.extraeventsactions[index]):
                return True
        return False

    def _set_up(self) -> bool:
        aw = self._aw
        return aw.qmc.device == _X3 and aw.simulator is None and aw.santokerWarmup and all(
            aw.eventslideractions[n] == _IO_COMMAND
            and (command := _SLIDER_COMMAND.fullmatch(aw.eventslidercommands[n].strip())) is not None
            and bytes.fromhex(command[1]) == target
            and (aw.eventslidermin[n], aw.eventslidermax[n]) == (0, 100)
            # What is sent must be what the plan says, or its own orders look like a hand on the slider.
            and all(round(aw.calcEventValue(n, value)) == value for value in (0, 50, 100))
            # The roaster's reports may move the slider but not be sent back as orders.
            and not (aw.eventquantifieractive[n] and aw.eventquantifieraction[n])
            for n, target in _TARGETS.items())

    def _bean_lot_ready(self) -> bool:
        # The roast on screen may be finished and its reservation spent. ON starts a new one.
        qmc = self._aw.qmc
        finished, qmc.roastUUID = qmc.roastUUID, None
        try:
            return self._aw.prepareRoastServerInventoryCharge() is not None
        finally:
            qmc.roastUUID = finished


def recorded_roast(aw: ApplicationWindow) -> RecordedRoast:
    """The roast on Artisan's screen, in degrees Celsius."""
    qmc = aw.qmc
    fahrenheit = qmc.mode == 'F'
    times = tuple(float(t) for t in qmc.timex)
    return RecordedRoast(
        title=qmc.title,
        roast_uuid=qmc.roastUUID,
        coffee=qmc.roastServerBeanLotName or qmc.beans or None,
        bean_lot=qmc.roastServerBeanLotUUID,
        green_g=round(_green_g(aw)),
        times=times,
        bt=tuple(reading(value, fahrenheit) for value in qmc.temp2),
        et=tuple(reading(value, fahrenheit) for value in qmc.temp1),
        charge=qmc.timeindex[0] if qmc.timeindex[0] > -1 else None,
        crack=qmc.timeindex[2] or None,
        drop=qmc.timeindex[6] or None,
        controls=tuple(
            (times[index], slider, qmc.eventsInternal2ExternalValue(value))
            for index, slider, value in zip(
                qmc.specialevents, qmc.specialeventstype, qmc.specialeventsvalue, strict=False)
            if slider in _TARGETS and 0 <= index < len(times)),
    )


def spoils_tuning(record: dict[str, Any]) -> bool:
    """Whether the plan did not have the roaster while the batch was measured. What happens later does no harm."""
    return (any(state in (State.NOBODY.name, State.YOU_ROASTING.name) and when <= LAST_S
                for when, state in record['states'])
            or any(0 <= when <= LAST_S for when, _, _ in record['guard']))


class PlanActions(QObject):
    """Keep one set of actions when Artisan rebuilds the menu for another UI mode."""

    def __init__(self, aw: ApplicationWindow, store: PlanStore, session: PlanSession, batches: TuningBatches) -> None:
        super().__init__(aw)
        self._aw = aw
        self._store = store
        self._session = session
        self._batches = batches
        self._attached = False
        self._running = False
        self._panel: PlanPanel | None = None
        self._result: QDialog | None = None
        self._make = QAction(_tr('Make plan from this roast…'), self)
        self._roast = QAction(_tr('Roast with plan…'), self)
        self._stop = QAction(_tr('Stop plan'), self)
        self._make.triggered.connect(self._make_plan)
        self._roast.triggered.connect(self._choose)
        self._stop.triggered.connect(session.stop)

    def add_to(self, menu: QMenu) -> None:
        if not self._attached:
            self._session.shown.connect(self._shown)
            self._attached = True
        menu.addSeparator()
        menu.addActions([self._make, self._roast, self._stop])
        menu.aboutToShow.connect(self._refresh)
        self._refresh()

    @pyqtSlot()
    def _refresh(self) -> None:
        qmc = self._aw.qmc
        active = self._session.active
        self._make.setEnabled(not active and not qmc.flagstart and qmc.timeindex[6] > 0)
        self._roast.setEnabled(not active)
        self._stop.setEnabled(active)

    def _open(self, dialog: QDialog) -> None:
        if self._panel is not None and not self._session.active:
            self._panel.hide()
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.open()

    @pyqtSlot()
    def _make_plan(self) -> None:
        aw = self._aw
        if self._session.active or aw.qmc.flagstart or aw.qmc.timeindex[6] <= 0:
            return
        try:
            target = aw.qmc.santokerWarmupTargetC
            if target is None:
                target = aw.santokerWarmupController.desired_temp_c
            self._open(MakePlanDialog(recorded_roast(aw), target, self._store, aw, fahrenheit=aw.qmc.mode == 'F'))
        except Exception:  # pylint: disable=broad-except
            _log.exception('Could not read the roast for a plan')
            aw.sendmessage(_tr('Could not make a plan. Check the roast on screen.'))

    @pyqtSlot()
    def _choose(self) -> None:
        if self._session.active:
            return
        try:
            if self._result is not None:
                self._result.raise_()
                self._result.activateWindow()
                return
            self._open(RoastWithPlanDialog(self._store, self._batches, self._start, self._aw,
                                           fahrenheit=self._aw.qmc.mode == 'F'))
        except Exception:  # pylint: disable=broad-except
            _log.exception('Could not open roast plans')
            self._aw.sendmessage(_tr('Could not open the roast plans. Check the data folder.'))

    def _controls(self) -> PlanPanel:
        # Leave speech and its platform plugins alone until the first request.
        if self._panel is None:
            voice = Voice(self)
            panel = PlanPanel(self._aw, voice=voice)
            panel.crackPressed.connect(self._session.crack_pressed)
            panel.resumePressed.connect(self._session.resume)
            panel.stopPressed.connect(self._session.stop)
            self._session.say.connect(voice.say)
            self._panel = panel
        return self._panel

    def _start(self, plan: Plan, mode: Mode) -> list[str]:
        self._controls()  # make sure the controls can be built before switching on
        return self._session.start(plan, mode)

    @pyqtSlot(object)
    def _shown(self, shown: Shown) -> None:
        try:
            self._refresh()
            if not self._session.active and not self._running and not self._aw.qmc.flagstart:
                return  # start failed, the dialog already explains why
            self._running = self._session.active
            self._controls().show(shown)
            if shown.state is State.DONE and shown.mode in (Mode.TUNING_1, Mode.TUNING_2):
                self._finish_batch(shown.mode)
        except Exception:  # pylint: disable=broad-except
            _log.exception('Could not update the roast plan controls')

    def _finish_batch(self, mode: Mode) -> None:
        # DONE follows DROP and keep_record. Never measure a stopped or interrupted run.
        record = self._aw.qmc.roastPlanRecord
        try:
            if not record or spoils_tuning(record):
                raise PlanError(_tr('The plan was interrupted. Repeat this tuning batch.'))
            plan = parse_plan(json.dumps(record['plan'], ensure_ascii=False))
            response = self._batches.finish(plan, mode, recorded_roast(self._aw))
        except PlanError as error:
            self._result = QMessageBox(QMessageBox.Icon.Information, _tr('Tuning'), _tr(str(error)), parent=self._aw)
        else:
            if response is None:
                self._aw.sendmessage(_tr('Tuning batch 1 recorded. Run batch 2 with this same plan.'))
                return
            self._result = TuningResultDialog(response, self._store, self._aw)
        if self._panel is not None:
            self._panel.hide()  # the always-on-top panel would cover the result
        self._result.setModal(False)
        self._result.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        # The beans are cooling. Artisan's keys must still reach Artisan.
        self._result.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._result.finished.connect(self._dismissed)
        self._result.show()  # non-modal, so the roast can still be saved

    @pyqtSlot()
    def _dismissed(self) -> None:
        self._result = None


def start_roast_plan(aw: ApplicationWindow, data_directory: Path) -> PlanSession:
    """Make the session and let Artisan's samples drive it. Nothing happens until a plan is started."""
    settings = QSettings()
    store = PlanStore(data_directory, settings)
    session = PlanSession(ArtisanPlanRoaster(aw), strength=store.tuned, parent=aw)
    actions = PlanActions(aw, store, session, TuningBatches(settings))
    # At startup the menu is already built. Later UI mode changes build it again.
    menu = getattr(aw, 'RoastMenu', None)
    if menu is not None:
        actions.add_to(menu)
    aw.roastPlanActions = actions
    aw.roastPlanStore = store
    aw.roastPlanSession = session
    # Artisan queues automatic CHARGE during sample processing. Let that
    # mark run before we check for an unrecorded load on this same sample.
    cast(Any, aw.qmc.updategraphicsSignal).connect(session.sampled, type=Qt.ConnectionType.QueuedConnection)
    return session
