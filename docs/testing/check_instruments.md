# check_instruments

Its tests use fakes.  What was seen on instruments is under "Seen"; the
rest is not tried.

## Seen

At commit 59d3d05, 2026-12-31, every table of the settings, hosts in
parallel, an identity query or a serial poll alone sent and a GPIB
instrument then returned to local: 22 tables in 19.5 s.

- 8 answered: hp_53132a, hp_8560e, hp_4263b and the E5810A's page;
  hp_e3631a, behind a GPIBEE; keysight_53230a, keysight_mso and
  siglent_ssa3000x on the LAN.
- `nothing listens`, behind the E5810A: the 33120A, 5334, 8662A, 8753A,
  2015 and E4418B.
- Host not found: the 34461A, 33512B, SMB100A, B2901A and SPD1305X.
- On USB, not there: the tinyGTC and tiny_pfa.
- hp_8753d, on the 82357B, probably off: a timeout, and a warning that it
  was not returned to local.

The runs below opened each instrument as its own command does, most with a
device clear, left it in remote, and took one table after another.

At commit 3bf692b, which asks a gateway for a listener before opening:

- Behind an E5810A, hp_436a `listening: no identity query`, and hp_8662a,
  off or unplugged, `nothing listens`: both in 0.5 s.  hp_8753a, absent,
  `nothing listens`, then hp_8560e its identity: 0.5 s, with no wait.
- keysight_33500b, a 33512B off the network, over VXI-11:
  `no such resource: HOST: host not found: ...`.
- hp_33120a behind another gateway, a GPIBEE: its identity.  Whether a
  GPIBEE answers the bus commands or refuses them was not looked at.
- Every table of the settings, 21 of them: 57 s, no wait for a gateway,
  against 142 s before.  hp_53132a, hp_8560e, hp_4263b and hp_e4418b
  behind the E5810A, and keysight_53230a over VXI-11 at its driver's own
  timeout, printed their identity.

An earlier run, of every table, had a 3 s timeout in place of each driver's own (but the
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
- `[tiny_pfa]` at commit 26c561d, while a `tiny_pfa log` that had taken no
  lock ran: `in use: held by process N`, exit status 0.  The log's samples
  before, during and after were at most 0.101 s apart, at 0.1 s a sample,
  with no gap row and no false sample.

Threads, read in pyvisa 1.16.2 and pyvisa-py 0.8.1 and run against four fake
VXI-11 gateways at once (tests/test_vxi11_link.py):

- A session has its own socket, transaction numbers and packers.  The
  library's sessions are a dict keyed by a random handle.
- pyvisa makes a backend's one manager without a lock, so
  `scpi.resource_manager()` has one.
- pyusb loads libusb without a lock; importing pyvisa_py does it, before any
  thread is started.
- `scpi.host_resolved()` keeps nothing: it looks a name up again by
  `socket.getaddrinfo()`.
- The agilent-82357 package has a lock for each board (its highlevel.py).

## Not tried

- Every table in parallel with each instrument on: that each answers as
  alone.
- Ctrl-C part way, with a read waiting behind the gateway, on the 82357 and
  on USB: how long it takes, and that each instrument answers after.
- Every table of the site's settings, each instrument on: a line each
  with its identity, exit status 0.
- The 33512B, on, at its driver's own timeout: whether it answers, and if
  not, which step of the opening times out.
- An instrument whose host name does not resolve: over a socket and for
  the gateway's page, the resolver's error; over HiSLIP, pyvisa's
  `VI_ERROR_RSRC_NFOUND`, which does not name the host.
- An instrument switched off, of each transport: behind the gateway, on
  its own LAN port (VXI-11, HiSLIP, a socket), on USB, on a serial port.
  Which of `timeout:`, `refused:`, `no such resource:` and `failed:` each
  gives, and how long it takes at the driver's timeout.
- Behind the gateway, the 8662A when there.  An instrument cabled but
  switched off: whether it listens.
- What a GPIBEE answers to the bus commands.
- The instrument checked after one behind the same gateway timed out:
  that the wait of `scpi.GATEWAY_BUSY_S` from the timeout's return is
  enough for it to answer, no device clear having been sent.
- Two tables with one address, both checked: one instrument with two
  drivers, opened twice in turn.
- A measurement in progress as an instrument is checked: that it goes on,
  on each model; a 5334's totalize count, which is only polled.
- An error queued before, still there after, and an answer left unread,
  dropped.
- What each instrument shows after: in local, its keys working, its
  settings as they were; and that go to local does not end a measurement in
  progress.
- Go to local after a read that timed out behind the gateway: whether the
  second attempt is taken.
- The scope while a mask test runs, on LAN and on USB.
- `[analog_discovery_3]` named, and that it is not opened when not.
- `[labjack_t7]` with a host.
- `[tiny_gtc]` while another program has its port open: `in use: ...`.
- `version` sent to a unit streaming its log with no other reader: whether
  it is answered and leaves the stream whole.
