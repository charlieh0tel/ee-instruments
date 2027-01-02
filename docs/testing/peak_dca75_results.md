# peak_dca75_results

Tried on frames of a DCA75 with firmware 0029.

## Works

- A silicon PNP transistor (2N3867S), its leads and values: see
  docs/testing/peak_dca75.md.
- A silicon NPN transistor (2N5088): hFE 421 at 5.00 mA, VCE(sat) 23 mV.
- An NPN Darlington (MPSA13): hFE 22,080 at 4.99 mA, VBE 1.468 V at 5 mA of
  IB, VCE(sat) 0.673 V, no base-emitter shunt.
- A 5.6 V Zener diode: VF 0.764 V and VR 5.547 V, each at 5.00 mA.
- A silicon diode (1N914): VF 0.698 V at 5.00 mA.
- A red LED: VF 1.798 V at 5.00 mA.
- An N-channel MOSFET with a body diode (STF7LN80K5): VGS(on) 4.84 V at
  5.01 mA, VGS(off) 3.41 V at 0.005 mA, gm 17 mA/V, RDS(on) 0.9 to 1.3 ohm,
  body diode 0.63 V.  VDS(sat) is 5 to 6 mV, near what the unit resolves.
- A positive 3.3 V regulator (MCP1703T-3302E) without its output capacitor:
  no component found in one test, and in the next VOUT 3.18 V, IQ 0.003 mA.
- An N-channel JFET (2N5457): VGS(off) -1.242 V at 0.005 mA, VGS(on) 0.199 V
  at 3.169 mA, gfs 3.60 mA/V, RDS(on) 270 ohm.  Source and drain are reported
  as alike.

## Not tried

Decoded by the structures of Peak's PC software, and tested on frames made
from them, not on a part: a PNP Darlington, a germanium and a digital
transistor; P-channel and depletion mode MOSFETs, IGBTs and P-channel JFETs;
SCRs and triacs; two diodes, or a bicolor LED; a negative regulator;
shorted leads; empty leads; a low battery.
