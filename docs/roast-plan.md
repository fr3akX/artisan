# Roast with a plan on the X3 Master

**Stay at the roaster. If Artisan or the computer stops, no alarm sounds.**
Without Bluetooth the heater can stay at its last setting. Check the machine itself.
You always load and drop the beans.

## Make the plan once

Open **#105 from 18 December 2026**. Check CHARGE, FC START and DROP. If power
or air moves look unusual, use #106. Choose **Roast → Make plan from this roast…**
and name it. Check warm-up target (current setting for old roasts), development
time and maximum drop temperature. Select **Save plan**.

## Roast

1. Save the previous roast. Use the X3 Bluetooth settings, automatic CHARGE,
   the plan’s green weight and the correct lot. Switch off PID, playback, the
   CHARGE timer and alarms that operate controls.
2. Choose **Roast → Roast with plan…**, your plan, **Roast**, then **Start**.
   Artisan warms up and starts recording. Wait for **Load now**, load and
   check for CHARGE and **Plan is roasting**.
3. Tap **First crack** when you hear it or Artisan uses its prediction.
   Follow the latest countdown. The temperature limit can bring the drop forward.
4. At **Drop now**, empty the drum. Allow a few seconds for the temperature
   to fall. Mark DROP only if missing. Save the roast as an `.alog`.

**To take over**, move Power or Air in Artisan or on the phone. Turning it at
the roaster counts after three seconds. If the setting jumps back, turn it again.
In **You are roasting**, alarms continue but you must shut off heat yourself.
Only **Resume plan** hands control back. **Stop plan** cancels warm-up before
loading. After loading it ends assistance and leaves heat to you.

## When the panel warns you

| Warning | What to do |
|---|---|
| No voice | Watch the [panel](roast-plan/README.md) throughout. |
| The numbers on the panel stop changing | Artisan may be stuck and the heat stays as it was. Take over on the roaster at once. |
| Not yet, wait | Check both temperatures. Wait for **Load now**. |
| Nobody has loaded | Check the drum. Stop if empty. Warm-up ends five minutes after this warning, or when Bluetooth is back. |
| Warm-up may still be on | Switch it off at the roaster. Artisan sends it when Bluetooth is back. |
| Off the plan | The plan keeps running. Check the beans and take over if needed. |
| Loading was not recorded | Check heat and CHARGE. Take over immediately. |
| First crack is overdue | Take over. The planned drop was 30 seconds ago. The guard requests heat off 30 seconds later. |
| DROP was taken back | Finish by hand. The plan ended with DROP. |
| Take over or Nobody is in control | Act now. The plan has stopped adjusting power and air. |
| Connection lost | Act at the machine. Alarm after 5 seconds. The plan resumes if reconnected within 15 seconds. After a longer loss, only the guard can change settings on return. |
| No reading | Take over and check the probe. While connected, the alarm sounds after 5 seconds. Without takeover the guard requests heat off after 15. |
| Too hot or Drop the beans | Verify heat is off and empty the drum. |

Until Artisan shows **You are roasting**, the guard also requests **power 0 and
air 100** at 215 °C beans, 30 seconds after the first **Drop now** without a
DROP, or 60 seconds after the planned drop without a first crack. Verify at the
machine.

## First trial with the builder

1. On Windows, listen for **Voice is on** above the machine noise. Warm up
   without beans. Check 20 seconds within range (beans ±3 °C, environment
   ±6 °C). At **Load now**, press **Stop plan** and verify warm-up is off.
   Warm up again, switch off the computer’s Bluetooth and press **Stop plan**.
   Switch Bluetooth on and verify that warm-up goes off by itself.
2. Use 200 g per batch from the same lot. **Only watch** sends no commands.
   Record and roast twice by hand. Compare your moves with the plan. Fix any power
   request above 70, false DROP or false takeover before continuing.
3. Run **Tuning batch 1** and **2** on that plan. Review the measurement,
   choose **Accept** or **Keep** if offered, then check **Tuning batch 3**.
4. Roast three consecutive batches in **Roast**, tapping first crack each time.
   From `src/`, have the builder run
   `python -m artisanlib.roastplan.judge a.alog b.alog c.alog` with those files.
   **The same roast** passes. For **Not yet**, review the failed line together.
