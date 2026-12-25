---
worth: yes
added: 2026-12-25
priority: P0
touches: src/artisanlib/roastplan/session.py, src/test/unitary/artisanlib/roastplan/test_session.py, docs/roast-plan.md
---
# CHARGE after a loss is not the time of loading

Found with the real program: beans went in while Bluetooth was away for 45 s. On the first
readings Artisan's automatic CHARGE marked the loading as "now", before the session's own
check was sure. The plan then ran 45 s behind the beans and said "Plan is roasting".

When readings were away for more than 15 s and come back clearly colder, the time of
loading is not known. Then the plan must not start: say "Loading was not recorded. Take
over", keep the guard and its alarms, end warm-up. A shorter gap, or a gap after which the
roaster is as hot as before, changes nothing. A later normal loading must still start the plan.

Done when tests for these cases pass and nothing else changed.
Brief: docs/backlog/roast-plan/briefs/roast-plan.md
