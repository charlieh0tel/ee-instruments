# vxi11_link

What `src/ee_instruments/vxi11_link.py` was tried on, what was seen, and what is
not tried or still to check.

To check on an E5810A:

- that `create_link` on a second connection answers an abort port, and
  that the second link, created and destroyed, disturbs neither the bus
  nor the first;
- that the gateway takes `device_abort` on a new connection for a link
  made on another;
- after a read timed out: that the abort frees the gateway at once (the
  next operation works, with no wait for the rest of the read's timeout);
- that the aborted read's RPC then answers error 23 (abort), which
  pyvisa-py drops as a reply to an older call (rpc.py, `do_call`);
- whether a device clear is still needed after it (settle() sends one);
- that an abort with nothing pending does nothing.

Another thing to try for a gateway left busy: the "Clear ALL Pending
Operations" button of the E5810A's instruments page
(`/html/instrumentspage.html`, the form's `whichbutton` set to `toexpire`),
which the page says makes all timeouts expire at once, for every client.
Not tried, and nothing here uses it.
