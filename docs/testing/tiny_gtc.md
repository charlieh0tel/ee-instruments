# tiny_gtc

Tried on a tinyGTC ZC412 (`*IDN?`: `Zeenko,tinyGTC,V1.1/V1.0-425-ge8f46,07D49415`)
in SCPI SERIAL mode, at `ASRL/dev/tty_tinygtc::INSTR`, with no GPS antenna
and nothing on the inputs.

## Works

- Opening through pyvisa-py's serial resource, `identity()`,
  `counter_state()`, `lock()`, `lock_state()`, `outlier_filter()` and
  `errors()`.
- `readings()` with no signal: `None` after 12.5 s at a 1 s gate.

## Worth knowing

- The serial resource has no device clear; open() logs that.
- The unit sends `tinyGTC` when its USB is set up; open() drops it as stale
  output.
- Before ModemManager was told to ignore the ports, its AT probes left
  `-113,"Undefined header"` errors queued and `ATE0> ` on the console.
- `calibrate ?` does not print help: it answered `shift=52 (110 of 110)`.
- With no antenna the lock state is `UNL`.
- The SD card had no TDC correction table (`tdc_self.tdc`, `tdc_corr.tdc`).
