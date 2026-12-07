# usb488_link

What `src/ee_instruments/usb488_link.py` was tried on, what was seen, and what is
not tried or still to check.

Tried on the SMB100A through scpi.Connection: status_byte() read 0x04 with
an error queued and 0 once it was read, about 90 times a second, and
local() was answered success (sent by hand it put the generator back to
its front panel).  Not tried, and written from the standard: the status
byte of an interface with no interrupt-IN endpoint.
