# keysight_53230a

Tried on a 53230A (firmware 03.02), and again at GPIB address 3 through
an 82357A.

## Works

- `configure()`, `read_ti()`, `set_channel()` and every getter.
- Each timebase; with a 10 MHz external reference the check passed and
  the counter measured.
- The 50 V range and a level in it, the low-pass filter, noise rejection,
  and the timeouts.
- External arming on each slope; with no arm signal `read_ti()` is `None`
  after the timeout.

## Worth knowing

- With no external reference connected, the check queues +580, "No valid
  external timebase", where the programmer's reference gives +2009.
- An impedance of 75 ohm becomes 50 ohm, and a level of 0.333 V on the
  50 V range becomes 0.325 V, with no error.

## Not tried

- `function()` by `FUNC?`.
- The verbs `reset` and `preset`.
- The command, `keysight_53230a`: `status`, and `read` by `READ?` with
  `--timeout`.
