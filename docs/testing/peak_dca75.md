# peak_dca75

Tried on a DCA75 (serial 097139, firmware 0029, hardware 0001) on USB, with a
2N3867S, a silicon PNP transistor, on its leads: red to the collector, green
to the emitter, blue to the base.

## Works

- `identify`, by `--serial 097139` and as the only one connected;
  `--serial 1` says none is connected and exits 1.  `status`.
- `test`, twice, each about 3.5 s:

  | | First | Second |
  |---|---|---|
  | hFE | 58.89 at IC 5.011 mA | 58.91 at 5.013 mA |
  | VBE | 0.6727 V at IB 5.004 mA | 0.6736 V at 5.002 mA |
  | VBE | 0.6115 V at IB 1.002 mA | 0.6115 V at 1.002 mA |
  | VCE(sat) | 37.5 mV at IC 5.002 mA, IB 0.9989 mA | 36.6 mV at 5.002 mA, 0.9993 mA |

- `dump-cal`: the 40 bytes of
  `cal_backups/DCA75_SN097139_20270101_calibration.bin`.

## Worth knowing

- While it tests, the unit answers nothing.  A STATE frame then reads 2,
  tested; one sent with 0x82 makes it read 0x82, until the next test.
- Turned on, it tests before it answers.
- It turns itself off when idle, and leaves the bus.
- Of the requests for its USB strings, about half are stalled; `connect()`
  asks up to `STRING_TRIES` times.
- Firmware 0014 has another layout of its result frame, so it is refused.
- Its calibration reads the same with firmware 0014 and 0029.

## Not tried

- Bridging the gate, driving leads one by one, the gate's voltage: on a
  fake only.
- Two units connected; no permission for the device.
