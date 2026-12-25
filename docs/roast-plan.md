# Roast with a plan on the X3 Master

**Stay at the roaster. If Artisan or the computer stops, no alarm sounds.**
Without Bluetooth the heater can stay at its last setting. You load and drop the beans.

**Make a plan** from **#105, 18 December 2026**. Check CHARGE, FC START, DROP, power and air.
Try #106 if needed. **Roast → Make plan from this roast…** Name it. Check warm-up target
(current for old roasts), development time and maximum drop temperature. **Save plan**.

## Roast

1. Save your work. Use X3 Bluetooth, automatic CHARGE, the planned green weight and correct lot.
   Turn off PID, playback, the CHARGE timer and alarms that move controls.
2. Choose **Roast → Roast with plan…**, your plan, **Roast**, then **Start**. Artisan warms up
   and starts recording. At **Load now**, load and check for CHARGE and **Plan is roasting**.
3. Tap **First crack** when you hear it or Artisan uses its prediction. Follow the countdown.
   The temperature limit can bring the drop forward.
4. At **Drop now**, empty the drum. Wait a few seconds. Mark DROP if missing. Save the `.alog`.

**Take over** with Power or Air in Artisan or on the phone. A turn at the roaster counts after 3 s.
If it jumps back, turn again. In **You are roasting**, alarms continue. **You shut off heat.**
**Resume plan** returns control. **Stop plan** ends assistance and cancels warm-up before loading.

## Warnings

| Warning | What to do |
|---|---|
| No voice | Watch the [panel](roast-plan/README.md) throughout. |
| Numbers freeze | Take over at the roaster immediately. Heat may stay on. |
| Not yet, wait | Check both temperatures. Wait for **Load now**. |
| Nobody has loaded | Check the drum. Stop if empty. Artisan requests warm-up off after 5 min. |
| Warm-up may still be on | Switch it off at the roaster. Artisan retries when Bluetooth returns. |
| Off the plan | The plan continues. Check the beans and take over if needed. |
| Loading was not recorded | Take over now. Check heat and CHARGE. If the probe cooled during a gap over 15 s, finish by hand even with a CHARGE mark. |
| First crack is overdue | Take over. The planned drop was 30 seconds ago. |
| DROP was taken back | Finish by hand. The plan ended at DROP. |
| Take over | **Nobody is in control.** Act now at the roaster. |
| Connection lost | Act at the machine. Alarm at 5 s. The plan resumes for losses up to 15 s. After longer losses only the guard can act on return. |
| No reading | Take over and check the probe. Alarm at 5 s, heat off requested at 15 s. |
| Too hot or Drop the beans | Verify heat is off and empty the drum. |

Before takeover the guard requests **power 0 and air 100** at 215 °C beans,
30 s after the first **Drop now** without DROP, or 60 s past the planned drop
without first crack. **Verify at the machine.**

## First trial with the builder

1. On Windows, listen for **Voice is on** above the machine noise. Warm up without beans.
   Check 20 s in range (beans ±3 °C, environment ±6 °C). At **Load now**, press **Stop plan**.
   Verify warm-up is off. Repeat with Bluetooth off before stopping. Reconnect and verify again.
2. Use 200 g per batch from one lot. Roast twice by hand in **Only watch** (no commands).
   Compare moves. Fix any power request above 70, false DROP or false takeover before continuing.
3. Run **Tuning batch 1** and **2**. Review the measurement, choose **Accept** or **Keep** if
   offered, then check **Tuning batch 3**.
4. Run **Roast** three times in a row, tapping first crack. In `src/`, the builder runs
   `python -m artisanlib.roastplan.judge a.alog b.alog c.alog` on those files.
   **The same roast** passes. For **Not yet**, review the failed line together.
