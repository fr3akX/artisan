---
worth: yes
added: 2026-12-25
priority: P0
touches: src/artisanlib/roastplan/session.py, src/artisanlib/roastplan/takeover.py, src/test/unitary/artisanlib/roastplan/test_session.py, src/test/unitary/artisanlib/roastplan/test_takeover.py
---
# One lost order is not a hand on the roaster

Found with the real program and a link that is silent for 9 s without a disconnect: one
order of the plan vanished without an error. The roaster went on reporting the old value,
and after 3 s that counted as a takeover. The plan stopped and the guard's heat cut was
off. A recording of the real roaster shows cut-off messages, 2 of 2376, so a single lost
order can happen. The roaster repeats every value each 0.4 s and confirms an order in 0.6 s.

When no report has agreed with an order, and the roaster still says what it said before
it, send the plan's setting once more. Everything else stays: another value, a change after
a confirmed order, or a second loss is a takeover after 3 s.

Done when tests for these cases pass and nothing else changed.
Brief: docs/backlog/roast-plan/briefs/roast-plan.md
