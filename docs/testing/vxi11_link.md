# vxi11_link

The abort does not work on an E5810A.  It has worked only against a fake
server (`tests/fake_vxi11.py`).

## Seen on an E5810A

`has_listener()`, by check_instruments: true for a 436A, an 8560E, a
53132A, a 4263B and an E4418B, which then opened and, but the 436A, which
has no identity query, answered; false at five addresses with nothing on.

Its bus commands, sent by a script, at ten addresses:

- NDAC read 1 at five with an instrument, a 436A among them, and 0 at five
  with none, in 20 ms each.
- Without the gateway's talk address it read 0 at every one.
- An instrument there was left in remote: addressed to listen, REN on.

## To check of the listener

- An instrument switched off but still cabled: not known whether it
  listens.
- A GPIBEE: whether it answers the bus commands or refuses them.
- Another client using the bus meanwhile: the commands take no lock.

## The abort, on an E5810A

With an 8560E at `gpib0,11`:

- `create_link` answers an abort port, the same for every link of one core
  connection and another for each connection.
- The port takes connections until the core connection it was given to is
  closed, and refuses them after.  `gateway_link()` closes that connection
  at once, so `abort()` is refused.
- With the port of the session's own connection, still open, `device_abort`
  gets no answer in 5 s: neither with a read pending nor with none, and
  neither from pyvisa-py's RPC client nor by a call built by hand.
- A read the client gave up keeps the gateway waiting until the instrument
  answers or the read's I/O timeout ends: device clears time out, and
  another connection's `create_link` for the device answers error 3.

## Also untried

- The "Clear ALL Pending Operations" button of the E5810A's instruments
  page (`/html/instrumentspage.html`, the form's `whichbutton` set to
  `toexpire`), which the page says makes all timeouts expire at once, for
  every client.  Nothing here uses it.
