# siglent_ssa3000x

Tried on an SSA3021X Plus (firmware 3.2.2.6.3R16) over VXI-11
(`TCPIP::<host>::INSTR`), at commits 15a1ca9, c974f5a, 2efc617 and
85f963d, from the second with the tracking generator's output cabled to
the input.

## Works

- `*IDN?`, over VXI-11 and over the socket on port 5025 with a line feed
  ending each message: four fields, the model field `SSA3021X Plus`.
- `identify`.
- `errors`: printed nothing.
- `status`: printed every line.
- `reset`: returned, and `errors` printed nothing after.
- `sweep --center 100e6 --span 10e6 --reference-level -20`: printed a
  peak; the analyzer was left in single sweep (`:INITiate:CONTinuous?`
  answered 0).
- `peak` and `marker 100e6`.
- `trace`: wrote 751 points.
- `:DETector:TRACe1 POSitive` and `SAMPle` were taken, and answered `POS`
  and `SAMP`.
- `marker 100e6` twice running: the same value.  `marker 100e6 --noise`
  twice: -132.33 and -133.86 dBm/Hz (10 MHz span, reference level
  -20 dBm), and the detector after was normal, as the sweep had set it.
- `tracking-generator on --level -20`, then a sweep of 10 MHz to 2.1 GHz
  at a reference level of 0 dBm: -20.33 dBm at 300 MHz and -20.99 at
  1500 MHz.  With `--level -10`: -10.17 and -10.86 dBm.  After `off`:
  -64.31 dBm at 300 MHz, noise.
- `store-thru`, `normalize on` and a sweep: 0.0 dB at 300 MHz, a peak of
  0.05 dB, and `trace` wrote the column `amplitude_dB`.
- `normalize on --reference-level 5 --reference-position 50`: `status`
  read back 5.0 and 50.0.  50 is also the position after a reset, so
  that the position was set is not shown.
- `reset` with the generator on at -10 dBm: `status` then showed it off,
  its level -20 dBm, its offset 0 and normalization off, and 300 MHz read
  -62.78 dBm.
- At commit 2efc617, the generator at -10 dBm: a sweep, `store-thru`
  and `normalize on`, then `marker 300e6` 0.01 dB and `peak` 0.06 dB;
  `normalize off`, then -10.19 dBm at 300 MHz and `peak` -9.93 dBm; a
  second `normalize off` was taken.
- `normalize on|off`, the verb taking the sweep, at 300 MHz in a span of
  10 MHz, the generator at -10 dBm: `marker` -10.24 dBm; after
  `store-thru` and `normalize on`, 0.02 dB; after `normalize on
  --reference-level -10`, on already, 0.02 dB; after `normalize off`,
  -10.23 dBm; a second `normalize off` was taken.
- `store-thru`, the verb taking a sweep after (#449), the same setup, then
  `normalize on --reference-level -10`: `marker 300e6` 0.02 dB, with no
  warning; after `normalize off --reference-level 0`, -10.26 dBm.  No
  error was listed.
- `preamp on` and `off` (commit 85f963d): `status` showed each.  At
  100 MHz, span 10 MHz, reference level -50 dBm, attenuation 0 dB, the
  bandwidths coupled, the trace's mean was -97.56 dBm with the
  preamplifier off and -116.72 dBm with it on.
- No error was shown after any of these.
- `marker 100e6 --noise --count N`, no error listed: a span of 10 MHz, a
  reference level of -50 dBm, 0 dB, a resolution bandwidth of 100 kHz, the
  video bandwidth coupled, the preamplifier and the tracking generator
  off, the average type log power.  One reading (no `--count`) -145.05
  dBm/Hz; `--count 10` -146.57 (standard deviation 4.27 dB) and -145.74
  (3.28 dB); `--count 30` -145.72 (5.31 dB), the command taking 5.5 s.
  With `--vbw 1000`, `--count 5` -145.08 (0.59 dB).  The detector was
  `normal` after, as before.
- `marker 100e6 --count 3`, without `--noise`: refused, exit status 1.
- `:INSTrument EMI` chose the EMI measurement mode, in under 4 s;
  `:INSTrument?` then answered `EMI`, and `SA` in the spectrum analyzer.
- In the EMI measurement mode, `:INITiate2:CONTinuous OFF` and
  `:INITiate:IMMediate` started a single scan: 99 to 101 MHz, 9 kHz, 224
  points, 0.58 s at a dwell of 1 ms and 2.55 s at 10 ms.  With a generator at
  100 MHz the peak was 59.55 dBuV at -40 dBm and 79.40 at -20 dBm.
- `mode`, `mode emi` and `mode spectrum`; `preset`; in the EMI measurement mode
  `emi-status`, `emi-scan` with one detector and with three, `emi-trace`,
  `emi-meters`, `emi-meter`, `reset` and `errors`, and `sweep` refused.
- `emi-scan`, 9 kHz, 3 points in each: 85.4 dBuV at -20 dBm from the generator
  and 65.4 at -40 dBm.
- The trigger at external: a scan in the EMI measurement mode failed after 3 s
  and a sweep in the spectrum analyzer after 10 s, each naming the trigger's
  source; the analyzer still answered.
- `:CALCulate:METer:POWer?`, not in the guide but in the V6.3R16 firmware's
  command table: three levels in dBuV, those on the screen.
- The limit lines of the EMI measurement mode, by the commands the driver
  sends: a level of -47 dBm was drawn at 60 dBuV; points at -47 dBm failed and
  at -7 dBm passed, `:CALCulate:LLINe:FAIL?` answering 0 and 1 as the screen
  said "Limit 1 Fail" and "Limit1 Pass".
- `emi-limit-line`, `emi-limit-test` and `emi-read-meters`, the generator at
  100 MHz and -20 dBm, a peak of 84.8 dBuV: line 1 at 60 dBuV `fail`, at 100
  `pass`; points at 60 `fail`, at 100 `pass`, with no error; line 1 at 100 and
  line 3 with points at 60 `fail`.  Meters 1 and 3 read 85.49 and 85.48 dBuV,
  as on the screen, and with `--peak-hold` as its peak hold.
- In the modulation mode, a generator at 100 MHz, by commands not in the guide
  but in the V6.3R16 firmware's command table (`:READ:ADEMod?`,
  `:READ:ADEMod:AVG?`, `:CALCulate:IFBW:INDEx`, `:CALCulate:EQLPf:INDEx`):
  the results are the screen's.  FM at a rate of 1 kHz, IFBW 60 kHz:

  | low-pass | deviation set | deviation read | rate read | its "SINAD" |
  | --- | --- | --- | --- | --- |
  | 3 kHz | 3 kHz | 2993 to 2998 Hz | 999.8 Hz | 69 to 72 dB |
  | 3 kHz | 5 kHz | 4981 to 4997 Hz | | |
  | 3 kHz | 1 kHz | 998 to 1000 Hz | | |
  | 10 kHz | 3 kHz | 3017 to 3028 Hz | | 52 to 57 dB |

  At -45 dBm the same.  AM at a rate of 10 kHz, the filters at their
  defaults: 50 % read 51.2, 20 % read 20.5.
- `modulation-measure`, the generator at 100 MHz and -10 dBm, a rate of 1 kHz,
  IFBW 60 kHz, low-pass 3 kHz: FM of 3 kHz read 2988 Hz, of 5 kHz 4973 and
  4993, and 4986 with `--average 10`; the rate 999.8 Hz.  AM of 50 % read
  50.69, of 20 % 20.26.
- `modulation-marker`, FM: on trace 1 X is in seconds and Y in hertz of
  deviation (0.005: 1424); on trace 2 in hertz and dBm (100 MHz: -23.28).
- `modulation-measure --low-pass 60k` at an IFBW of 60 kHz: refused, with the
  choices.  `--low-pass 30`: a result after 14 s.
- `mode modulation` after a `sweep`, then `modulation-measure`: a result.  With
  continuous off in the modulation mode, `modulation-measure` was refused at
  once, saying how to start again.
- After a power-up, `mode modulation`: the trigger at `VID`;
  `modulation-measure` gave a result and left it at `IMM`.
- With continuous off in the modulation mode, `mode spectrum` and `mode
  modulation`: `modulation-measure` gave a result.  `mode modulation` from the
  EMI measurement mode, likewise.  With the driver's pause of 1 s after each
  change, no crash.
- The analyzer's "SINAD" on firmware 3.2.2.6.3R16: an R&S SMB100A at 100 MHz,
  -10 dBm, modulated externally by a 33512B, its channel 2 combined into
  channel 1.  FM at 1 kHz, IFBW 60 kHz, low-pass 3 kHz; the tone over the
  harmonic is given twice, in dB:

  | added | SINAD | tone/harmonic, twice | the analyzer's |
  | --- | --- | --- | --- |
  | nothing | | | 70.0 dB |
  | 2 kHz, 10 % | 20.0 dB | 40.0 dB | 38.7 to 42.0 dB |
  | 2 kHz, 25 % | 12.3 dB | 24.1 dB | 23.8 dB |
  | 2 kHz, 50 % | 7.0 dB | 12.0 dB | 12.0 to 12.4 dB |
  | 2 kHz, 65 % | 5.3 dB | 7.5 dB | 7.1 dB |
  | 1.5 kHz, 10 % | 20.0 dB | | 69.4 dB |
  | noise | about 18 dB | | 64.5 to 67.6 dB |
  | noise | about 14.5 dB | | 59 to 60.8 dB |

  AM the same: 40.2 dB at 10 %, 24.4 at 25 %, 70.1 with nothing added.
  `:FETCh:FM1?`, 16 numbers, has no other, and no command tried reads a trace
  whole: `:TRACe:DATA?` and its kin do not answer.
- `modulation-sinad`, (S+N+D)/(N+D), the same setup, IFBW 60 kHz, 2 to 14
  captures.  "Set" is from the voltages; for noise, from the rms of the noise
  alone and of the tone alone, by `read_waveform()`:

  | tone | added | low-pass | set | computed |
  | --- | --- | --- | --- | --- |
  | FM, 1 kHz | nothing | 3 kHz | | 41.0 dB |
  | FM, 1 kHz | 1.5 kHz, 10 % | 3 kHz | 20.04 dB | 20.19 dB |
  | FM, 1 kHz | 2 kHz, 25 % | 3 kHz | 12.30 dB | 12.73 dB |
  | FM, 1 kHz | 2 kHz, 50 % | 3 kHz | 6.99 dB | 7.34 dB |
  | FM, 1 kHz | 2 kHz, 25 % | 10 kHz | 12.30 dB | 12.44 dB |
  | FM, 1 kHz | 2 kHz, 50 % | 10 kHz | 6.99 dB | 7.08 dB |
  | FM, 1 kHz | noise, 255 Hz rms | 3 kHz | 18.26 dB | 18.48 dB |
  | FM, 1 kHz | noise, 121 Hz rms | 3 kHz | 24.69 dB | 24.66 dB |
  | FM, 100 Hz | 150 Hz, 10 % | 300 Hz | 20.04 dB | 20.26 dB |
  | AM, 1 kHz | nothing | 3 kHz | | 41.0 dB |
  | AM, 1 kHz | 1.5 kHz, 10 % | 3 kHz | 20.04 dB | 20.21 dB |
  | AM, 1 kHz | 1.5 kHz, 25 % | 3 kHz | 12.30 dB | 12.47 dB |

  41.0 dB is the limit without a high-pass: the waveform has images of the tone
  at 6.4 and 8.4 kHz.  The low-pass takes a little off a second tone
  near it.  `--tone 1k` changed nothing; the trigger was left at `IMM`.
- `modulation-sinad` against a Keithley 2015's SINAD, of the same definition
  (1.5 dB accuracy), on the audio that modulated the generator, by a tee at its
  MOD EXT.  FM, 1 kHz at 3 kHz deviation, IFBW 60 kHz; the 2015's cutoffs 20 Hz
  and the low-pass's; 5 captures, 20 for noise, and 20 readings of the 2015:

  | added | low-pass | set | 2015 | `modulation-sinad` |
  | --- | --- | --- | --- | --- |
  | nothing | 3 kHz | | 71.7 dB | 41.0 dB |
  | 2 kHz, 50 % | 3 kHz | 6.99 dB | 6.99 dB | 7.35 dB |
  | 2 kHz, 25 % | 3 kHz | 12.30 dB | 12.31 dB | 12.72 dB |
  | 2 kHz, 10 % | 3 kHz | 20.04 dB | 20.05 dB | 20.47 dB |
  | 2 kHz, 3 % | 3 kHz | 30.46 dB | 30.47 dB | 30.41 dB |
  | 1.5 kHz, 10 % | 3 kHz | 20.04 dB | 18.93 dB | 20.20 dB |
  | 2 kHz, 25 % | 10 kHz | 12.30 dB | 12.31 dB | 12.44 dB |
  | 2 kHz, 10 % | 10 kHz | 20.04 dB | 20.05 dB | 20.13 dB |
  | 3 kHz, 10 % | 10 kHz | 20.04 dB | 20.05 dB | 20.20 dB |
  | noise to 1 kHz | 3 kHz | | 13.92 dB | 14.13 dB |
  | noise to 1 kHz | 3 kHz | | 22.29 dB | 22.33 dB |
  | noise to 3 kHz | 3 kHz | | 14.14 dB | 14.92 dB |
  | noise to 3 kHz | 3 kHz | | 20.38 dB | 20.46 dB |

  At 1.5 kHz the 2015 is the one off: docs/testing/keithley_2015.md.
- Both bands of amateur FM, an R&S SMB100A at -10 dBm.  Its deviation by the
  carrier's null (2.4048 times the rate), 1.5, 2.5, 3 and 5 kHz, at 146 and 927
  MHz: 0.04 to 0.15 % over that set.  `modulation-measure`'s, 1 kHz: 0.1 to 0.3 %
  under at a low-pass of 3 kHz, 0.7 to 1.1 % over at 10 kHz.
- `modulation-sinad` with its high-pass of 300 Hz, before the correction of the
  waveform's droop, IFBW 60 kHz, low-pass 3 kHz;
  1 kHz at 3 kHz of deviation at 146.52 MHz and 1.5 kHz at 927; the 2015 on the
  audio from 300 Hz to 3 kHz:

  | MHz | added | CTCSS set | 2015 | SINAD | CTCSS read |
  | --- | --- | --- | --- | --- | --- |
  | 146.52 | 2 kHz, 10 % | 100 Hz, 500 Hz | 20.04 dB | 20.50 dB | 100.0 Hz, 499 Hz |
  | 927 | 2 kHz, 10 % | 67 Hz, 250 Hz | 20.04 dB | 20.52 dB | 67.0 Hz, 247 Hz |
  | 927 | 2 kHz, 10 % | none | 20.04 dB | 20.53 dB | none found |
  | 146.52 | noise to 3 kHz | none | 20.63 dB | 21.83 dB | none found |
  | 927 | noise to 2.5 kHz | none | 26.55 dB | 27.10 dB | none found |

  By the same calculation on saved waveforms: nothing added, 55 to 56 dB at 146
  MHz and 52 to 54 at 927; CTCSS at 250.3 Hz read 250.3 Hz, 496 Hz of 500 and 248
  of 250.
- The waveform read falls off with the cycles of a tone in it, whatever the
  low-pass, 300 Hz to 10 kHz at IFBWs of 60 and 96 kHz; the analyzer's own
  deviation does not, up to the low-pass:

  | cycles | 11.7 | 19.5 | 31 | 39 | 47 | 58.6 (3 kHz at 3 kHz) |
  | --- | --- | --- | --- | --- | --- | --- |
  | gain | 0.987 | 0.981 | 0.948 | 0.930 | 0.895 | 0.839 |

- `modulation-sinad` corrected for that, the setup of the table before:

  | MHz | added | CTCSS set | 2015 | SINAD | CTCSS read |
  | --- | --- | --- | --- | --- | --- |
  | 146.52 | 2 kHz, 10 % | 100 Hz, 500 Hz | 20.01 dB | 20.03 dB | 100.0 Hz, 499 Hz |
  | 927 | 2 kHz, 10 % | 250.3 Hz, 250 Hz | 19.69 dB | 20.04 dB | 250.3 Hz, 248 Hz |
  | 146.52 | noise to 3 kHz | none | 20.85 dB | 21.28 dB | none found |
  | 927 | noise to 1.5 kHz | none | 23.52 dB | 23.99 dB | none found |

  20.04 dB was set; the 2015's is less with 250.3 Hz so near its cutoff.  On
  saved waveforms, 20.01 to 20.04 dB for 20.04 and 12.29 for 12.30, and with
  nothing added 56 dB at 146 MHz and 51 at 927.  On noise made up, the
  calculation reads at most 0.35 dB high.
- `grab` in the spectrum analyzer, the modulation and the EMI measurement modes.

## Worth knowing

- **Changes of the mode with no pause between crash the analyzer**: its control
  program ends, VXI-11 is refused and the power button does nothing, until the
  power is removed.  `:INSTrument?` names the new mode within 0.05 s, and
  `*OPC` completes as early, long before the change is over.  With no pause
  after that it crashed in the second round of four changes; with 0.5 s, not
  in 6 rounds, 24 changes.  The driver waits 1 s after each; with `send
  ":INSTrument ..."`, wait likewise.
- The low-pass sets the time the modulation analyzer captures: 0.306 ms at the
  defaults (IFBW 1.2 MHz, over 6), 19.6 ms at 1.2 MHz over 600.  At the
  defaults 3 kHz of deviation at 1 kHz read 2.5 to 3.6 kHz, a rate of 3255 Hz
  and a "SINAD" of 7 to 15 dB.
- The analyzer's "SINAD" is not SINAD: it is twice, in dB, the tone over its
  harmonics, and all but ignores noise and other tones.  It is not printed;
  `modulation-sinad` computes the SINAD from the waveform.
- `:BWIDth:EQLPf?`, not in the guide either, answers the low-pass in hertz, or
  the IFBW with it off.  `:BWIDth?` stayed at 100 kHz whatever the filters.
- The carrier's offset has the right size and an unreliable sign.  FM at 100
  MHz, the carrier moved by -2, 0 and +2 kHz, at each of the nine IFBWs: 1927
  to 2066 Hz moved and 31 to 71 not, the sign right at five and reversed at
  four.  The sign is not the IFBW's: at 60 kHz, moved +2 kHz, it read -2039,
  and after a change of the low-pass, or to AM, +2039, and after others -2039
  again.  It holds between changes of the settings.  To tell the direction,
  move `--center`: a carrier at 100.002 MHz read 2039 with the center at 100
  MHz, and 1037 at 100.001 MHz.
- The low-pass keeps its divider when the IFBW is changed: 3 kHz at 60 kHz
  became 6 kHz at 120 kHz.
- `:INITiate:CONTinuous OFF` in the modulation mode stops the measuring for
  good: `:READ:ADEMod?` repeats the last result, and none of
  `:INITiate:IMMediate`, `:INITiate:RESTart`, `:CALCulate:RESTart`, continuous
  on again and a change between AM and FM starts it.  The mode has a continuous
  setting of its own, kept while it is left: entered with it off, it is still
  stopped, whatever the spectrum analyzer's.  Continuous on in the modulation
  mode, then `:INSTrument SA` and `:INSTrument MA`, starts it, or a preset.
- In continuous each capture gives a new result: every 75 ms or so at an IFBW
  of 60 kHz and a low-pass of 3 kHz, 35 ms at 1.2 MHz over 20, 3.8 s at 60 kHz
  over 2000.  After a change of the deviation, the IFBW or the low-pass, the
  first new result could still be of before (2990.7 Hz again, then 3994.5);
  the second was right.  The driver takes the third.
- `*OPC` sets bit 0 of `*ESR?` in the modulation mode whatever is measured.
- With no modulation: a deviation of 3.6 Hz.  With no signal: -77 dBm, a
  deviation of 19.9 kHz.  Five numbers both times.
- After a power-up the modulation mode's trigger is at video
  (`:TRIGger:SOURce?` `VID`, "Waiting for Trigger" on the screen): one capture
  on entering, then none.  After a preset it is in free run.  Each mode keeps
  its own: the spectrum analyzer's was `IMM` at the same time.
  `modulation-measure` sets free run; `modulation-status` prints the source.
- After a preset in the modulation mode `:ADEMod:STYLe?` is not answered until
  AM or FM has been set, so `modulation-status` times out.
  `modulation-measure` sets it.
- With continuous on in the modulation mode, `:TRIGger:SOURce EXTernal` holds
  the last capture, `:READ:ADEMod?` and the trace unchanged over 2 s, and
  `IMMediate` resumes, with no change of mode.  0.3 s is waited after each.
- `:TRACe1:MARKer1:X 1` goes to the trace's end, 19.58 ms at a low-pass of 3
  kHz.  400 places, each with `:X?` and `:Y?`, took 1.8 s and gave 400 distinct
  points.
- The quasi-peak of a steady tone, by the dwell time: at 1 ms 52 dBuV at the
  end of the scan; at 100 ms 81.9, the peak detector reading 84.8.
- `:CALCulate:METer:POWer?` answers for a meter that is off too: 106.9897, 0
  dBm.
- The limit lines of the EMI measurement mode, other than in the guide:
  - `:CALCulate:LLINe1:STATe`, `:Y` and `:DATA` are refused; `DISPlay`, `TRACe`,
    `MODE`, `Y`, `DATA`, `MARGin` and `MARGin:STATe` are under
    `:CALCulate:FSCan:LLINe1`.  `:CALCulate:LLINe:TEST` is as in the guide.
  - `Y` and `MARGin` with a unit set the execution error bit.  `Y` is in dBm,
    sent and answered, whatever the display's unit: 60 was off the screen.
  - `DATA` takes `frequency,dBm,...` with no units, and sets the command error
    bit each time, though the points are set.
  - `:CALCulate:FSCan:LLINe:FAIL?` and `:CALCulate:LLINe:FAIL?` answered alike
    each time.
  - `:CALCulate:LLINe:TEST ON` with no line on is ignored, with no error, and a
    line turned on after does not turn the test on; the last line turned off
    turns it off.
  - The margin alone does not fail a trace: a line at 88 dBuV with a margin of
    -6 dB, 82, passed a peak of 84.8.
- `:CALCulate:METer1:LIMit 60 DBUV` is taken, and a bare number is dBuV; the
  query answers in dBm, -46.99.
- 79.40 dBuV at -20 dBm, one point in each 9 kHz, is 6 dB under the 85.4
  expected after 1.6 dB of cable: the nearest of the 224 points is 4.5 kHz
  from 100 MHz, the 6 dB edge of the 9 kHz filter.
- `:HCOPy:SDUMp:DATA?`, not in the guide but in the V6.3R16 firmware's command
  table, answered the screen in the modulation mode: a bitmap of 1024 x 600,
  1843254 bytes, and a line feed, with no block header.
- In the EMI measurement mode, before any scan, every point of a trace is
  -93.0103 dBuV, and with no scan started the trace stays the old one.
- `:FSCan:SCAN:TIME?` answers `1.000000000E-03s`, with the unit.
- After a change to the EMI measurement mode and back, the spectrum analyzer
  had a center of 100 MHz and a span of 200 MHz and swept continuously, not
  the 10 MHz span of before.
- `*OPC?` holds its answer until the sweep is done, and never answers while
  a sweep waits for a trigger: with the trigger not in free run, or with
  continuous sweep off and no sweep since power up.  The analyzer then
  refused every VXI-11 link (error 3) and was silent on its socket, until a
  preset or a restart at the front panel; twice.  The driver never sends it;
  do not send it with the `query` verb.
- `*OPC`, the command, then `*ESR?` until bit 0: the bit was set when the
  sweep or the scan was done, at once after settings alone, and never while
  the sweep could not trigger; queries were answered all along.  A sweep of
  751 points over 10 MHz took 0.11 s.  The driver waits so.
- `:SWEep:TIME?` answered `2.953800000E-02` after a preset and the sweep
  above.  After a front-panel setup of 24 to 27 kHz with trace 1 in view
  mode, `status` printed "sweep time: 0 s (auto)".
- `:SYSTem:OPTions?` answers `Meas,EMI,TG,REFL,DM,AM,WDMA,,,,` on the
  SSA3021X Plus SSA3PA2X901099, firmware 3.2.2.6.3R16; the licenses are
  permanent.  The guide (p. 21) has no `REFL`, `DM`, `AM` or `WDMA`.
- While it answered `Meas,,,REFL,,,,,,,`, with no `TG`, `:OUTPut?` answered
  `0` and `:SOURce:POWer?` `-2.000000000E+01`: the tracking generator
  answers without the option listed.
- `power-offset 3` at a level of -10 dBm: `:SOURce:POWer?` then answered
  -7, the offset added, and the trace did not move (-10.18 dBm at
  300 MHz).
- Turning normalization on or off did not change the trace held, in
  single sweep; the next sweep did.  After a sweep with the generator at
  -10 dBm, `store-thru` and `normalize on`, `marker 300e6` printed
  -10.19, labelled dB, and after another sweep -0.0 dB; after
  `normalize off` with no sweep it printed -0.0, labelled dBm.
  The `normalize` verb takes a sweep where it changes the state or the
  reference, `set_normalization()` none.
- A normalized trace is not held to the top of the screen: 0.02 dB was
  read with the reference level at -10 dB.  `normalize on` does not warn of
  one there, as it does on the 8560E.
- A reference level above the attenuation less 20 dB, or less 40 with
  the preamplifier on, was set to that level, with no bit of `*ESR?`
  (user manual, 2.1.3.1: Ref <= ATT - PA - 20 dBm).  Preamplifier off,
  attenuation and level asked, then the level set: 0 dB and 0 dBm, -20;
  10 and 0, -10; 50 and 30, 30.  Preamplifier on: 0 and 0, -40; 0 and
  -40, -40; 30 and 0, -10; 50 and 20, 10; coupled and 20, 10, the
  attenuation then 50 dB.  `sweep` now refuses such a level.
- `preamp on` over settings that no longer fit, with no error: at an
  attenuation of 0 dB and a reference level of -20 dBm, the level became
  -40; with the attenuation coupled and a level of 0 dBm, the
  attenuation went from 20 to 40 dB and the level stayed, and
  `preamp off` put it back to 20.
- `marker 100e6 --noise`, ten runs each, at the settings of the
  preamplifier's trace above: -140.7 to -158.3 dBm/Hz with the
  preamplifier off, -161.2 to -170.9 with it on, and one earlier run
  -179.35, below thermal noise.  One reading, of one sweep with the
  video bandwidth coupled, is nearly one trace point of noise, and
  scatters by 10 to 18 dB.  A narrow video bandwidth steadies it: the
  preamplifier off, `sweep` with `--rbw 100e3`, then `marker 100e6
  --noise` eight times, read -144.6 to -145.7 dBm/Hz with `--vbw 1000`
  (a sweep of 0.38 s) and -144.5 to -145.3 with `--vbw 100` (3.6 s).
- `:CALCulate:MARKer1:X <f> Hz` set the execution error bit (`*ESR?`
  16) whenever `<f>` was the frequency the marker had, and the value
  read back right each time: 98 MHz, 0; 98 MHz again, 16; 99 MHz, 0;
  99 MHz again, 16.  Nothing else of the marker's setup set a bit.  So
  `marker 100e6 --noise` right after `marker 100e6` failed, "settings
  refused: execution error (*ESR? bit 4)", and left the function at
  noise.  The driver now reads the marker's frequency first.
- `:CALCulate:MARKer1:FUNCtion NOISe` switched trace 1's detector to
  average (`:DETector:TRACe1?` answered `AVER`), and `FUNCtion OFF` did
  not switch it back, nor did another sweep.
- In single sweep, `:CALCulate:MARKer1:Y?` right after the noise function
  was turned on read the old trace; it changed with each sweep after:
  -134.44, -131.75, -130.30 and -144.85 dBm/Hz over four sweeps at
  100 MHz, resolution bandwidth 100 kHz, preamplifier off, where the
  normal marker read -88.52 dBm with the average detector.

## To try

Each command after `uv run siglent_ssa3000x`.

1. `preset`, `sweep` over a signal, `limit-line 1 upper --level` 10 dB under it,
   `limit-test on`, the sweep again, `limit-test read`: `fail`; with the level
   10 dB over it, `pass`.  Whether `limit-test on` before a line is ignored
   here too.
2. `mode emi`, `emi-limit-line 1 on --level 60`, `emi-meters 100M`, `emi-meter
   1 on --limit-line 1`: the meter's limit on the screen is 60 dBuV.

## Not tried

- `emi-meter --limit-line`.
- The limit lines of the spectrum analyzer and the test against them.
- The verb `grab` over the socket.
- The built-in measurements, their results and their verbs, and
  `set_average_type()`.
- `measure-danl`, `measure-phase-noise`, `measure-floor` and the plots:
  tested with a fake only.
- `marker HZ --noise --count N`: a failure midway; an average type other
  than log power.
- The sweep `normalize on --reference-level` takes with normalization on
  already.
- That a second `normalize off` takes no sweep.
- That `--reference-position` moves the reference; `trace` after
  `normalize off`.
- `sweep` with `--attenuation`, `--rbw`, `--vbw` or `--sweep-time`;
  `trace` to a file; the socket, beyond the identity.
- What the driver refuses: tested with fakes only; `sweep`'s refusal
  of a reference level too high among it.

## To check

For the modes:

- What mode `reset` and `preset` leave.

For the EMI measurement mode:

- That a trace's points are evenly spaced, on a logarithmic axis too, and
  are in the unit `:UNIT:POWer?` answers.
- Whether `:CALCulate:LLINe:FAIL?` answers 0 for fail and 1 for pass in the
  spectrum analyzer too, as `limit-test read` takes it.
- That 1 MHz is taken for the meters' bandwidth, which the guide leaves out.
- Whether a line is the most allowed after a preset: the guide gives no
  command for it in this mode.
- That the reference level is held to the attenuation less 20 dB, and 40
  with the preamplifier on, as in the spectrum analyzer.

For analog modulation:

- That `:INSTrument MA` with `:ADEMod:STYLe` leaves digital modulation, the
  mode's own after a preset (user manual, table 8-6).
- What `:ADEMod:STYLe?` answers with digital modulation or PM selected at the
  front panel, which `modulation-status` may fail on.
- That each capture adds one to the average.

For the limit lines:

- That `:DATA` takes the place of the points held, rather than adding to
  them, and what it answers.
- That the level of a line, sent in dBm, is taken so with the amplitude unit
  another.
- That the result is of the trace on the screen, after a single sweep too.
- Whether a preset turns the lines and the test off, and keeps the points.

For the built-in measurements:

- That a result read after a single sweep is of that sweep.
- That a sweep set after a measurement is turned on is kept.
- What a result is with no signal, or fewer than two tones for `intercept`.
- Whether `measurement off` turns off the tracking generator that the
  reflection measurement turned on.

For the noise verbs, which take it as said in "The analyzer's noise" of the
module's documentation:

- What the first LO's feedthrough at 0 Hz reads in the band swept whole:
  above -20 dBm, 0 dB of attenuation is always refused.
- How far a trace point goes below the display's bottom, and whether it is
  held there; the step between two levels.
- How much a video bandwidth a tenth of the resolution bandwidth smooths a
  trace, swept and FFT.
- Whether a reference level of a tenth of a dB, as a carrier's level gives,
  is taken: the data sheet has 1 dB steps.
- What the sweep time is, and answers, through 10 Hz with a video bandwidth
  of 1 Hz.
- `measure-danl` against the data sheet's figures, and the marker's reading
  against 0.27 dB over `--cross-check`'s.

Where the programming guide (PG0703P_E02B) is silent, ambiguous or at
odds with the data sheet (DS0703P_E04H) or the user manual
(UG0703P_E02E):

- Opening: whether the device clear changes any setting, and what
  `*ESR?` answers after the flush's read with nothing to say.
- What bit 0 of `*ESR?` does after `*RST` and `:SYSTem:PRESet`, and how long
  each takes: 10 s are allowed.
- What `:SWEep:TIME?` answers in a narrow span (the FFT sweep mode),
  where `status` printed 0 s.
- The tracking generator: its level below -20 dBm and above 0, and what
  `NRPosition` takes.
- `:SYSTem:ERRor?`: not in the guide and never sent; whether the
  analyzer has it, which would say which command was refused.
- Whether a refused command sets a bit of `*ESR?` at all, and whether a
  value out of range is refused or clamped.
- `:TRACe:DATA? 1`: whether a comma follows the last point; how long it
  takes.
- The number forms sent: `300000000.0 Hz`, `0.0 DBM`, `0.05 s`,
  `10.0 dB`, and an exponent as Python writes it (`1e-05 s`).
- That a value alone uncouples a setting; the driver sends
  `...:AUTO OFF` first.
- The limits: the reference level's range (-100 to 30 dBm in the guide,
  -200 to 30 in the data sheet); the attenuation (to 51,
  50 or 31 dB); the video bandwidth (to 1 MHz or 3 MHz); the shortest
  sweep time (450 us, 900 us or 1 ms), in zero span too; a start below
  9 kHz.
- The unit of `:CALCulate:MARKer1:Y?`, of the trace and of
  `:DISPlay:WINDow:TRACe:Y:RLEVel?` when `:UNIT:POWer` is not dBm.
- The marker in zero span, where its X is a time.
- The noise marker: its value against the trace's less 10 log of the
  resolution bandwidth.
- Whether `:CALCulate:MARKer1:X` goes to the nearest trace point, and
  what `X?` then answers; the driver sends none within half a point of
  the marker.
- The keyword `:DETector:TRACe1?` answers for the normal detector,
  `NORMAL` or `NORM`.
- `*RST`: what it sets, continuous sweep among it, and how long it takes.
- `:SWEep:COUNt` in a single sweep: that `*OPC` waits for all of them.
