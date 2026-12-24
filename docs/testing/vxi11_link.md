# vxi11_link

The abort is not tried on a gateway: it has run only against a fake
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

## To check of the abort, on an E5810A

- That `create_link` on a second connection answers an abort port, and
  that the second link, created and destroyed, disturbs neither the bus
  nor the first.
- That the gateway takes `device_abort` on a new connection for a link
  made on another.
- After a read timed out: that the abort frees the gateway at once, so
  the next operation works with no wait for the rest of the read's
  timeout.
- That the aborted read's RPC then answers error 23 (abort), which
  pyvisa-py drops as a reply to an older call (rpc.py, `do_call`).
- Whether a device clear is still needed after it (`settle()` sends
  one).
- That an abort with nothing pending does nothing.

## Also untried

- The "Clear ALL Pending Operations" button of the E5810A's instruments
  page (`/html/instrumentspage.html`, the form's `whichbutton` set to
  `toexpire`), which the page says makes all timeouts expire at once, for
  every client.  Nothing here uses it.
