# keysight_33500b

Tried on a 33512B (firmware 5.03-1.19-2.00-58-00) by socket, both
channels, outputs open, by what the generator read back and its error
queue.

## Works

- `set_waveform()` and `waveform()` through 20 waveforms in turn on each
  channel, every amplitude sent as `VOLT` and `VOLT:OFFS`, each read back
  as set with no error queued: a 10 MHz sine, then
  a 100 kHz ramp, then a 15 MHz sine; 8 Vpp at 0.5 V offset, then 2 Vpp at
  3.9 V, then 9 Vpp; square waves of 99% at 1 kHz, 80% at 10 MHz, 0.01%
  and 99.98% at 1 kHz, and 20 MHz; DC at 4.9 V into 50 ohm, then an 8 Vpp
  sine; DC at -9.5 V and a 20 Vpp, 200 kHz triangle into high impedance;
  noise; amplitudes in Vrms and dBm; a ramp at -4 V offset.
- A ramp's symmetry read 100%.
- `set_output()` and `output()`.
- `VOLT:LOW` and `VOLT:HIGH`, the low first when it is below the low the
  generator has, else the high first: channel 1, output off, sine, 50 ohm,
  unit VPP, through 0 to 1 V, 2 to 3, 0 to 1, -3 to -2, 0 to 1, -4 to 4
  and 1 to 2 V in turn.  Each read back as sent with no error queued,
  the levels in between never outside the old and the new together.
- `SOUR1:PHAS:SYNC`, which `synchronize_phases()` sends: no error queued;
  both outputs, in parallel, then drove a transistor's base through 1 ohm
  with 50 us pulses at 100 Hz.

## Worth knowing

- Sent naively, one setting at a time, the same changes queue -221:
  "frequency reduced for ramp function", "amplitude changed due to
  offset", "frequency forced duty cycle change".  The setting is changed.
- `FUNC:SQU:DCYC 99.99` at 1 kHz sets 99.99 but queues -222, "Data out of
  range; duty cycle limited by frequency; value clipped to upper limit",
  on firmware 3.03 and 5.03; 99.98 does not, nor does 0.01.
  `FUNC:SQU:DCYC? MAX` answers 99.99.
- At 10 MHz a duty cycle is 16% to 84%; at 20 MHz, 32% to 68%.
- A level sent across the other queues -221 and changes the other:
  `VOLT:LOW 2` at 0 to 1 V, "Settings conflict; high level changed due
  to low level", left 2 to 2.001 V; `VOLT:HIGH 1` at 2 to 3 V, "Settings
  conflict; low level changed due to high level", left 0.999 to 1 V.
- `OUTP:LOAD?` answers 50 as `+5.000000000000000E+01` and high impedance
  as `9.9E37`.

## To check

- `set_waveform()` with an amplitude in Vpp, which goes as `VOLT:LOW` and
  `VOLT:HIGH`: through the waveforms above, from and to DC, with the
  output on, and on channel 2.
- The output on an oscilloscope.
- A 30 MHz model (33519B to 33522B), held here to the 20 MHz limits.
- The command: `identify`, `errors`, `set`, `status` and `output`.
- As a source for a power sensor (`function_generator_source`,
  `cal_rf_sensor --siggen keysight33500b`), not tried: that `*RST` leaves
  both outputs off; that it shows the level set, in dBm; that a frequency
  set with the output on leaves the level; the level against the SMB100A's
  from 100 kHz to 10 MHz.
