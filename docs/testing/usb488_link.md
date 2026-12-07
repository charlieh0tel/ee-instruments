# usb488_link

Tried on a Rohde & Schwarz SMB100A through `scpi.Connection`.

## Works

- `status_byte()`: 0x04 with an error queued and 0 once it was read,
  about 90 times a second.
- `local()`: answered success, and the generator went back to its front
  panel.

## Not tried

- The status byte of an interface with no interrupt-IN endpoint, which is
  written from the standard.
