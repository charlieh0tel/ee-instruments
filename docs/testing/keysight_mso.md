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

## Not tried

- The CAN FD eye test against real traffic.
- `prepare_channel()` with an AutoProbe.
- The tools over USB, or at other rates.
- The command's `status` and `acquire`, and a waveform of fewer points
  than the record (`:WAVeform:POINts N`).
