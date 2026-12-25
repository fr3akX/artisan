---
worth: yes
added: 2026-12-24
touches: src/artisan-win.spec, docs/roast-plan.md, src/artisanlib/roastplan/**, src/test/unitary/artisanlib/roastplan/**, src/artisanlib/main.py, src/artisanlib/canvas.py
depends: dialogs-and-menu, judge
---
# Artisan runs whole planned roasts; installer entry; the owner's sheet

Task 11 of the plan from step 5 on, and step 5 of Task 9.

1. `artisan-win.spec`: the speech module, and nothing that removes its plugin.
2. Artisan itself, offscreen, with the Santoker driver fed from `PretendRoaster` and no Bluetooth: one whole planned roast in real time, one with a slider moved at two minutes, one with the connection cut for 20 s. Use an empty home folder. Fix what goes wrong, each with a test.
3. The server's parser: a saved profile with a record must read the same as without. Use a copy made with `git archive` in a new temporary folder, not a worktree of artisan-server. If your sandbox can't build it, list that under "Calls for the reviewer", and the reviewer does it.
4. `docs/roast-plan.md`, one page for the owner, as Task 11 step 7 has it.
5. `checks.py all` and `checks.py big` on the result.

Done when the three roasts went as Task 8 says, each saved profile holds its record, Artisan's log has no error, and the commit message says what was run.

Brief: docs/backlog/roast-plan/briefs/roast-plan.md
