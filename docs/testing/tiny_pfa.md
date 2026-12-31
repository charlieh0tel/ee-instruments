# tiny_pfa

Tried on a tinyPFA on nanoVNA-H4 hardware, firmware v1.2.00-234-g8d2dc65
(IF 8 kHz), at `/dev/serial/by-id/usb-nanovna.com_tinyPFA_400-if00`.
Signals: 10 MHz from a Z3817A on input 1 and from a 58503A on input 2.

## Works

- `identify`, `status` and `log-off`.
- `log` for 130 s: 1292 lines, no gap, no bad line; interrupted, it turned
  the log off.
- `analyze` of that log: every output, no step.

## Worth knowing

- With the USB log on, one line arrives every tau:
  `4.609060585498809e-08 ChA`: phase in seconds and a channel tag, no
  sequence number and no device time.  Only `ChA` was seen.  The phase has
  always 15 decimals, zeros at the end kept, and two digits of exponent; a
  line of another form is refused, on stderr, and the clock counts it
  missing.
- Lines arrive 0.10000 s apart; the least lateness over 2 s moved by at
  most 1.3 ms from one 2 s to the next, but at lost lines, in logs of 14.5
  and 26 h.  `LineClock` run over those logs' times gives no gap, and
  with 2669 lines taken out one at a time, 50 to 1000 apart, a gap of one
  line for each.
- The phase rises as input 2 gains time on input 1: input 1's edge time
  minus input 2's.  Evidence: in run tiny_pfa_20261213T013642Z, with the
  Z3817A on input 1 and the 58503A on input 2, the phase went from
  61.4 ns at 01:48:00Z to 100.5 ns at 01:58:00Z while the 58503A's own
  1 PPS TI went from -12 to -54 ns.  That TI is t_internal - t_GPS,
  positive when the internal 1 PPS is late (smartclock repo,
  docs/firmware/counter.md, where it is marked inferred), so the 58503A
  gained about 42 ns, and the phase rose by about the same.
- A log line can come before the prompt in the reply to `log usb` and to
  `log off`, and the first line after `log usb`'s prompt follows it on the
  same line.
- Two programs reading the port each get some of its bytes.  With
  check_instruments run beside a `tiny_pfa log`, its `version` got no echo
  or one with characters missing, and the log lost lines: two gaps of
  0.30 s, 4 lines, in one run, 54 lines and a false sample in another.  So
  the port is taken alone (serial_port): `identify` beside a running `log`
  was refused, and the log lost nothing.
- A power cycle sets decimation back to 2; tau (0.100) and sweep (10 MHz)
  are kept.
- `info` gives `Synthesizer: Si5351? (00 00 00 00)`; the unit measures.
- Firmware 224 had no `mode` or `dfu` command; 234 has both.
- In 130 s the fractional frequency offset was 4.3e-11; ADEV was 1.5e-11
  at 0.1 s and 4.6e-12 to 5.3e-12 from 0.8 s to 12.8 s.
