# siglent_ssa3000x

Tried on an SSA3021X Plus (firmware 3.2.2.6.3R16) over VXI-11
(`TCPIP::<host>::INSTR`), at commit 15a1ca9.

## Works

- `*IDN?`, over VXI-11 and over the socket on port 5025 with a line feed
  ending each message: four fields, the model field `SSA3021X Plus`.
- `identify`.
- `errors`: printed nothing.
- `status`: printed every line.
- `preset`: returned, and `errors` printed nothing after.
- `sweep --center 100e6 --span 10e6 --reference-level -20`: printed a
  peak; the analyzer was left in single sweep (`:INITiate:CONTinuous?`
  answered 0).
- `peak` and `marker 100e6`.
- `trace`: wrote 751 points.
- `:DETector:TRACe1 POSitive` and `SAMPle` were taken, and answered `POS`
  and `SAMP`.

## Worth knowing

- `*OPC?` answered 1 after every setting and after
  `:INITiate:IMMediate`, where it held its answer until the sweep was
  done; it never answered 0.
- `:SWEep:TIME?` answered `2.953800000E-02` after a preset and the sweep
  above.  After a front-panel setup of 24 to 27 kHz with trace 1 in view
  mode, `status` printed "sweep time: 0 s (auto)".
- `:SYSTem:OPTions?` answered `Meas,,,REFL,,,,,,,`, with no `TG`, while
  `:OUTPut?` answered `0` and `:SOURce:POWer?` `-2.000000000E+01`: the
  tracking generator answers without the option listed.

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

## Not tried

- `marker --noise` as it is now: the marker's frequency read before it
  is placed, a sweep taken with the noise function on, the detector set
  back after.

- The tracking generator's setters, its offset, `store-thru` and
  `normalize`, and their lines of `status`; that `marker`, `peak` and
  `trace` give dB with normalization on.
- `sweep` with `--attenuation`, `--rbw`, `--vbw` or `--sweep-time`;
  `trace` to a file; the socket, beyond the identity.
- What the driver refuses: tested with fakes only.

## To check

Where the programming guide (PG0703P_E02B) is silent, ambiguous or at
odds with the data sheet (DS0703P_E04H) or the user manual
(UG0703P_E02E):

- Opening: whether the device clear changes any setting, and what
  `*ESR?` answers after the flush's read with nothing to say.
- `*OPC?` in continuous sweep, where `set_sweep()` asks it.
- What `:SWEep:TIME?` answers in a narrow span (the FFT sweep mode),
  where `status` printed 0 s.
- The tracking generator: that `:OUTPut?` follows `:OUTPut ON`; the
  level's range; the offset; that `:TRACe:COPY:REF` and
  `:CALCulate:NTData` normalize, and what `NRPosition` takes and
  answers.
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
  -200 to 30 in the data sheet) and its dependence on the attenuation
  and the preamplifier (user manual, 2.1.3.1); the attenuation (to 51,
  50 or 31 dB); the video bandwidth (to 1 MHz or 3 MHz); the shortest
  sweep time (450 us, 900 us or 1 ms), in zero span too; a start below
  9 kHz.
- The unit of `:CALCulate:MARKer1:Y?`, of the trace and of
  `:DISPlay:WINDow:TRACe:Y:RLEVel?` when `:UNIT:POWer` is not dBm.
- The marker in zero span, where its X is a time.
- The noise marker: its value against the trace's less 10 log of the
  resolution bandwidth; that the detector set again after it is taken.
- Whether `:CALCulate:MARKer1:X` goes to the nearest trace point, and
  what `X?` then answers; the driver sends none within half a point of
  the marker.
- The keyword `:DETector:TRACe1?` answers for the normal detector,
  `NORMAL` or `NORM`.
- `*RST`: what it sets, continuous sweep among it, and how long it takes.
- `:SWEep:COUNt` in a single sweep: that `*OPC?` waits for all of them.
