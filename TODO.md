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
- hp_8560e: `take_sweep()` (1272) handles only `TimeoutError`.

### 2. Safety: the same, if the instrument does what is feared (needs
hardware)

- keysight_b2901a, needs a scope: a transient at the output as
  `set_source()` or a sweep selects the other function with the output
  on.

### 3. Measurement validity: wrong or lost data, with no sign

- keysight_mso `Preamble.volts()` (`keysight_mso.py:489-497`): the
  hole and clipped codes of `:WAVeform:DATA` are scaled as volts, with
  nothing to mark them.  The mask counters are three queries of a
  running test (1269).
- tiny_pfa `LineClock` (`tiny_pfa.py:232-277`): one lost line is never
  reported (two or more are: two gaps of 0.30 s at 0.1 s a line, 0.3 s
  apart, gave one gap row of 4); a device slow against the host gives a
  false gap.
- phase_noise: `AnalyzerNoise.clipped()` (664-671) misses a level held
  a few trace steps above the bottom edge; six such readings are in
  `noise_floors/8560E_SN3517A01898_20261214_danl.json` as unbounded.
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
- `units.arguments()` joins a negative number to a flag before it
  (90-110); no command has one today.
- `except BaseException` at `hp_8560e.py:1143`, 1368, 1832.
- `scpi.FLOAT` parses with `float`: nan, inf and `1_0` pass (304).

### 5. Documents and the repository

- `ci.yml` calls a reusable workflow at a tag.
- `rf_sensor.RF_SENSORS` and `hp_8560e.CAL_BACKUPS` are relative to the
  checkout: wrong from a wheel.

## Backlog

- hp_4263b `verify-standard`: a known resistor across frequencies and
  ranges against its DC value.
- Calibrations and fixtures saved and loaded as hp_8753a and hp_4263b
  do: hp_436a's sensor cal factors, hp_8560e's flatness correction,
  keysight_mso's setups and masks.
- HP 34970A.
- hp_e4418b: the channel and window limits, and the duty cycle.
- cal_rf_sensor: more generators.  hp_33120a and keysight_33500b: their
  level into 50 ohm, and their lowest frequency against the sensor's.  The
  tracking generators of the 8560E and the SSA3000X Plus.
- siglent_ssa3000x: the vector network analyzer, distance to fault, modulation analysis, the real-time and EMI modes,
  limit lines, the measurements of the guide's 4.9 (channel power and
  the like), and the analyzer's noise for `danl` and `phase_noise`
  (an `AnalyzerNoise`, with commands for them as hp_8560e's).
- ci: when the `audit-ignores` job fails, pillow has a fixed release:
  `uv lock --upgrade-package pillow`, then drop `--ignore-vuln
  GHSA-rr9w-vmjp-9cg9` from the audit command in ci.yml.
- scpi: whether opening an instrument should send a device clear and
  read the error queue, which empties it, at all.  Undecided.  The clear
  ends a measurement in progress (tic_setup, section 3 above; hp_33120a,
  Bench below), and check_instruments opens every instrument of the
  settings.
- check_instruments: instruments checked in parallel, one at a time for
  each gateway or host, so that a run with several timeouts does not
  take their sum.  Undecided.  Instruments behind one E5810A share its
  bus, and a read that times out leaves the gateway busy about 10 s.
- vxi11_link: whether `has_listener()` should lock the gateway: another
  client using the bus between its commands could change the answer, or be
  disturbed.
- check_instruments: whether it returns GPIB instruments to local at the end,
  and whether a table of the settings it does not know fails or is skipped.
  Undecided.
- hp_34401a: whether `statistics` prints when the math is off.  Undecided.
- hp_5334: `overflow` against `none`, one word for both.  Undecided.
- tiny_gtc: the setting options moved to a `configure` verb, and `--timeout`
  covering all the readings.  hp_53132a and keysight_53230a: `configure`.
  Undecided.
- hp_8662a: whether `output on` is refused after opening, when the level is
  not known.  Undecided.
- hp_8753a: a noise-floor verb: both ports loaded, A and B in dBm for each IF
  bandwidth, the source on and at minimum.
- labjack_t7: the stream rate check with settling set.
- hp_8560e: `peak_tracking()` returns normally where the analyzer refuses
  `SRCTKPK`, which lists no error (docs/testing/hp_8560e.md, "Not tried").
  Check the span, the traces and the sweep before it is sent.
- PyPI: not published.  First: the scripts' names, versions from tags, a
  wheel of src/ only.
- measure_power: warn of a reading at 10 dB or less above the sensor's
  `min_dBm`, cal_rf_sensor's margin, taken without `--zero`; it cannot know
  of a zero made from the front panel.  `--zero` zeroes once, however many
  `--readings`.

## hp_8753d: the HP 8753D

Planned; the analyzer is not on the bench yet.  P is the Programmer's
Guide (08753-90256), U the User's Guide (08753-90257), S the Service Guide
of Option 011 (08753-90406), by PDF page; F is 8753D V6.14 firmware
analysis.  P lists every mnemonic hp_8753a sends but `PEEK` and `PEEL`,
which are in S (275).

The analyzer to be tried is firmware 5.48, to be upgraded to 6.14
(08753-90393), with Option 010, Option 002 to be added; there is none with
Option 006.  Before the upgrade: the EEPROM backup to disk, `dump-eeprom`,
and what is asked under "To find out there"; after it, the same again.  P is of July 1997 and may list
commands 5.48 has not.

Each a PR:

1. Refactor: hp_8753a's language, class and verbs to a shared `hp_8753`,
   the limits that differ made class data (the most limit segments, the
   kits, the registers, the memories, now module constants), hp_8753a
   what is left.  No change in what is sent.
2. `hp_8753d`, a command and settings table of its own, since both
   analyzers may be on one bus:
   - 30 kHz to 3 GHz, 6 GHz with Option 006 (U 459), by `OUTPOPTS` (P 31),
     so that 6 GHz needs no change here, only trying;
     power -85 to +10 dBm (U 49), where P 62 has +20; IF bandwidth to
     3700 Hz (P 50); 18 limit segments (P 71), not 15.
   - `status`: `OUTPOPTS` and `OUTPSERN` (P 31).  The serial number, where
     the firmware has it, is checked by `cal-restore`; `IDN?` answers 0
     for it, as an 8753A's does.
   - opening refuses another model's `IDN?` answer.
3. `dump-eeprom`, by `PEEL`, `PEEK` and `OUTPACTI` as on the 8753A:
   - 8192 bytes, byte n the low byte of the word at 0x500000 + 2n (F), some
     15 minutes at the 8753A's 0.11 s a byte;
   - first, that 5.48 has it there too: the option mask's three copies
     (bytes 0 to 2) agree, and the serial number (bytes 3 to 12) is
     `OUTPSERN`'s (5.34 and later); else nothing more is read.  The Service
     Guide's option flags, 0x500172 and 0x500178 (S 120), are within it;
   - only addresses in the table of memories are asked for: `PEEL` moves
     one in a gap to the nearest range it takes and reads there, with no
     error (F).  0x400000, 0x600000 and 0x700000 are I/O or not known;
   - `POKE`, which writes, is never sent.
   `dump-ram`: the CMOS RAM is at 0x200000, 512 KB, or 2 MB if EEPROM byte
   0xDD is not 0 (F): 8 or 32 hours at that speed.  So a range of it, not
   the whole, unless a faster read is found.  What changes as the firmware
   runs is not known; the sweep is held, as on the 8753A.
4. Kits: 3.5 mm C and D, 2.4 mm, 2.92 mm and TRL (P 52, 81).  `CALK35MM`
   is the 85033C on an 8753D (P 81).  A calibration sequence is valid for
   one kit (P 44), so `cal` takes only kits whose classes are known.
5. Learn strings: the model and firmware revision kept beside a state
   saved, and `restore-state` of another's refused unless `SELL` (P 73)
   selects that revision.
6. Harmonics, second and third, with Option 002 (`HARMSEC`, `HARMTHIR`,
   `HARMOFF`, P 30); without it, refused by name.
7. Then, as wanted: registers 1 to 31 (`SAVEREG`, P 66), port power and
   ranges (P 62), interpolated correction (`CORI`, P 50), the fast
   transfers (`OUTPDATF`, P 75), TRL.

At the analyzer, first:

- its options, serial number and firmware revision, from the display at
  power on;
- its HP-IB address, not the 8753A's: both are 16 when shipped;
- the EEPROM backup to disk (S 102), before anything else;
- `identify`, `errors`, `status`, then `trace` and `touchstone`, uncorrected.

To find out there: from which revision `OUTPOPTS` is answered; `TESS?`
with Option 011, which is 1 on a standard analyzer (P 111); which kits
5.48 has; whether
error 11 is still the only caution that is no refusal; whether an unknown
mnemonic queues an error; the classes of each built-in kit.

## Bench

- The verbs `reset` and `preset`, on each instrument that has them, with
  nothing connected that depends on its settings.
- The verbs `query`, `send` and `clear`, on a SCPI instrument, an 8560E, an
  8753A and a 5334.
- bjt: the "Not tried" list of docs/testing/bjt.md.
- bjt: NPN or PNP chosen on the command line, once some devices are
  measured.
- siglent_spd1000x: the "Not tried" list of
  docs/testing/siglent_spd1000x.md.
- siglent_ssa3000x: the "Not tried" and "To check" lists of
  docs/testing/siglent_ssa3000x.md.
- noise_marker: `marker HZ --noise --count N`: a failure midway, on the
  8560E and the SSA3000X Plus; an average type other than log power, on
  the SSA3000X Plus.
- hp_8560e: the mixer level check at 103 MHz.
- fm off on the SMB100A and the 8662A/8663A.
- hp_8662a: which code turns the modulation off on an 8662A, `M0`
  (zero), as `set_fm_off()` sends, or `MO` (letter), as the quick
  reference guide prints.
- hp_8662a: that an 8663A's answer to MS has the manual's form,
  "SS,HHH,M" (`status()`).
- cal_rf_sensor: the POWER REF step; `--siggen manual` with a person setting
  the generator, with the POWER REF step, and with fewer frequencies than
  levels.
- 8481H SN2703A13236: inspect its connector.  Its error above 13 GHz changes
  by up to 0.7 dB from one connection to the next
  (`rf_sensors/sensors/8481H_SN2703A13236.toml`).
- cal_rf_sensor: the four sensors on the HP 8663A read by the E4418B, the one
  pair of generator and meter with no runs.  The 8663A is away for repair.
- The SMB100A's level: above 4.2 GHz the E4418B's runs of December 2026 read
  0.10 dB higher than the 436A's of May 2025
  (`rf_sensors/comparison/`).  A run on the 436A now tells the meter from the
  generator and the sensors.
- hp_8560e: flatness with the E4418B: the SMB100A into the splitter's port S,
  the 8482A on port 1, the 8560E's input on port 2.
- hp_8560e: `measure-flatness`: how far the peak is read from the
  generator's frequency, at 2 MHz and at 2.89 GHz, against
  `PEAK_OFFSET_HZ` (15 kHz); that the marker reads in steps of 1/60 dB at
  1 dB a division, as firmware 971024 has it (level_to_trace_value, 0x32A2:
  60 units a division), and that every peak is within the 10 dB shown.
- hp_e4418b: the "Not tried" list of docs/testing/hp_e4418b.md.  First:
  averaging, resolution and preset.
- hp_8662a: that a level (AP) turns the output on after AO, and that the
  same level sent again changes nothing.
- hp_53132a and keysight_53230a commands: `status`, `read --timeout`;
  tiny_gtc `read --timeout`, which asks neither gate nor count.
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
  reads the drive).
- firmware_update: the calibration unlock on a 33512B whose calibration
  security is on (`CAL:SEC:STAT?` answers 1): with `--code`, unlocked
  first and locked again before the restart; without, refused.
- keysight_33500b: that the 33512B takes `VOLT:LOW` and `VOLT:HIGH` with
  7 decimal places (`LEVEL_DIGITS`) and queues no error.
- keysight_mso: `acquire`.
- tic_setup: the counter's input impedances set first, before the scope
  measures the lines.
- keysight_b2901a: the transient of section 2 above, with a scope; how
  long a sweep and `MEASure?` take at 120 PLC.
- keysight_mso: `wgen_arb()`'s level order, and the waveform generator's
  range of levels.
- hp_8560e: `AT AUTO;` then `RL`, from a manual attenuation.
- hp_8560e: of the tracking generator and normalization, the list
  under "Not tried" in docs/testing/hp_8560e.md.  First: whether
  `SRCPSWP` with a range turns the power sweep on, how long `SRCTKPK`
  takes, and what `AUNITS?` answers with normalization on.
- scpi: behind a gateway, stale output is read only if a serial poll shows
  MAV: that each instrument sets it with output waiting, and an old reading
  left unread by a 53132A is dropped.  Not known of any; opening the E3631A
  and the 2015 so is not tried.
- hp_4263b: after `measure()`'s `TRIG:SOUR INT`, that the display
  updates and `*OPC?` answers while it measures.
- tiny_pfa: a new `tiny_pfa log` with the stricter line form, and its lock.
- check_instruments: the "Not tried" list of
  docs/testing/check_instruments.md.  First: a GPIB instrument cabled but
  switched off; the 33512B at its driver's own timeout; the table after a timeout behind
  the gateway, now waited for; two tables with one address.
- hp_34401a: `statistics`, not tried on the meter: on, off, printed
  before and after readings, and `status`, on a 34401A and the 34461A
  (`CALC:STAT?`, `CALC:FUNC?`).
- hp_34401a: `high-impedance`, not tried on the meter: on at auto range
  and with another function selected, refused at the 100 V range, off.
- keithley_2015: `distortion`, not tried on the meter: each kind, then
  `read`; the highest harmonic, a shaping filter, both cutoffs;
  `--fundamental acquire` with no signal.
- keithley_2015: `fundamental`, not tried on the meter: a frequency,
  `acquire` and `auto`, in the distortion function and out of it;
  printed after each and after a reading with `auto`.
- keithley_2015: `status` in the distortion function, not tried on the
  meter: each kind, a cutoff on and off, autozero and the triggering
  there.
