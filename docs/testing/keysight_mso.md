# keysight_mso

Tried on an MSO-X 4054A (firmware 07.60) over the network, the CAN FD
tools with the waveform generator's frames.

## Works

- Every command and getter of the driver.

## Worth knowing

- It answers a scale to three digits, a keyword in its short form and a
  boolean as 0 or 1.
- A value out of range queues -222 and is clamped all the same.

## Not tried

- The CAN FD eye test against real traffic.
- `prepare_channel()` with an AutoProbe.
