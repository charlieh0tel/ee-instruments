# peak_dca75_results

Tried on frames of a DCA75 with firmware 0029.

## Works

- A silicon PNP transistor (2N3867S), its leads and values: see
  docs/testing/peak_dca75.md.
- An N-channel JFET (2N5457): VGS(off) -1.242 V at 0.005 mA, VGS(on) 0.199 V
  at 3.169 mA, gfs 3.60 mA/V, RDS(on) 270 ohm.  Source and drain are reported
  as alike.

## Not tried

Decoded by the structures of Peak's PC software, and tested on frames made
from them, not on a part: an NPN transistor, a Darlington, a germanium and a
digital transistor; MOSFETs, IGBTs and P-channel JFETs; SCRs and triacs; diodes, LEDs
and Zener diodes, one and two; a voltage regulator; shorted leads; no part;
a low battery.
