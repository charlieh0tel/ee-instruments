# keithley_2015

Tried on a 2015 (firmware B15).

## Works

- `terminals()`, autozero and trigger delays.
- Several readings by `READ?` and by `INIT` and `FETCh?`, with bus and
  external trigger sources.
- Each frequency and period aperture.
- `configure_distortion()` with a set fundamental and with one acquired
  before every reading, and each cutoff.

## Worth knowing

- A trigger delay reads back to 1 ms.
- A range of 3 V takes the 10 V range with no error; 2000 V is refused
  (-222), as is a fundamental of 1 MHz.

## Not tried

- The verbs `reset` and `preset`.
- The highest harmonic.
- A shaping filter other than none.
- What the meter queues when an acquisition finds no signal.
- The command: `identify`, `errors`, `configure`, `read`, `status`,
  `distortion` and `fundamental`; `read` in the distortion function.
- `set_fundamental()` with another function selected.
- `distortion_state()` and `status` in the distortion function: each
  query's answer.
