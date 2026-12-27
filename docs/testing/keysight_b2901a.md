# keysight_b2901a

Tried on a B2901A, serial MY51140768, firmware 3.4.2011.5100, with the
output open.  The commands and ranges are the B2900 Series SCPI command
reference's, B2910-90030, edition 8.

## Checked

- Opening by HiSLIP (`::hislip0::INSTR`) and by VXI-11 (`::INSTR`):
  `identity()`, `source()` and `output()` answer, no error queued.
- `bench/keysight_b2901a.py` runs: 1 V at a 1 mA limit read back,
  measured as 0.999998 V and 0.17 nA, and a 0 V to 1 V sweep in 5 points,
  each point at its level.
- `measure()` with the output off turns it on (`MEASure?` under
  `OUTPut:ON:AUTO`).
- After `sweep()` the voltage mode is `SWE` and the output stays on;
  `set_source()` sets it back to `FIX`.
- A 1 uA current source at a 2 V limit, open: measures 2.0 V, no error.
- With the output off, 20 V at a 3 A limit, 200 V at 1 A and 5 V at
  3.03 A are each accepted and read back as set, with no error queued.
- `set_output_settings()` with every setting off its `*RST` value, the
  output off: `output_settings()` reads them back as set.  With the
  output on, a change of the low terminal is refused (+211, "Cannot
  switch low sense terminal with output on") and the other settings sent
  with it are taken; the low terminal sent unchanged is taken.
- `set_source_ranging()` and `set_measurement_ranging()`, the output
  off: every one of `RANGES`, held and as auto range's lower limit, and
  a measurement's auto range mode and threshold, read back as set; a
  held range turns auto range off.  `*RST`'s values (`RESET_*_RANGING`)
  are what `RANGe:AUTO:LLIMit? DEF` and `RANGe:AUTO:THReshold? DEF`
  answer.
- A held 0.2 V measurement range at a 2 V limit, and a 100 uA current
  measurement range with a 1 mA current source, are taken with no error.
- `set_integration()` at 60 Hz: 0.00048, 1, 10 and 120 PLC read back as
  set, `APERture?` answering 8 us, 16.7 ms, 167 ms and 2 s; auto aperture
  read back; the SMU set 130 PLC to 120 without an error, which the
  driver refuses.  The SMU answers `NPLCycles? MIN` and `MAX` 0.00048
  and 120 at 60 Hz.
- A source range held below the level sets the level to the range's
  most: 1 V in the held 0.2 V range read back as 0.21 V.
- `set_resistance()`, the output off: the manual and automatic modes,
  offset compensation, a held range and auto range limits read back as
  set, the limits raised from 2 to 2 kohm to 20 kohm to 200 Mohm without
  an error.  The SMU refuses a lower limit above the upper (-221).  With
  the resistance enabled, the automatic mode set the source to a current
  at a 2.1 V limit, the output off.
- `limited()`, the output open: a 1 mA current source at a 2 V limit is
  limited (2.0 V measured), a 0.5 V voltage source at a 1 mA limit is
  not.  With remote sense on and the sense terminals open, the 1 mA
  source measured 2.0 V, at its limit, with no error.
- A 2 mA current source at a 20 mV limit: turning the output on was
  refused (-222, "Data out of range; Source current level").
- The command, the output open: `status`; `measure-resistance` with its
  defaults (4-wire, the sense terminals open), with `--two-wire
  --offset-compensation --voltage-range 2`, and with `--count 0` and
  `--count 100` ended by SIGINT: each reading at the 2 V limit marked
  `limited` and left out, the summary printed, the output off after;
  `--count 100` ended by SIGINT printed `interrupted`.  With offset
  compensation at the limit, a reading answered no resistance.
- `set_triggering()`: a TIMer source, a BUS source, a delay and counts
  read back as set.  The SMU answers `TIMer? MIN` and `DEFault` 20 us
  (the reference: 10 us) and refuses 10 us (-222); it took an arm count
  of 50000 times a trigger count of 3 without an error.
- `acquire()` at a 0.5 V source, the output open and off before: 5
  readings on a 50 ms TIMer in 0.31 s, each 0.499999 V, the output on
  after.  Started with both actions (`INITiate`), the same returned 0 V
  readings: the source's action output its triggered level, 0 V.
- Two BUS triggers (`trigger()`) to the measurement, then `fetch()`: two
  readings; `abort()` of a measurement waiting for a BUS trigger: no
  error.
- `SOURce:VOLTage:POINts? MAX` answers 2500.
- `sweep()`, the output open, a 1 mA limit: a logarithmic double sweep
  down from 1 V to 0.1 V in 4 points, its range fixed, returned 8
  readings, 1, 0.464, 0.215, 0.1, 0.1, 0.215, 0.464 and 1 V, no error.
  The SMU took a logarithmic spacing with a start of -0.1 V and a stop
  of 1 V without an error, which the driver refuses.
- `sweep()` of a list, 0.2, 0.4 and 0.3 V, right after the double sweep:
  3 readings, at the levels in turn; `SOURce:LIST:VOLTage?` answered the
  list.
- `set_pulse()` (no delay, 1 ms wide) and `set_triggered_level()` read
  back as set; with the pulse, a sweep from 0.25 V to 1 V in 4 points at
  0.01 PLC, measured 0.5 ms after each trigger, returned 0.250, 0.500,
  0.750 and 1.000 V, no error.
- The function not selected, the output on as a 0.5 V source at a 1 mA
  limit: its mode (`FIX`, and `SWE`), limit (0.5 V) and level (10 uA)
  were taken with no error, the function still `VOLT`, the output on
  and measuring 0.5 V.  `SOURce:FUNCtion:MODE CURR` then: no error, the
  output still on (the SMU does not turn it off), the level 10 uA, the
  limit 0.5 V, 0.5 V measured, the new limit, not the 1 V the current
  source had before.
- `RESistance:MODE AUTO` sent with the resistance enabled already, a
  0.5 V source, the lower limit 2 kohm, the output off: the SMU set the
  source at once, a current of 10 nA at a 2.1 V limit, the output still
  off, no error; enabling the functions again changed nothing.
- `ARM:SOURce AINT` and `ARM:COUNt 1`: no error, both actions' arm
  source `AINT` and count 1 read back.  With an arm count of 3 left,
  `sweep()` of 0 V to 1 V in 5 points at a 1 mA limit returned 5
  readings in 1.2 s, no error, the output on after.
- The same sweep at 100 PLC with `timeout_s` 3: TimeoutError after
  3.5 s, then the output off, `*OPC?` answered at once, no error
  queued, nothing logged.

## To check

- A transient at the output as the source function is selected with
  the output on (needs a scope).
- What the SMU does with the output on at a level and limit outside its
  DC envelope, such as 20 V at a 3 A limit.
- Each measurement's status, `limited` and `overflow`.
- The timeout of a long sweep.
- A sweep stopped part way by Ctrl-C, and by `ABORt` or a device clear
  alone.
- A list sweep with the sweep's direction DOWN: whether the list heeds
  it (the reference does not say).
- `NPLC_RANGE` at 50 Hz.
- How long `MEASure?` takes at 120 PLC, with the resistance's auto range
  and offset compensation, against `measurement_timeout_s()`.
- A pulsed fixed source's peak and base, measured, and `status` with a
  pulse set.
- A pulse width not in 1 us steps: what the SMU sets.
- The pulsed source's 10 A range.
- The automatic resistance mode with the output on (its 2.1 V limit),
  and `measure-resistance --auto`.
- `measure-resistance` into a known resistor, 4-wire and 2-wire, with
  and without offset compensation.
