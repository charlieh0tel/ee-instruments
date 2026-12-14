# rs_smb100a

Tried on an SMB100A (option SMB-B120, firmware 4.20.028.58) three ways:
over the LAN (VXI-11), at GPIB address 28 through an 82357B, and over USB
(pyvisa-py).

## Works

The same on each:

- Identity, the getters, frequency, level, output on and off, `set_fm()`
  and `fm()`, and the range refusals.
- `serial_poll()` and `local()`; over USB they are USB488 class requests
  (`usb488_link`).
- A read with nothing to say raises `TimeoutError`, and `settle()` then
  has the generator answering.

## Worth knowing

- A setter takes about 50 ms and a getter 8 ms.
- A deviation beyond the carrier's limit is not always refused.  At a
  100 MHz carrier an LF rate of 5 MHz was refused (-222) and a deviation
  of 1 MHz was refused (-221), but a deviation of 50 MHz sent next was
  taken and read back.
- The first level below -120 dBm after one at or above it queues -221,
  "Settings conflict;Level Underrange", and is taken all the same.  The
  lowest level is -145 dBm.
- Over USB there is no device clear.  A read that times out has
  pyvisa-py send `INITIATE_ABORT_BULK_IN` (`usb488_link`); the timed-out
  read above had it sent, and the generator went on answering.

## Not tried

- `system_preset()` and `reset()`.
