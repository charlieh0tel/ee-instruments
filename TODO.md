# To do

## Review of 2026-12-21

Findings of a review of main at 459ad4c, each checked against the code,
the most severe group first.
Line numbers are that commit's.  "Needs hardware" marks one whose effect
turns on what the instrument does.

### 1. Safety: can leave an instrument or a device under test in a bad
state, as the code reads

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
- `scpi.FLOAT` parses with `float`: nan, inf and `1_0` pass (304).

### 5. Documents and the repository

## Backlog

- hp_4263b `verify-standard`: a known resistor across frequencies and
  ranges against its DC value.
- hp_8560e: a verb that writes a flatness image to the analyzer, which
  overwrites its calibration memory.  Undecided.  What is known of the
  write is under "Not tried" in docs/testing/hp_8560e.md.
- HP 34970A.
- hp_e4418b: the channel and window limits, and the duty cycle.
- cal_rf_sensor: the tracking generators of the 8560E and the SSA3000X
  Plus as sources.  The 8560E's level is specified to +/-3.25 dB
  (08560-90171, p. 80), the SMB100A's to 0.5 dB up to 3 GHz.
- siglent_ssa3000x: the vector network analyzer, distance to fault, modulation analysis, the real-time and EMI modes,
  limit lines, the measurements of the guide's 4.9 (channel power and
  the like), and the analyzer's noise for `danl` and `phase_noise`
  (an `AnalyzerNoise`, with commands for them as hp_8560e's).
- ci: when the `audit-ignores` job fails, pillow has a fixed release:
  `uv lock --upgrade-package pillow`, then drop `--ignore-vuln
  GHSA-rr9w-vmjp-9cg9` from the audit command in ci.yml.
- scpi: whether opening an instrument should send a device clear and
  read the error queue, which empties it, at all.  Undecided.  The clear
  ends a measurement in progress (`tic_setup --channel` on a 53230A;
  hp_33120a, Bench below), and check_instruments opens every instrument of
  the settings.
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
- PyPI: not published.  First: the scripts' names, versions from tags, a
  wheel of src/ only.
- measure_power: warn of a reading at 10 dB or less above the sensor's
  `min_dBm`, cal_rf_sensor's margin, taken without `--zero`; it cannot know
  of a zero made from the front panel.  `--zero` zeroes once, however many
  `--readings`.

## hp_8753d: the HP 8753D

What has been tried is in docs/testing/hp_8753d.md. P is
the Programmer's Guide (08753-90256), U the User's Guide (08753-90257), S
the Service Guide of Option 011 (08753-90406), by PDF page; F is 8753D V6.14
firmware analysis. P lists every mnemonic hp_8753a sends but `PEEK` and
`PEEL`, which are in S (275).

The analyzer to be tried is firmware 5.48, to be upgraded to 6.14
(08753-90393), with Option 010, Option 002 to be added; there is none with
Option 006. P is
of July 1997 and may list commands 5.48 has not.

Each a PR:

1. The serial number, by `OUTPSERN` where the firmware has it, checked by
   `cal-restore`: `IDN?` answers 0 for it.
2. `cal`, now a response calibration only: the load takes STANA after its
   class (P 135), which an 8753A's sequence does not send.  A calibration
   sequence is valid for one kit (P 44), so only for kits whose classes are
   known.
3. Learn strings: the model and firmware revision kept beside a state
   saved, and `restore-state` of another's refused unless `SELL` (P 73)
   selects that revision.
4. Harmonics, second and third, with Option 002 (`HARMSEC`, `HARMTHIR`,
   `HARMOFF`, P 30); without it, refused by name.
5. Then, as wanted: registers 1 to 31 (`SAVEREG`, P 66), port power and
   ranges (P 62), interpolated correction (`CORI`, P 50), the fast
   transfers (`OUTPDATF`, P 75), TRL.

At the analyzer: the EEPROM backup to disk (S 102), before the upgrade;
`touchstone`, uncorrected; after the upgrade, `dump-eeprom`, `dump-rom` and
`dump-ram` again.

To find out there: from which revision `OUTPOPTS` is answered (5.48 has it
not); `TESS?`, which is 1 on a standard analyzer (P 111); which kits 5.48
has; whether error 11 is still the only caution that is no refusal; the
classes of each built-in kit; where 5.48 keeps the correction constants of
service tests 53 and 54, 0 in its EEPROM where 6.14 has them.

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
- cal_rf_sensor: `--siggen hp33120a` and `keysight33500b`, the 8482A at
  100 kHz to 10 MHz ("To check" in docs/testing/hp_33120a.md and
  keysight_33500b.md).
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
  tiny_gtc `read --gate 10 --timeout 2`, which fails only once the late
  reading has come, and a `read` after it in step.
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
- firmware_update: the exact answers to `DIAG:UPD:START?` and
  `DIAG:UPD:FIRM:ERR?`, at the next update of any model: other than `+1`,
  and `No Error` with or without a 0 before it, they are refused.
- firmware_update: the calibration unlock on a 33512B whose calibration
  security is on (`CAL:SEC:STAT?` answers 1): with `--code`, unlocked
  first and locked again before the restart; without, refused.
- keysight_33500b: that the 33512B takes `VOLT:LOW` and `VOLT:HIGH` with
  7 decimal places (`LEVEL_DIGITS`) and queues no error.
- hp_436a: `zero_meter()` with no power, which needs status T or U, and
  with power applied, a TimeoutError.
- keysight_mso: `acquire`.
- keysight_mso: `save-mask` and `restore-mask`, as docs/testing/keysight_mso.md
  lists.
- tic_setup: the counter's input impedances set first, before the scope
  measures the lines.
- keysight_b2901a: the transient of section 2 above, with a scope; how
  long a sweep and `MEASure?` take at 120 PLC.
- keysight_mso: `wgen_arb()`'s level order, and the waveform generator's
  range of levels.
- hp_8560e: Ctrl-C in a long sweep, on the 82357 and through the E5810A:
  whether the device clear is taken at once, or the gateway stays busy
  until the read it was left with times out.
- hp_8560e: `AT AUTO;` then `RL`, from a manual attenuation.
- hp_8560e: `SRCTKPK` in zero span at 30 ms and at 31 ms: that the
  analyzer refuses the first only, as `tracking-peak` does.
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
- hp_34401a, keithley_2015: an overload of either sign reads `none`, and
  leaves no error queued; `statistics` with one among the readings.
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
