# U1 chamber exhaust PI control

The candidate ships with PI disabled and both gain pairs at zero. Existing jobs
keep Snapmaker cooling. No heater is actuated. The controller runs locally in
Klipper and uses the existing purifier timer, cover presence check, cavity sensor
and exhaust output. Circulation, part cooling, bed control, warm chamber modes
and the post-print fan sequence keep their existing owners.

## Activation after tuning

Save the current printer configuration, selected slicer preset and known-good
firmware before deployment. Test only on an idle U1 under supervision. Check
that the cover is detected and the exhaust actually starts and continues at the
chosen minimum. The exhaust reports commanded duty without a tachometer.

1. Establish baseline chamber temperature and room temperature at a fixed bed
   target and circulation speed. With PI disabled, measure one exhaust speed
   step at a time, including the delay and steady-state response. Keep bed
   preparation and print cooling tests separate. Choose gains from the measured
   response. Repeat at the other bed temperature before enabling that profile.
2. Edit the persistent file `extended/klipper/chamber_pi.cfg` in Fluidd. Set
   `enabled: True` and positive gains only for the tested material. Restart
   Klipper while idle. The initial 32/38 °C PLA and 29/35 °C TPU values are
   proposed targets and full-exhaust thresholds. The shipped `min_speed: 0`
   permits stopping the exhaust. Existing installations keep their previous
   floor until explicitly changed. Use `min_speed: 0.10` for continuous exhaust.
   Gains use fractional duty per °C and fractional duty per °C per second.
3. In a copy of the relevant single-material Orca preset, append the matching
   arguments to the existing `SET_PURIFIER_MODE MODE=1` command after
   `PRINT_START`. Keep the existing desired temperature, alarm, fan speed and
   delay. These examples use the measured first-layer targets for two profiles.

```gcode
; PLA only
SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=42 ALARM_TEMP=48 FAN_SPEED=0.6 DELAY_OFF=0 PI_PROFILE=PLA PI_BED=55
```

```gcode
; TPU only
SET_PURIFIER_MODE MODE=1 DESIRE_TEMP=42 ALARM_TEMP=48 FAN_SPEED=0.6 DELAY_OFF=0 PI_PROFILE=TPU PI_BED=35
```

For a variable first-layer temperature use
`PI_BED={bed_temperature_initial_layer_single}` in Orca. Check the generated
G-code before printing. Omit PI_PROFILE for mixed, unknown or heat-retaining
materials. A shared low glass-transition temperature does not identify PLA
versus TPU. A missing profile, zero gain, disabled dynamic control or missing
cover leaves control with the native firmware.

4. Check `chamber_pi`, `purifier`, `temperature_sensor cavity`, `heater_bed`
   and `fan_generic exhaust_fan` via Moonraker. Confirm the selected profile,
   target and state. Compare the actual fan command with `pi_speed`, which
   holds the underlying PI output during overrides. Validate the bed wait,
   first layer, steady state, pause/resume, cancellation and post-print
   transitions before unattended use. Observe real airflow separately.

## Operating limits

The `window` setting is the half-width in °C. With the shipped 0.5 °C
setting, the proposed PLA band is 31.5–32.5 °C and TPU is 28.5–29.5 °C.
Inside the band (including its edges), the controller holds its previous
demand and integral. Outside the band both terms use the distance to the
nearest edge. Bed cooldown, fault and high-temperature overrides bypass
the window. Existing files without `window` keep point control until updated.

Positive chamber error increases exhaust. The controller reuses the purifier's
ten-sample average and checks for overrides on its one-second tick. Normal
corrections run every five seconds with a five percentage point step limit
and conditional integration. With a zero floor these limits apply to the
continuous PI demand. The exhaust stops at 2.5% demand and restarts at 7.5% demand,
commanding at least 10% while running. This hysteresis prevents small changes
near the switching point from repeatedly cycling the motor. The transition
between off and 10% bypasses the normal slew limit. Full-speed overrides
still take priority, including from stopped. Circulation is independent.
The integrator starts at the slicer's baseline
duty. Exhaust alone cannot maintain a lower bound on chamber temperature.

Optional PI_BED arms a one-shot full exhaust override only after the bed and
its target have both exceeded the first-layer target by more than 2 °C. The
return to that target starts the override. It ends within 1.5 °C, after ten
minutes, on a new bed target or on pause. Keep the final M190 wait and Z
homing sequence. Paused prints retain ordinary PI control.

A hot raw or averaged chamber reading forces full exhaust. Snapmaker's
critical-temperature alarm, timeout and pause logic remain active. Invalid
readings or missing sensor callbacks for more than five seconds latch a
reported fault and request full exhaust while the cover remains available.
This cannot detect a sensor stuck at a plausible value that still reports.
Inspect the fault before resetting the mode. A mode change, cover loss,
cancellation, completion or restart clears the controller. PI does not resume
from a saved integral after a power loss.

## Recovery and updates

Reissuing the original MODE=1 command without PI_PROFILE hands control back to
the native algorithm. A direct manual fan speed may be overwritten on the next
control tick. Restore the original preset and disable PI in the persistent file
to revert permanently. Before booting a firmware without the chamber_pi module,
back up the file and rename it to `chamber_pi.cfg.off` so Klipper does not try
to load an unknown section. Restore it only on a compatible build.

S49extended-config seeds missing files without overwriting user settings.
Compare any new `.default` with the tuned copy after an upgrade. The Python
module and patches belong to this fork's extended image. Stock and upstream
images do not inherit the changes. Preserve the custom print_filter_fan.cfg
on the printer when migrating settings.

## Future Panda Breath integration

PI declines control if Panda Breath or DragonBreath is configured, even with
a zero heater target. Native purifier behaviour still applies. A standalone
heater outside Klipper is invisible to this check. Leave PI disabled with
such a heater. See the [heater integration guide](../../../docs/panda_breath.md).

For a future combined mode, use one supervisor with a signed thermal demand,
a neutral band and mutually exclusive heating and cooling. Measure the two
responses separately before deciding whether to share PI gains. Track actual
actuator limits and reset or track the integrator during handover. Retain
device-side protection, heater verification, communications timeout, shutdown
and cooldown airflow. Validate the heater-off acknowledgement and fault paths
before allowing heat. This candidate contains no heater commands.
