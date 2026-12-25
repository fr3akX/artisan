---
worth: yes
added: 2026-12-24
touches: src/artisanlib/roastplan/artisan.py, src/artisanlib/canvas.py, src/artisanlib/main.py, src/test/unitary/artisanlib/roastplan/test_artisan.py, src/test/unitary/artisanlib/test_main.py, src/test/unitary/artisanlib/test_canvas.py
depends: session, profile-fields, plan-store
---
# Joining the session to Artisan

What is left of Task 9 of the plan after `profile-fields` and `plan-store`: `ArtisanPlanRoaster`, `recorded_roast`, `start_roast_plan`, `mark_drop_at`, `problems`, the hook in `santokerSendMessage`, start-up and shutdown. Not the server parser check in step 5; that is in `whole-program`.

Review Focus 1 and 5 are pinned here.

Done when the task's remaining tests pass and a failing session can neither stop a command to the roaster nor the sampling.

Brief: docs/backlog/roast-plan/briefs/roast-plan.md
