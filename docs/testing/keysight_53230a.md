# keysight_53230a

What `src/ee_instruments/keysight_53230a.py` was tried on, what was seen, and what is
not tried or still to check.

Tried on a 53230A (firmware 03.02): configure(), read_ti(), each timebase,
the 50 V range and a level in it, the low-pass filter, noise rejection,
external arming on each slope, the timeouts and every getter.  With no
external reference connected the check queued +580; with a 10 MHz one it
passed and the counter measured.  Setting the timebase it already has
writes nothing.  An impedance of 75 ohm becomes 50 ohm and a level of
0.333 V on the 50 V range becomes 0.325 V, with no error.

Tried too by GPIB (address 3) through an 82357A: every getter, configure(),
read_ti() (a time interval, and None after the timeout with external arming
and no arm signal), set_channel(), external arming, and set_reference() to
internal and, with no reference connected, to external (+580).
