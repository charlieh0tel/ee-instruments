# keysight_mso

Tried on an MSO-X 4054A (firmware 07.60) over the network, the CAN FD
tools with the waveform generator's frames.

## Works

- Every command and getter of the driver.
- The CAN FD tools on the waveform generator's frame at 1M/2M:
  `canfd_frame_gen`, `canfd_eye_test`, `canfd_monitor`, and
  `canfd_trigger_check segments` with a capture that completes, one that
  times out and one interrupted, each leaving the scope stopped in
  real-time mode with no error.

## Worth knowing

- It answers a scale to three digits, a keyword in its short form and a
  boolean as 0 or 1.
- A value out of range queues -222 and is clamped all the same.
- A waveform generator level sent across the other queues -222 and
  leaves levels that are neither those it had nor those sent.  With the
  high sent before the low, the output on, the load setting 1 MOhm, in
  turn:

  | From | Sent | Errors | Left |
  |---|---|---|---|
  | the 0.5 Vpp sine | 0 to 1 V | none | 0 to 1 V |
  | 0 to 1 V | -2 to -1 V | -222 twice | -1.02 to 0.02 V |
  | -1.02 to 0.02 V | 0 to 1 V | none | 0 to 1 V |
  | 0 to 1 V | 2 to 3 V | none | 2 to 3 V |
  | 2 to 3 V | 0 to 1 V | -222 twice | 0 to 0.51 V |

  `wgen_arb()` turns the output off first, reads the low level, and
  sends the low before the high when the new low is below it, else the
  high before the low (`scpi_function_generator.level_commands()`).

## Not tried

- The verbs `reset` and `preset`.
- `save-mask` and `restore-mask`: that a mask saved loads again and saves
  the same.  Not known: whether one saved during a CAN FD eye test has a
  `TSEQ` line, and in what form; `load_mask()` leaves out one that starts
  its line.  Read the file before it is loaded.
- `wgen_arb()` with the levels in that order, and the waveform
  generator's range of levels.
- The CAN FD eye test against real traffic.
- `prepare_channel()` with an AutoProbe.
- The tools over USB, or at other rates.
- The command's `status` and `acquire`, and a waveform of fewer points
  than the record (`:WAVeform:POINts N`).
