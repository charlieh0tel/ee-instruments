# check_instruments

Not tried on any instrument: its tests use fakes.

## Not tried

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
