---
worth: yes
added: 2026-12-25
priority: P1
touches: src/artisanlib/roastplan/follower.py, src/artisanlib/roastplan/make.py, src/test/unitary/artisanlib/roastplan/test_crack_and_drop.py, src/test/unitary/artisanlib/roastplan/test_follower.py, src/test/unitary/artisanlib/roastplan/test_make.py
---
# The plan's last moves before first crack are lost when the crack comes early

A move made more than 3 s before the crack is stored by the clock from loading. Once the
crack is predicted or tapped, only the clock from the crack is read. A move not yet made
is then dropped. With power 0 planned 6 s before the crack and beans 1 °C ahead, power
stays at 32 through the whole development.

What the plan had in force at its own first crack must be in force from this roast's
crack, for power and for air, also with a predicted crack (half the cut, then all of it)
and with a tap after the prediction. The end of a downward correction must still not add
heat after the crack, and a late crack must change nothing.

Write failing tests first, some of them with plans made by `make_plan` from a recorded
roast with a cut 6 s and 10 s before the crack and beans 1 and 2 °C ahead. Look for other
moves that the change of clock can lose or double.
Brief: docs/backlog/roast-plan/briefs/roast-plan.md
