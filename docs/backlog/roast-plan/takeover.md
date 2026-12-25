---
worth: yes
added: 2026-12-24
touches: src/artisanlib/roastplan/takeover.py, src/artisanlib/santoker.py, src/artisanlib/santoker_controls.py, src/test/unitary/artisanlib/roastplan/test_takeover.py, src/test/unitary/artisanlib/test_santoker.py, src/test/unitary/artisanlib/test_santoker_controls.py
---
# Noticing the owner's hand, and the Santoker side

Task 6 of the plan.

If the package's two empty `__init__.py` files (`src/artisanlib/roastplan/`, `src/test/unitary/artisanlib/roastplan/`) are not on the branch yet, add them empty; identical files merge cleanly.

Done when the task's tests pass and roasts without a plan behave exactly as before: `release()` is called by nobody yet, and all existing Santoker tests pass unchanged.

Brief: docs/backlog/roast-plan/briefs/roast-plan.md
