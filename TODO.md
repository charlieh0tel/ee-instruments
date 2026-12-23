# To do

## Review of 2026-12-21

Findings of a review of main at 459ad4c, each checked against the code,
the most severe group first.
Line numbers are that commit's.  "Needs hardware" marks one whose effect
turns on what the instrument does.

### 1. Safety: can leave an instrument or a device under test in a bad
state, as the code reads

- firmware_update (`firmware_update.py:190-201`): with calibration
  security unlocked, only `UpdateError` locks it again; Ctrl-C, a timeout
  or a `ValueError` (line 221) leaves it unlocked, with no
  `DIAG:UPD:STOP`.  The module docstring says otherwise.  A timeout of
  `DIAG:UPD:FIRM:PROG?` (237) ends the host side with no `DIAG:UPD:REB`.
  Ready and verified are substring tests (215, 232).
- hp_4263b `enable-option`, `disable-option` (`hp_4263b.py:1020`,
  `write_eeprom()` at 968): the EEPROM is written without a check of the
  firmware revision, of the EEPROM's own serial number field against
  `*IDN?`, or that the words replaced hold a known option flag.  The
  layout is firmware 1.06's.  The address and the word go in one `set()`
  with one error check (997-1000).
- hp_8560e_flatness `measure()` (`hp_8560e_flatness.py:455-476`, 521)
  and cal_rf_sensor (`cal_rf_sensor.py:60-69`, 111-129): the sensor's
  `max_dBm` is not checked before RF reaches it; measure_power does
  (`measure_power.py:110`).  The peak is checked against the reference
  level only after RF is on (537).
- cal_rf_sensor: RF is on before the first `set_frequency()`
  (187-193); the `finally` that turns RF off starts after the reset and
  preset (233-238); an empty plan exits 0.
- analog_discovery_3:
  - `set --help` and function_generator_cli's docstring say the output
    stays on or off (`function_generator_cli.py:13`, 113); the command's
    `set` starts it (`analog_discovery_3.py:1050`).
  - A NaN offset passes the checks written as `abs(x) + a / 2 > most`
    (`function_generator.py:159-163`, `analog_discovery_3.py:897-900`,
    `keysight_33500b.py:176-180`); on the 33500B two commands are sent
    before the refusal.
  - `start_scan_drive()` (706-747) cleans up only after `drive.check()`
    fails; a `DwfError` or Ctrl-C before the trigger leaves W1, W2 and
    the clock driven.
  - `open()` (548-555): a failure after `dwf.open()` leaves the handle
    open.
- hp_8560e:
  - `measure-phase-noise` (2178-2271) has no `_preset_after()`: the
    analyzer is left at manual attenuation, 0 dB included, also after an
    error.  `take_sweep()` (1272) handles only `TimeoutError`.
  - A validation failure in `measure-danl` or `measure-floor` presets
    the analyzer (2458, 2506; `danl.check()` runs inside).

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

- hp_8753a with the time-domain transform on: `frequencies_hz()`
  (`hp_8753a.py:1681-1688`), `trace` (2666) and `touchstone` (2548-2606)
  write seconds as Hz; `cal-restore` (2408) sends the start and stop as
  times.  None reads `TIMDTRAN?`.
- hp_8753a `cal-restore` (2391): the 8753A answers serial number 0, so
  the model and serial check is the model's only.  A one-port Touchstone
  file is written under an S option line for any measurement (2558).
  `--calibration FILE touchstone` never opens the file (2904).
- keysight_mso `Preamble.volts()` (`keysight_mso.py:489-497`): the
  hole and clipped codes of `:WAVeform:DATA` are scaled as volts, with
  nothing to mark them.  `waveform_data()` (1516), `load_setup()` (914)
  and `load_mask()` (1251) query outside `_answered()`.  The mask
  counters are three queries of a running test (1269).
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
- tiny_pfa `LineClock` (`tiny_pfa.py:232-277`, `record()` 364-373): a
  gap row is written about `HOLD_S` after the gap, where
  tiny_pfa_analysis (94-109) fills the samples; one lost line is never
  reported; a device slow against the host gives a false gap.  After a
  read timeout mid-line the tail can match `LOG_LINE` (208-218).  A log
  resumed after a port loss has no identity check (420-447).
- analog_discovery_3 `acquire()` (`analog_discovery_3.py:790-793`,
  `dwf.py:212-214`): an int range or offset is passed as a C int where
  the library takes a double.  The fake hides it
  (`tests/fake_dwf.py:105`).  An auto-timeout record gets a trigger's
  time axis (813-829); `acquire FILE` opens the file after the record
  (1041).
- hp_8560e `measure-phase-noise` (`hp_8560e.py:2267`): the run is
  written with `write_text`, over a file there.  `integrals()` is called
  after the run (2246-2267, `phase_noise.py:1864-1870`): limits between
  two points raise and the run is lost.
- phase_noise: `AnalyzerNoise.clipped()` (664-671) misses a level held
  a few trace steps above the bottom edge; six such readings are in
  `noise_floors/8560E_SN3517A01898_20261214_danl.json` as unbounded.
  The sweep count and cross-check use the RBW asked for, the reduction
  the RBW read back (1775-1813).
- danl: a frequency moved clear of a harmonic can leave the range asked
  for (304-316); the file does not record a retry's move (515-548).
- config (`config.py:79-82`): a `--config FILE` that does not exist is
  a file with no settings, so hp_4263b measures with no fixture check
  and analog_discovery_3 takes the only device.
- labjack_t7 `stream` (`labjack_t7.py:1107`): the CSV header has the
  scan rate asked for, not the device's (50001 against 50251 in
  docs/testing), and no negative channel (938).
- hp_4263b:
  - An interrupted `calibrate` leaves correction on with old and new
    standards (1086-1099); the file is opened after the standards are
    done (1248-1261).
  - A file with OPEN_SHORT_LOAD and no LOAD data restores REFL3
    unchecked (606-636, 915).  A LOAD frequency given twice keeps its
    first place (1096-1099).
  - `read_open_short()` has no `finally` (863-871).  `measure()` leaves
    `TRIG:SOUR BUS`.
- canfd_trigger_check: a BRS trigger with no one-bit pulse in the next
  10 data bits is classed wrong (446-449, 464-470); the 95 percent bound
  leaves out ambiguous segments (578-582); `suggest` can print a window
  the eye test refuses (685-800).
- canfd_frame_gen: `--no-brs --bad-crc` fails with "'crcdel' is not in
  list" (433); `--no-brs --dip` injects nothing (263-267).
- canfd_eye_test: `--verify` returns 0 having compared nothing when no
  file matches the pattern (302-317).
- tic, tic_setup: `configure()` with no reference sends `*RST`, which
  on a 53132A turns automatic timebase selection on (`tic.py:265`,
  341-356); `tic_setup --channel` drops `--reference` and `--readings`
  unsaid (254-259), and the open's device clear can end a measurement
  (337); levels are measured before the impedance is set (322-326).
- hp_53132a `check_reference()` (91-93): a failed `CHEC ONCE` leaves
  the reference check off.
- dmm (`dmm.py:305-323`): an overload reading, 9.9e37, is returned as
  a number.
- measure_power, check_sensors: a missing check file, or another
  sensor's, passes with no warning, `--strict` too
  (`measure_power.py:80-89`, `check_sensors.py:232-239`); a NaN cal
  factor is trusted (`check_sensors.py:159-203`).
- hp_436a: `zero_meter()` (233-242) and the settle (252-262) test the
  mantissa only; `parse_message()` takes malformed numbers (194).  Needs
  hardware.
- calibration_kit (148-157): `[standard.1]` and `[standard.01]` are
  one standard, the other dropped.
- calibration_file (76-82): written by `json.dumps`, which writes NaN
  its reader refuses; the other formats use `json_fields.dumps`.
- tiny_gtc: `read --frequency` without `--function` is ignored
  (352-356); the flush stops at 0.5 s of quiet (310-315).
- cal_rf_sensor: the run's `.toml` records every level, not those
  measured (163).  hp_8662a rounds the level after the checks (85).
- `rf_sensors/runs/sensor_plot.py:13`, `rs_vs_hp.py:32`: `read_csv`
  without `comment="#"` cannot read a CSV cal_rf_sensor writes now.
  Both are unannotated and outside mypy; `rs_vs_hp.py:11` has
  `[a-zA-Z9-9]`.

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

- Site addresses in `cal_backups/` notes: 53132A, both 8560E, T7.
  A home path in `.claude/skills/canfd-eye-report/SKILL.md:13`.  Serial
  numbers in README examples (354, 435).  `tests/test_imports.py:111`
  checks only `src/` and `bench/`.
- Four `cal_backups` files have no SHA-256 in their notes: the 53132A
  and 53230A `.bin`, the 4263B fixture JSON, the 8560E cal data JSON.
- README: line 213 names a DANL file of 20261215, the file is 20261214;
  35 and 260 say a command has its module's name, scpi_command's is
  `scpi`; 242 says this package's readers skip the revision comment.
- `dwf.py:10` says the ctypes types are given explicitly.
  `danl.py:28-30` contradicts 78-81.  `hp_8753a.py:2542`, 2695.
  `dependabot-automerge.yml:1` says actions are pinned by SHA.
- `ci.yml` has no `permissions:` and calls a reusable workflow at a
  tag.  The commit hook and shellcheck run nowhere in CI.
- `rf_sensor.RF_SENSORS` and `hp_8560e.CAL_BACKUPS` are relative to the
  checkout: wrong from a wheel.
- "Grey" in the eye report; "afterwards" in hp_8753a and keysight_mso.

## Backlog

- Issue #301, a shape per instrument class: function generators and
  oscilloscopes done; multimeters, counters, signal generators left.
- hp_4263b `verify-standard`: a known resistor across frequencies and
  ranges against its DC value.
- Calibrations and fixtures saved and loaded as hp_8753a and hp_4263b
  do: hp_436a's sensor cal factors, hp_8560e's flatness correction,
  keysight_mso's setups and masks.
- HP 34970A.
- ci: when the `audit-ignores` job fails, pillow has a fixed release:
  `uv lock --upgrade-package pillow`, then drop `--ignore-vuln
  GHSA-rr9w-vmjp-9cg9` from the audit command in ci.yml.

## Bench

- hp_8560e: flatness with the ZFRSC-42; the mixer level check at
  103 MHz; `measure-flatness` has not run on an analyzer.
- labjack_t7: DAC1; the external clock.
- tiny_gtc: `readings()` with no signal, for the timeout fix.
- hp_8753a: the "Still to check" list of docs/testing/hp_8753a.md.
- e5810a: an abort through the gateway.
- hp_33120a: whether the device clear on opening ends a burst holding
  the output off.
- firmware_update: `--usb` (PR #298); the calibration unlock.
- keysight_mso: `acquire`.
