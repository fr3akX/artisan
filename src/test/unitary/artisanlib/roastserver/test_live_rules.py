from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from artisanlib.roastserver.live_protocol import Command, RoasterView, SliderSpec
from artisanlib.roastserver.live_rules import Decision, Do, decide

COMMAND_ID = '0b6f1c1e-6a3c-4d0e-9a53-0d2f3a8f6b11'
AIR = SliderSpec(index=0, name='Air', minimum=0, maximum=100, step=1)
POWER = SliderSpec(index=3, name='Power', minimum=10, maximum=90, step=5)
NO_EVENTS: tuple[float | None, ...] = (None,) * 8


def idle(**changes: Any) -> RoasterView:
    """Artisan running, roaster connected and monitoring, nothing recorded."""
    base = RoasterView(
        monitoring=True,
        recording=False,
        samples=0,
        elapsed_s=None,
        events=NO_EVENTS,
        bt=150.0,
        et=180.0,
        bt_ror=None,
        et_ror=None,
        sliders=(AIR, POWER),
        slider_values=((0, 40.0), (3, 50.0)),
        warmup_available=True,
        warmup_on=False,
        warmup_target_c=200.0,
        roaster_ready=True,
        charged=False,
        unsaved=False,
        dialog_open=False,
        remote_control=True,
        display_unit='C',
    )
    return replace(base, **changes)


def roasting(**changes: Any) -> RoasterView:
    """A recording roast, charged at 31 s."""
    events: tuple[float | None, ...] = (31.0, *NO_EVENTS[1:])
    return idle(**{'recording': True, 'samples': 400, 'elapsed_s': 402.0, 'events': events, 'charged': True, **changes})


def started(**changes: Any) -> RoasterView:
    """Recording, not charged yet."""
    return idle(**{'recording': True, 'samples': 20, 'elapsed_s': 19.0, **changes})


def command(action: str, **fields: Any) -> Command:
    return Command(
        id=COMMAND_ID,
        action=action,
        slider_index=fields.get('slider_index'),
        slider_value=fields.get('slider_value'),
        target_c=fields.get('target_c'),
        by='Maris',
        age_ms=100,
        t=1000,
    )


def marked(slot: int) -> tuple[float | None, ...]:
    events: list[float | None] = [31.0, *NO_EVENTS[1:]]
    events[slot] = 300.0
    return tuple(events)


CASES: list[tuple[str, RoasterView, Command, int | None, Do | None, str | None]] = [
    # ON / OFF
    ('on when off', idle(monitoring=False), command('monitor_on'), 100, Do.MONITOR_ON, None),
    ('on when on changes nothing', idle(), command('monitor_on'), 100, Do.NOTHING, None),
    ('on with an unsaved roast', idle(monitoring=False, unsaved=True), command('monitor_on'), 100, None, 'needs_attention'),
    ('off when on', idle(), command('monitor_off'), 100, Do.MONITOR_OFF, None),
    ('off when off changes nothing', idle(monitoring=False), command('monitor_off'), 100, Do.NOTHING, None),
    ('off during a roast is Artisan\'s OFF', roasting(), command('monitor_off'), 100, Do.MONITOR_OFF, None),
    # START
    ('start', idle(), command('start'), 100, Do.START, None),
    ('start from off', idle(monitoring=False), command('start'), 100, Do.START, None),
    ('start when recording changes nothing', started(), command('start'), 100, Do.NOTHING, None),
    ('start with an unsaved roast', idle(unsaved=True), command('start'), 100, None, 'needs_attention'),
    # Right after OFF Artisan is still stopping its sampler and disables its own ON and START.
    ('on while still stopping', idle(monitoring=False, stopping=True), command('monitor_on'), 100, None, 'not_possible_now'),
    ('start while still stopping', idle(monitoring=False, stopping=True), command('start'), 100, None, 'not_possible_now'),
    # events
    ('charge', started(), command('charge'), 100, Do.CHARGE, None),
    ('charge twice never undoes', roasting(), command('charge'), 100, Do.NOTHING, None),
    ('charge without recording', idle(), command('charge'), 100, None, 'not_possible_now'),
    ('charge on the first sample', started(samples=1), command('charge'), 100, None, 'not_possible_now'),
    ('dry end', roasting(), command('dry_end'), 100, Do.DRY_END, None),
    ('dry end before charge follows Artisan', started(), command('dry_end'), 100, Do.DRY_END, None),
    ('dry end twice', roasting(events=marked(1)), command('dry_end'), 100, Do.NOTHING, None),
    ('fc start', roasting(), command('fc_start'), 100, Do.FC_START, None),
    ('fc start twice', roasting(events=marked(2)), command('fc_start'), 100, Do.NOTHING, None),
    ('fc end', roasting(), command('fc_end'), 100, Do.FC_END, None),
    ('fc end twice', roasting(events=marked(3)), command('fc_end'), 100, Do.NOTHING, None),
    ('sc start', roasting(), command('sc_start'), 100, Do.SC_START, None),
    ('sc start twice', roasting(events=marked(4)), command('sc_start'), 100, Do.NOTHING, None),
    ('sc end', roasting(), command('sc_end'), 100, Do.SC_END, None),
    ('sc end twice', roasting(events=marked(5)), command('sc_end'), 100, Do.NOTHING, None),
    ('drop', roasting(), command('drop'), 100, Do.DROP, None),
    ('drop twice never undoes', roasting(events=marked(6)), command('drop'), 100, Do.NOTHING, None),
    ('drop without recording', idle(), command('drop'), 100, None, 'not_possible_now'),
    ('cool end', roasting(events=marked(6)), command('cool_end'), 100, Do.COOL_END, None),
    ('cool end twice', roasting(events=marked(7)), command('cool_end'), 100, Do.NOTHING, None),
    # RESET
    ('reset', idle(monitoring=False), command('reset'), 100, Do.RESET, None),
    ('reset while recording', roasting(), command('reset'), 100, None, 'not_possible_now'),
    # Artisan hides RESET while it is ON: it would cut the devices off under the running sampler.
    ('reset while monitoring', idle(), command('reset'), 100, None, 'not_possible_now'),
    ('reset with an unsaved roast', idle(monitoring=False, unsaved=True), command('reset'), 100, None, 'needs_attention'),
    # sliders
    ('slider', idle(), command('slider', slider_index=3, slider_value=70.0), 100, Do.SLIDER, None),
    ('slider at its limits', idle(), command('slider', slider_index=3, slider_value=90.0), 100, Do.SLIDER, None),
    ('slider above its range', idle(), command('slider', slider_index=3, slider_value=95.0), 100, None, 'out_of_range'),
    ('slider below its range', idle(), command('slider', slider_index=3, slider_value=5.0), 100, None, 'out_of_range'),
    ('slider that is not announced', idle(), command('slider', slider_index=2, slider_value=50.0), 100, None, 'out_of_range'),
    ('slider without a value', idle(), command('slider'), 100, None, 'unknown_action'),
    # A slider moved while nothing can reach the roaster would say "done" and change nothing.
    ('slider while off', idle(monitoring=False), command('slider', slider_index=0, slider_value=0.0), 100, None, 'not_possible_now'),
    ('slider before the roaster answers', idle(roaster_ready=False), command('slider', slider_index=3, slider_value=70.0), 100, None, 'roaster_not_ready'),
    # warm-up
    ('warm-up on', idle(), command('warmup_on'), 100, Do.WARMUP_ON, None),
    ('warm-up on when on', idle(warmup_on=True), command('warmup_on'), 100, Do.NOTHING, None),
    ('warm-up off', idle(warmup_on=True), command('warmup_off'), 100, Do.WARMUP_OFF, None),
    ('warm-up off when off', idle(), command('warmup_off'), 100, Do.NOTHING, None),
    ('warm-up off when not reported yet', idle(warmup_on=None), command('warmup_off'), 100, Do.WARMUP_OFF, None),
    # Switching warm-up off is always allowed, as in Artisan: also with the roaster silent or after CHARGE.
    ('warm-up off with the roaster silent', idle(warmup_on=True, roaster_ready=False), command('warmup_off'), 100, Do.WARMUP_OFF, None),
    ('warm-up off after charge', roasting(warmup_on=True), command('warmup_off'), 100, Do.WARMUP_OFF, None),
    ('warm-up off on a machine without it', idle(warmup_available=False), command('warmup_off'), 100, None, 'not_possible_now'),
    ('warm-up on a machine without it', idle(warmup_available=False), command('warmup_on'), 100, None, 'not_possible_now'),
    ('warm-up before the roaster answers', idle(roaster_ready=False), command('warmup_on'), 100, None, 'roaster_not_ready'),
    ('warm-up after charge', roasting(), command('warmup_on'), 100, None, 'not_possible_now'),
    ('warm-up target', idle(), command('warmup_target', target_c=210.0), 100, Do.WARMUP_TARGET, None),
    ('warm-up target at the limits', idle(), command('warmup_target', target_c=300.0), 100, Do.WARMUP_TARGET, None),
    ('warm-up target too low', idle(), command('warmup_target', target_c=99.9), 100, None, 'out_of_range'),
    ('warm-up target too high', idle(), command('warmup_target', target_c=300.1), 100, None, 'out_of_range'),
    ('warm-up target without a value', idle(), command('warmup_target'), 100, None, 'unknown_action'),
    ('warm-up target before the roaster answers', idle(roaster_ready=False), command('warmup_target', target_c=210.0), 100, None, 'roaster_not_ready'),
    ('warm-up target after charge', roasting(), command('warmup_target', target_c=210.0), 100, None, 'not_possible_now'),
    # what comes before the action's own rule
    ('unknown action', idle(), command('fly'), 100, None, 'unknown_action'),
    ('at the budget', roasting(), command('drop'), 3000, Do.DROP, None),
    ('over the budget', roasting(), command('drop'), 3001, None, 'expired'),
    ('hub clock not known yet', roasting(), command('drop'), None, None, 'expired'),
    ('remote control off', roasting(remote_control=False), command('drop'), 100, None, 'remote_control_off'),
    ('a dialog is open', roasting(dialog_open=True), command('drop'), 100, None, 'needs_attention'),
    ('too old wins over remote control off', roasting(remote_control=False), command('drop'), 9000, None, 'expired'),
    ('unknown wins over too old', roasting(), command('fly'), 9000, None, 'unknown_action'),
]


@pytest.mark.parametrize(('view', 'what', 'age', 'do', 'code'), [case[1:] for case in CASES], ids=[case[0] for case in CASES])
def test_decide(view: RoasterView, what: Command, age: int | None, do: Do | None, code: str | None) -> None:
    decision = decide(what, view, age)
    assert (decision.do, decision.code) == (do, code)
    assert decision.ok is (code is None)


def test_probe_passes_everything() -> None:
    hostile = idle(remote_control=False, dialog_open=True, monitoring=False, roaster_ready=False)
    for age in (None, 0, 9000):
        assert decide(command('probe'), hostile, age) == Decision(Do.NOTHING, None, None)


def test_every_refusal_has_a_sentence() -> None:
    refusals = [decide(what, view, age) for _, view, what, age, _, code in CASES if code is not None]
    assert len(refusals) > 20
    for decision in refusals:
        assert decision.do is None
        assert decision.message is not None
        assert 0 < len(decision.message) <= 300
        assert decision.message.endswith('.')
    accepted = [decide(what, view, age) for _, view, what, age, _, code in CASES if code is None]
    assert all(decision.message is None for decision in accepted)


def test_attention_text() -> None:
    assert idle().attention is None
    assert idle(dialog_open=True).attention == 'A window is waiting for an answer on the computer.'
    assert idle(unsaved=True).attention == 'The last roast is not saved.'
    # While recording, "unsaved" is the normal state of a roast in progress.
    assert roasting(unsaved=True).attention is None
    assert roasting(unsaved=True, dialog_open=True).attention is not None
