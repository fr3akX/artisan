---
worth: yes
added: 2026-12-24
touches: src/artisanlib/roastplan/store.py, src/test/unitary/artisanlib/roastplan/test_store.py
depends: tuning
---
# Plan files on disk and tuned values in the settings

`PlanStore` from Task 9 of the plan, exactly as its Interfaces block has it.

Tests: a plan saved and read back; the newest first; a broken file beside a good one is skipped and logged; two plans of one name don't overwrite each other; a crash between writing and renaming leaves the old file; tuned values round trip, their default, and nonsense in the settings gives the default.

Done when these pass with a temporary folder and a temporary settings file.

Brief: docs/backlog/roast-plan/briefs/roast-plan.md
