# check_instruments

Its tests use fakes.  One run on instruments, of every table of a site's
settings, is under "Seen"; the rest is not tried.

## Seen

The run had a 3 s timeout in place of each driver's own (but the
scope's), which the command no longer has, and no wait after a timeout
behind a gateway, which it now has.

- hp_8560e behind the gateway, keysight_mso on a LAN socket and
  rs_smb100a on its LAN port: the identity printed.
- hp_436a, hp_8662a and e5810a: `opened: no identity query`.
- A serial port that was not there (tiny_gtc, unplugged):
  `no such resource:` with the port's ENOENT.
- A GPIB instrument that was not connected, behind a gateway (hp_33120a):
  `failed: error creating link: 3`.
- A LAN instrument that was not connected (hp_34401a):
  `timeout: socket.timeout: The instrument seems to have stopped
  responding.`
- keysight_33500b, a 33512B switched on and on the LAN, which answers
  its own command: the same `timeout: socket.timeout: ...`.  Which step
  timed out is not known: the link's opening has pyvisa-py's own time,
  and the 3 s was the resource's from then on.  keysight_53230a gave the
  same line.
- Two counters set to one GPIB address behind the gateway (hp_53132a,
  hp_5334, both tables with one resource): both `timeout:`.
- After those two, behind the same gateway and in this order: hp_8560e
  answered, hp_8662a opened, then hp_8753a (`VI_ERROR_IO`), hp_e3631a
  and keithley_2015 each `timeout:`.  Whether those three were on is not
  recorded.
- `[tiny_pfa]` while the unit streamed its log (firmware
  v1.2.00-234-g8d2dc65): `version` got no echo.  What was read in the
  2 s of `tiny_pfa.COMMAND_TIMEOUT_S` was the echo and the log's lines
  with characters missing (`vesion\r` for `version\r\n`), then whole
  lines.  The command ended there in a traceback, with no line for the
  table; it is now the line `failed: 'version': no echo, got ...`.

## Not tried

- Every table of the site's settings, each instrument on: a line each
  with its identity, exit status 0.
- The 33512B and the 53230A, on, at their drivers' own timeouts: whether
  each answers, and if not, which step of the opening times out.
- An instrument whose host name does not resolve: over VXI-11
  `no such resource: HOST: host not found: ...`; over a socket and for
  the gateway's page, the resolver's error; over HiSLIP, pyvisa's
  `VI_ERROR_RSRC_NFOUND`, which does not name the host.
- An instrument switched off, of each transport: behind the gateway, on
  its own LAN port (VXI-11, HiSLIP, a socket), on USB, on a serial port.
  Which of `timeout:`, `refused:`, `no such resource:` and `failed:` each
  gives, and how long it takes at the driver's timeout.
- A GPIB address with no instrument, behind the gateway: whether the
  8662A's and the 436A's `opened: no identity query` still comes, since
  neither is asked anything.
- The instrument checked after one behind the same gateway timed out:
  that the wait of `scpi.GATEWAY_BUSY_S` from the timeout's return is
  enough for it to answer, the driver's `settle()` having sent its device
  clears in between.
- Two tables with one address, both checked: one instrument with two
  drivers, opened twice in turn.
- What each instrument shows after: left in remote, its measurement
  ended by the device clear, its settings as they were.
- The scope while a mask test runs, on LAN and on USB.
- `[analog_discovery_3]` named, and that it is not opened when not.
- `[labjack_t7]` with a host.
- `[tiny_pfa]` while a `tiny_pfa log` runs: whether the characters
  missing above went to that command, which reads the same port, and so
  whether its log has a gap or a bad line; and whether `version` alone,
  sent to a unit streaming its log with no other reader, is answered and
  leaves the stream whole.
