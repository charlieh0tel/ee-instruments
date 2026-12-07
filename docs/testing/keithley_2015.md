# keithley_2015

What `src/ee_instruments/keithley_2015.py` was tried on, what was seen, and what is
not tried or still to check.

Tried on a 2015 (firmware B15): terminals(), autozero, trigger delays (read
back to 1 ms), several readings by READ? and by INIT and FETCh?, bus and
external trigger sources, and each frequency and period aperture.  A range
of 3 V takes the 10 V range with no error; 2000 V is refused (-222), as is
a fundamental of 1 MHz.  configure_distortion() was tried with a set
fundamental and with one acquired before every reading, and each cutoff.
Not tried: the highest harmonic, a shaping filter other than none, and
what the meter queues when an acquisition finds no signal.
