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

`ArtisanPlanRoaster` is the only code of the roast plan that knows the main
window. It presses Artisan's own buttons and sliders, as the live link does.
Everything here runs on the window's thread.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Final, cast

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtWidgets import QApplication

from artisanlib.roastplan.make import AIR, POWER, RecordedRoast
from artisanlib.roastplan.session import PlanSession
from artisanlib.roastplan.store import PlanStore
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

_X3: Final = 134  # Artisan's number of the Santoker device
_TARGETS: Final = {POWER: POWER_TARGET, AIR: AIR_TARGET}
_IO_COMMAND: Final = 11  # slider action mapped to I/O by fireslideraction_internal
_SLIDER_COMMAND: Final = re.compile(r'santoker\(\s*([0-9a-fA-F]{2})\s*,\s*\{\}\s*\)\s*;?')
_OTHER_WEIGHT_G: Final = 10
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
        if do is not Do.FC_START:
            return self._artisan.perform(do, _command())
        qmc = self._aw.qmc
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
        if device is None or not device.isHeaderReady():
            return None
        if slider == POWER:
            return device.getPower() if device.isPowerFresh() else None
        return device.getAir() if device.isAirFresh() else None

    def release_recovery(self) -> None:
        self._aw.santokerControlController.release()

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
        self._aw.qmc.plan_active = active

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


def start_roast_plan(aw: ApplicationWindow, data_directory: Path) -> PlanSession:
    """Make the session and let Artisan's samples drive it. Nothing happens until a plan is started."""
    store = PlanStore(data_directory, QSettings())
    session = PlanSession(ArtisanPlanRoaster(aw), strength=store.tuned, parent=aw)
    aw.roastPlanStore = store
    aw.roastPlanSession = session
    # Artisan queues automatic CHARGE during sample processing. Let that
    # mark run before we check for an unrecorded load on this same sample.
    cast(Any, aw.qmc.updategraphicsSignal).connect(session.sampled, type=Qt.ConnectionType.QueuedConnection)
    return session
