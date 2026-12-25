---
worth: yes
added: 2026-12-25
priority: P0
touches: src/artisanlib/roastplan/session.py, src/artisanlib/roastplan/guard.py, src/artisanlib/roastplan/artisan.py, src/artisanlib/roastplan/panel.py, src/artisanlib/roastplan/takeover.py, src/artisanlib/santoker*.py, src/artisanlib/canvas.py, src/artisanlib/main.py, src/artisanlib/atypes.py, src/test/unitary/artisanlib/roastplan/test_session.py, src/test/unitary/artisanlib/roastplan/test_guard.py, src/test/unitary/artisanlib/roastplan/test_artisan.py, src/test/unitary/artisanlib/roastplan/test_panel.py, src/test/unitary/artisanlib/roastplan/test_takeover.py, src/test/unitary/artisanlib/test_*.py, docs/roast-plan.md
---
# Sending, warm-up off and an end for every roast

Faults the review of the whole program found. Each needs a test that fails first.

1. A Bluetooth write waits up to 5 s in the window's thread and then raises. With
   writes timing out, "Too hot" is never said, and one failed step ends the plan.
   During a plan everything goes to the roaster from a queue on a thread of its own:
   in order, a newer order replaces an unsent one for the same control, a failed one
   is tried again while the link is up, all are dropped when the link goes. Taking
   over drops unsent power and air orders. An order not sent yet, or reports that
   have stopped, never count as a hand on the control. Roasts by hand are sent as before.
   The guard raises its alarms before it sends.
2. Warm-up ended while Bluetooth is away reports success, and nothing sends OFF later.
   OFF stays owed until the roaster says it is off. When nobody loaded, the alarm goes on
   until OFF could be sent.
3. A roast that never reaches first crack has no end while the follower runs. Alarm 30 s
   after the planned end, heat off 30 s later. A crack moves that end.
4. Beans loaded during a loss of 30 s or more are not noticed afterwards.
5. The inventory conflict window waits for an answer during a plan. Show it afterwards.
6. Artisan's CHARGE timer is not named before the start.
7. DROP pressed by mistake and taken back ends the plan without a word.

Done when the tests for all seven pass and nothing else changed.
Brief: docs/backlog/roast-plan/briefs/roast-plan.md
