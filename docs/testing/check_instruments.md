# check_instruments

Its tests use fakes.  One run on instruments is under "Seen"; the rest
is not tried.

## Seen

- `[tiny_pfa]` while the unit streamed its log (firmware
  v1.2.00-234-g8d2dc65): `version` got no echo.  What was read in the
  2 s of `tiny_pfa.COMMAND_TIMEOUT_S` was the echo and the log's lines
  with characters missing (`vesion\r` for `version\r\n`), then whole
  lines.  The line is `failed: 'version': no echo, got ...`.

## Not tried

- Two tables with one address, both checked: one instrument with two
  drivers, opened twice in turn.
- `[tiny_pfa]` while a `tiny_pfa log` runs: whether the characters
  missing above went to that command, which reads the same port, and so
  whether its log has a gap or a bad line; and whether `version` alone,
  sent to a unit streaming its log with no other reader, is answered and
  leaves the stream whole.

- Every table of the site's settings, each instrument on: a line each
  with its identity, exit status 0.
- An instrument switched off, of each transport: behind the gateway, on
  its own LAN port (VXI-11, HiSLIP, a socket), on USB, on a serial port.
  Which of `timeout:`, `refused:`, `no such resource:` and `failed:` each
  gives, and how long it takes: the 3 s of `TIMEOUT_S` is the resource's
  timeout, and connecting has pyvisa-py's own.
- A GPIB address with no instrument, behind the gateway: whether the
  8662A's and the 436A's `opened: no identity query` still comes, since
  neither is asked anything.
- The instrument checked after one behind the same gateway timed out:
  scpi's notes say a timed-out read leaves the gateway busy for about
  10 s, and nothing here waits.
- That 3 s is enough for each instrument's opening and identity: an 8753A
  mid-sweep, a 34401A at 100 PLC, a counter at a long gate.
- What each instrument shows after: left in remote, its measurement
  ended by the device clear, its settings as they were.
- The scope while a mask test runs, on LAN and on USB.
- `[analog_discovery_3]` named, and that it is not opened when not.
- `[labjack_t7]` with a host; `[tiny_pfa]`; `[e5810a]`.
