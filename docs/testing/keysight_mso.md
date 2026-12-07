# keysight_mso

What `src/ee_instruments/keysight_mso.py` was tried on, what was seen, and what is
not tried or still to check.

Tried on an MSO-X 4054A (firmware 07.60), the CAN FD tools with the
waveform generator's frames: every command and getter here.  It answers a
scale to three digits, a keyword in its short form, a boolean as 0 or 1.
A value out of range queues -222 and is clamped all the same.  Not tried:
the CAN FD eye test against real traffic, prepare_channel() with an
AutoProbe.
