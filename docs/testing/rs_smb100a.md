# rs_smb100a

Tried on an SMB100A (option SMB-B120, firmware 4.20.028.58) three ways:
over the LAN (VXI-11), at GPIB address 28 through an 82357B, and over USB
(pyvisa-py).

## Works

The same on each:

- Identity, the getters, frequency, level, output on and off, `set_fm()`
  and `fm()`, and the range refusals.
- Over the LAN: the command, its `status`, `output`, `preset`, `query` and `fm`:
  `set_external_fm()` AC and DC coupled, read back with the output off, and
  `set_fm_off()`.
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
- Levels, read 2026-12-23 with the output off: `POW? MIN` and `POW? MAX`
  answer -145 and 14 dBm at every frequency from 100 kHz to 20 GHz, and
  `SOUR:POW:LIM:AMPL?` 14.
- A level above the one specified queues -221, "Settings conflict;Level
  Overrange", and is taken.  Stepping up in 0.5 dB, the notice first
  came at 4.5 dBm at 100 kHz; 5.5 dBm at 500 kHz, 990 kHz, 1, 2 and
  10 MHz; 10.5 dBm at 15, 20, 22.9, 23, 25, 30, 40 and 50 MHz; 11.5 dBm
  at 75 and 100 MHz, 1, 2.89, 6, 12 and 20 GHz.  The steps lie somewhere
  in 100 to 500 kHz, 10 to 15 MHz and 50 to 75 MHz.
  `SPECIFIED_MAX_DBM` is from these, the lower level between two
  frequencies probed.
- `SOUR:POW:LIM:AMPL`, the level limit, stays through `preset()`.  A level above
  it queues -221, "Settings conflict;Pep value greater than defined limit",
  and `POW?` answers the level sent all the same; what comes out was not
  measured.
- -120 dBm queues nothing and -130 dBm queues the underrange notice, at
  every frequency tried; between them was not probed.
- The first level below -120 dBm after one at or above it queues -221,
  "Settings conflict;Level Underrange", and is taken all the same.  The
  lowest level is -145 dBm.
- Over USB there is no device clear.  A read that times out has
  pyvisa-py send `INITIATE_ABORT_BULK_IN` (`usb488_link`); the timed-out
  read above had it sent, and the generator went on answering.

## Not tried

- `reset()`.
- `set_external_fm()` with a signal at MOD EXT.  With raw SCPI, AC coupled, 1.2 V
  peak to peak from a 33512B at 5 kHz gave 3 kHz.
