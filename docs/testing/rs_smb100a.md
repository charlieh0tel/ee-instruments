# rs_smb100a

What `src/ee_instruments/rs_smb100a.py` was tried on, what was seen, and what is
not tried or still to check.

Tried on an SMB100A (option SMB-B120, firmware 4.20.028.58) over the LAN
(VXI-11, the default resource) and at GPIB address 28 on an 82357B
adapter, the same on each: identity, the getters, frequency, level, output
on and off, set_fm() and fm(), the range refusals, a serial poll and local().
A setter takes about 50 ms and a getter 8 ms.  At a 100 MHz carrier an LF
rate of 5 MHz was refused (-222, "Data out of range") and a deviation of
1 MHz was refused (-221, "Settings conflict"), each raised as ScpiError;
a deviation of 50 MHz sent next was taken without an error and read back
as 50 MHz, so a deviation beyond the carrier's limit is not always
refused: fm() shows what the generator has.  The first level below
-120 dBm after one at or above it queued -221, "Settings conflict;Level
Underrange", and was taken all the same (`:POW?` answered it; the lowest
is -145 dBm): set_power() logs that and does not raise.  A read with
nothing to say is a TimeoutError after the timeout, and settle() then has
the generator answering.  Over USB (`USB0::0x0AAD::0x0054::<serial>::0::INSTR`,
pyvisa-py) the same was tried and the same seen, but for the device clear,
the serial poll and local(), which pyvisa-py's USB instrument has not:
open() and settle() log that there is no clear.  Over USB serial_poll() and local() are
USB488 class requests (usb488_link), tried through the driver: the status
byte was 0x04 with an error queued and 0 once it was read, and local()
was answered success.  Not tried: system_preset() and reset().
