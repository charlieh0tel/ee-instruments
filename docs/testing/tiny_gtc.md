# tiny_gtc

Tried on a tinyGTC ZC412 (`*IDN?`: `Zeenko,tinyGTC,V1.1/V1.0-425-ge8f46,07D49415`)
in SCPI SERIAL mode, at its command port by a udev rule's symlink, with no
GPS antenna and nothing on the inputs.

## Works

- Opening through pyvisa-py's serial resource, `identity()`,
  `counter_state()`, `lock()`, `lock_state()`, `outlier_filter()` and
  `errors()`.
- `readings()` with no signal: `None` after 12.5 s at a 1 s gate.

## Not tried

- The verb `configure`, with nothing but 10 MHz, its own OUT or a signal
  generator's, cabled to input A:
  - `configure freq --frequency 10M --gate 1`, then `read --count 3`:
    10 MHz, three readings in about 3 s.
  - `configure per`, then `read`: 100 ns, still at a 1 s gate, by `status`.
  - `configure freq --gate 100m`, then `read --count 10`: 10 readings in
    about 1 s.
  - `configure freq --gate 10`, then `read --timeout 2`: a failure once
    the late reading has come, and a `read` after it in step.
  - `configure freq --channel 2` with the signal on input B, then
    `read --channel 2`.
  - `errors` after each: nothing.

## Worth knowing

- The serial resource has no device clear; open() logs that.
- The unit sends `tinyGTC` when its USB is set up; open() drops it as stale
  output.
- Before ModemManager was told to ignore the ports, its AT probes left
  `-113,"Undefined header"` errors queued and `ATE0> ` on the console.
- `calibrate ?` does not print help: it answered `shift=52 (110 of 110)`.
- With no antenna the lock state is `UNL`.
- The SD card had no TDC correction table (`tdc_self.tdc`, `tdc_corr.tdc`).

## SCPI ONLY (USBTMC)

Tried once, through pyvisa-py 0.8.1 at
`USB0::1155::22337::07D49415::0::INSTR` (0483:5741).  The kernel's usbtmc
driver binds to it; pyvisa-py detaches it.

- `*IDN?`, `SYST:ERR?` and `counter_state()` work.
- pyvisa-py sends no device clear on USB: open() logs that.
- `readings()` with no signal failed with pyvisa-py's `ValueError`
  (`[Errno 110] Operation timed out`), not `TimeoutError`, so it did not
  drop the late answer.  That answer, `9.91e37`, came ahead of the next
  query's, in the same transfer.  scpi now takes that `ValueError` for a
  timeout; not tried on the unit since.
- USBTMC `INITIATE_CLEAR`, `CHECK_CLEAR_STATUS` and clearing the bulk-OUT
  halt, sent by hand: each answered success, idle or with a reading
  pending, and the unit went on answering.  With a reading pending it did
  not end it: queries failed until the reading was done, about 25 s after
  it was asked for, and then its `9.91e37` came first.
