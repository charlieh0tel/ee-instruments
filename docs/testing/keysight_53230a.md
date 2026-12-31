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

- The verb `configure`, with nothing but the counter's own 10 MHz reference
  output cabled to an input:
  - `configure frequency --gate-time 1 --impedance-1 50 --auto-level-1 on`,
    then `read --count 3`: 10 MHz, a reading about each second; `status`
    prints the gate time.
  - `configure frequency --gate-time 10`, then `read`: a reading, not
    `none`; the impedance is still 50 ohm.
  - `configure period`: 100 ns.  `configure totalize --gate-time 1`: 1e7.
  - `configure single-period`: 100 ns.  `configure positive-width`,
    `negative-width`: they add to 100 ns; `positive-duty-cycle` and
    `negative-duty-cycle`: they add to 100 % (or 1).
  - `configure frequency --level-1 3`, above the signal: `none`; then
    `--auto-level-1 on`: 10 MHz.
  - The reference on both inputs through a tee: `configure frequency-ratio
    --impedance-1 1M --impedance-2 1M --auto-level-1 on --auto-level-2 on`:
    1; `configure time-interval --slope-2 negative`: about 50 ns;
    `configure phase --slope-2 positive`: near 0 or 360 degrees.
  - `errors` after each: nothing.
  - `configure frequency --channels 2` with the reference on input 2, then
    `status`: `FREQ 2`.
- `function()` by `FUNC?`.
- The verbs `reset` and `preset`.
- The command, `keysight_53230a`: `status`, and `read` by `READ?` with
  `--timeout`.
