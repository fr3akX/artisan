# Brief: Artisan follows a roast plan

**Goal.** Artisan roasts by a plan made from an earlier roast: it warms up, says when to load, plays
the planned power and air with small corrections, counts down to the drop, and cuts the heat if
nobody reacts. No AI is involved in this project.

**Read both before you build or review:**
- the plan, with every interface, value, rule and test:
  `/home/maris/projects/artisan-server/docs/superpowers/plans/2026-12-24-ai-roasting-1-plan-following.md`
- the design the owner approved:
  `/home/maris/projects/artisan-server/docs/superpowers/specs/2026-12-24-ai-roasting-1-plan-following-design.md`

Each item names its task in the plan. The plan's Global Constraints, Decisions and Review Focus
apply to every item. Where they disagree: the design wins over the plan, and this brief wins over
the plan on how the work is organised.

## What differs from the plan

- **Where.** The branch is `pair/roast-plan` and each item has its own worktree, given by
  `pair.py next`. The plan's worktree and `feature/roast-plan` are not used. Task 1, step 1 is done.
- **Checks.** `checks.py` in the pair's state folder replaces the commands in Global Constraints. It
  compares with fork/master 9ec29e685: 152 tests failed there before any change, so "clean"
  means nothing new. New files must have no message at all.
- **Tasks 8 to 11 are split** so that two agents can work. The items say which part is theirs.
- **Commits** follow the plan's commit messages. Tick no boxes in the plan.

## Decisions

By the owner:
- The design, and with it every limit in it: corrections of at most 10 points, never above 70 by
  correction, heat off at 215 °C beans, 30 s after the first "Drop now", 15 s without readings.
- After a Bluetooth loss of up to 15 s the plan carries on. After a longer one it hands over and
  Artisan leaves the settings alone, but the guard still cuts the heat at its limits.
- Moving power or air by hand takes over. Only "Resume plan" gives control back to the plan.
- This run: one Claude and one Codex agent, each building and each reviewing the other's work.

By the planner, open to change by a reviewer with a reason in the commit message:
- Everything in the plan's "Decisions this plan adds to the spec".
- No names of coffees, farms, people or the roastery in anything committed: the fork is on GitHub.
  Test plans are called "Plan A", and so on.

## Reviewing

This code controls a heater. In every review, besides the item's own tests, ask: can this leave the
heat on when nobody is in control, can it send anything after the owner took over, and can an
exception here reach Artisan's sampling or its sending? A gap in those is fixed before the merge.

## Done

All items are merged, the checks find nothing new, and the whole-program item has run one planned
roast, one with a takeover and one with a lost connection in Artisan itself with a pretend roaster.

## Left for the owner

- Looking at the pictures of the panel (`docs/roast-plan/`) and saying what to change.
- Landing the branch, pushing it and asking for a Windows installer.
- Task 12: the trial at the roaster, starting with whether the voice works on the Windows computer.
