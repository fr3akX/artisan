---
worth: yes
added: 2026-12-24
touches: src/artisanlib/canvas.py, src/artisanlib/main.py, src/artisanlib/atypes.py, src/test/unitary/artisanlib/test_main.py, src/test/unitary/artisanlib/test_canvas.py
---
# Two profile fields and the plan flag in Artisan

The part of Task 9 that needs none of the other parts:

- `qmc.roastPlanRecord: dict[str, Any] | None`, `qmc.santokerWarmupTargetC: float | None` and `qmc.plan_active: bool`, with defaults, `__slots__` and `reset` (`plan_active` is set by the session alone, so `reset` leaves it).
- The profile fields `roastPlanRecord` and `santokerWarmupTarget`: written only when set, read only when of the right type, in `ProfileData`.
- The warm-up target is noted at CHARGE in every X3 roast, with or without a plan.
- `_markCharge` opens no Roast Properties when `plan_active`.

Tests: `test_charge_opens_no_window_with_a_plan`, `test_charge_still_opens_it_without`, `test_profile_keeps_the_record`, `test_old_profiles_load`, `test_wrong_types_are_ignored`, `test_reset_clears_it`, and one that the warm-up target is noted in °C while Artisan shows °F.

Done when these pass and a profile saved without either field is the same as before.

Brief: docs/backlog/roast-plan/briefs/roast-plan.md
