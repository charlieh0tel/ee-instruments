# To do

## Review of 2026-12-21

Findings of a review of main at 459ad4c, each checked against the code,
the most severe group first.
Line numbers are that commit's.  "Needs hardware" marks one whose effect
turns on what the instrument does.

### 1. Safety: can leave an instrument or a device under test in a bad
state, as the code reads

- firmware_update: ready and verified are substring tests
  (`firmware_update.py:215`, 232).  Needs the instrument's exact answers.
- hp_8560e_flatness `measure()`: the peak is checked against the
  reference level only after RF is on (537).
- hp_8560e: `take_sweep()` (1272) handles only `TimeoutError`.

### 2. Safety: the same, if the instrument does what is feared (needs
hardware)

- keysight_b2901a, needs hardware:
  - `source_commands()` (`keysight_b2901a.py:719-732`), and the sweeps
    (749, 774): the function is switched before the new limit and level
    are sent, on an output that may be on.
  - `measure-resistance --auto` (1285-1301): the output goes on before
    the resistance function is enabled.
  - `sweep()` (1091-1106, `_run()` 1180): no cleanup on Ctrl-C, a
    timeout or an error; the output stays on.  Only the trigger layer is
    set (760, 779): an arm count left by `set_triggering()` repeats the
    sweep.
  - `measure-resistance` leaves remote sense on and the low terminal
    floating (1280-1285).  `measure()` (1085) keeps the default timeout
    whatever `--nplc`, and a timeout skips the device clear.
- hp_8560e `commands()` sends RL before AT (`hp_8560e.py:1063-1064`): the
  analyzer clamps the reference level against the old attenuation.
  Needs hardware.
- keysight_mso `wgen_arb()` (`keysight_mso.py:1301-1329`): HIGH is sent
  before LOW, with the output on; a level pair that crosses is refused
  part way.  Needs hardware.
- keysight_33500b (`keysight_33500b.py:199-204`): amplitude before
  offset on a live output passes through a waveform outside both
  (documented, to avoid -221).  Rounding admits a pulse under 16 ns
  (86-90).
- hp_8753a `define_kit()` (`hp_8753a.py:1209`, 2194-2199): `SAVEUSEK`
  goes in the same unchecked batch as the definition.  Needs hardware.

### 3. Measurement validity: wrong or lost data, with no sign

- hp_8753a `cal-restore` (2391): the 8753A answers serial number 0, so
  the model and serial check is the model's only: the serial number is
  in the EEPROM, which no query reads.  A one-port Touchstone file is
  written under an S option line for any measurement (2558).
- keysight_mso `Preamble.volts()` (`keysight_mso.py:489-497`): the
  hole and clipped codes of `:WAVeform:DATA` are scaled as volts, with
  nothing to mark them.  The mask counters are three queries of a
  running test (1269).
- hp_8560e_flatness:
  - `reduce()` (358-362, 383-399) binds readings to an image by serial
    number only: reduced twice, the correction is applied twice.
  - `measure()` (489-552) reads the marker at 10 dB a division, steps of
    0.167 dB, while a DAC count is 0.0105 dB.
  - The RF gain slope (245, 383) is outside the checksum and unchecked.
  - The peak is taken anywhere in the span (534-548).
  - `measure-flatness` (`hp_8560e.py:2648-2692`) writes the EEROM dump
    first and the readings last: a failed run loses its readings and
    blocks its rerun.  `reduce-flatness` (2581-2622) writes the table
    before `verify()`.  Outputs are checked with `exists()`, not opened
    with "x" (2560-2566).
- tiny_pfa `LineClock` (`tiny_pfa.py:232-277`): one lost line is never
  reported; a device slow against the host gives a false gap.
- phase_noise: `AnalyzerNoise.clipped()` (664-671) misses a level held
  a few trace steps above the bottom edge; six such readings are in
  `noise_floors/8560E_SN3517A01898_20261214_danl.json` as unbounded.
- danl: the file does not record a retry's move (515-548).
- hp_4263b: `measure()` leaves `TRIG:SOUR BUS`.
- tic_setup: the open's device clear can end a measurement (337).
- dmm (`dmm.py:305-323`): an overload reading, 9.9e37, is returned as
  a number.
- hp_436a: `zero_meter()` (233-242) tests the mantissa only.  Needs
  hardware.
- tiny_gtc: the flush stops at 0.5 s of quiet (310-315).

### 4. Command line

- An `EOFError` at a prompt is a traceback: `cli.REPORTED` lacks it
  (`cli.py:47`; hp_4263b 1236, measure_power 99, cal_rf_sensor 118).
- `SystemExit` with a message bypasses `cli.run()`: no command prefix,
  and Ctrl-C in `hp_8753a cal` exits 1, not 130 (`hp_8753a.py:2497`,
  2564, 2584, 2782-2874; `hp_8560e.py:2076`, 2300, 2415; `hpgl.py:502`).
- `_ask()` is in hp_4263b (1231) and hp_8753a (2833); the impedance
  constants in tic and tiny_gtc; a range check and `CHANNELS` in
  keysight_mso, units and canfd; `shown()` twice in labjack_t7; the
  short form in dmm and scpi.
- `tiny_pfa log` creates its CSV before it opens the port (415).
- `units.arguments()` joins a negative number to a flag before it
  (90-110); no command has one today.
- `except BaseException` at `hp_8560e.py:1143`, 1368, 1832.
- `scpi.FLOAT` parses with `float`: nan, inf and `1_0` pass (304).

### 5. Documents and the repository

- `ci.yml` calls a reusable workflow at a tag.
- `rf_sensor.RF_SENSORS` and `hp_8560e.CAL_BACKUPS` are relative to the
  checkout: wrong from a wheel.

## Backlog

- Issue #301, a shape per instrument class: function generators,
  oscilloscopes and multimeters (`configure`, `read`, `status`) done;
  counters, signal generators left.
  - hp_34401a's own verbs, one PR: statistics, high-impedance input.
  - keithley_2015's own verbs, one PR: distortion, fundamental, and
    `status` printing the distortion settings (it now refuses the
    distortion function).
- hp_4263b `verify-standard`: a known resistor across frequencies and
  ranges against its DC value.
- Calibrations and fixtures saved and loaded as hp_8753a and hp_4263b
  do: hp_436a's sensor cal factors, hp_8560e's flatness correction,
  keysight_mso's setups and masks.
- HP 34970A.
- A command that checks the instruments in the settings file are present:
  each configured resource opened and identified, the ones that do not
  answer listed.
- ci: when the `audit-ignores` job fails, pillow has a fixed release:
  `uv lock --upgrade-package pillow`, then drop `--ignore-vuln
  GHSA-rr9w-vmjp-9cg9` from the audit command in ci.yml.

## Bench

- hp_8560e: the mixer level check at 103 MHz.
- rs_smb100a: read its level limit over frequency and set
  `POWER_RANGE_DBM` from it; it refused +6 dBm where the driver allows
  14.
- labjack_t7: DAC1; the external clock.
- tiny_gtc: `readings()` with no signal, for the timeout fix.
- hp_8753a: the "Still to check" list of docs/testing/hp_8753a.md.
- e5810a: an abort through the gateway.
- hp_33120a: whether the device clear on opening ends a burst holding
  the output off.
- firmware_update: `--usb`, the write from a drive (a 33512B finds and
  reads the drive); the calibration unlock.
- keysight_mso: `acquire`.
