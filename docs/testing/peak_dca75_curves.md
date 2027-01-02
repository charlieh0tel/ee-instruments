# peak_dca75_curves

Tried on a DCA75 (serial 097139, firmware 0029, hardware 0001) on USB, with a
2N3867S, a silicon PNP transistor, on its leads: red to the collector, green
to the emitter, blue to the base.  The unit's test has its hFE as 58.9 at
5 mA.

## Works

- Each transistor curve with its default ranges, CSV and plot.  Signs are
  reversed, the part being PNP:

  | Curve | Points | Time | Result |
  |---|---|---|---|
  | `ic-vce` | 255 | 39 s | IC 1.90 mA at VCE 6.91 V, IB 34.0 uA; 10.88 mA at 4.83 V, 170.2 uA |
  | `hfe-vce` | 255 | 74 s | hFE 56.0 at VCE 6.91 V, IB 33.9 uA; 59.5 at 4.17 V, 101.8 uA |
  | `hfe-ic` | 76 | 53 s | hFE 37.2 at VCE 2 V, IC 0.147 mA; 58.1 at 2 V, 8.40 mA; 60.5 at 6 V, 4.76 mA |
  | `ic-ib` | 77 | 50 s | IC 8.38 mA at VCE 2 V, IB 143.8 uA; 4.60 mA at 6 V, 76.1 uA |
  | `ic-vbe` | 234 | 64 s | IC 0.100 mA at VBE 0.507 V, 1.34 mA at 0.576 V, 10.22 mA at 0.633 V, VCE 2 V |

- A 2N5457, an N-channel JFET: VGS(off) -1.24 V by the test.  `id-vds` and
  `id-vgs` with 25 points, default ranges otherwise:

  | Curve | Result |
  |---|---|
  | `id-vds` | ID 0.244 mA at VDS 11.44 V, VGS -0.9 V; 3.34 mA at 9.38 V, 0.2 V |
  | `id-vgs` | ID 0.0114 mA at VGS -1.2 V, 3.30 mA at 0.2 V, VDS 6.85 V |

- A 2N5088, a silicon NPN transistor, hFE 421 at 5 mA by the test: each
  transistor curve.  hFE 417 at 1.67 mA and 402 at 9.60 mA, VCE 2 V.
- An MPSA13, an NPN Darlington, hFE 22,080 at 5 mA by the test: each transistor
  curve, from 0.09 uA of IB.  IC 10.90 mA at VCE 2 V, IB 0.457 uA; hFE 18,600
  at 1.90 mA and 23,800 at 10.90 mA, VCE 2 V.
- A 5.6 V Zener diode: `diode`, IF 0.745 mA at VF 0.713 V and 11.85 mA at
  0.789 V; `zener`, IR 0.006 mA at VR 5.035 V, 0.35 mA at 5.526 V and 9.83 mA
  at 5.560 V.
- A 1N914, a silicon diode: `diode`, IF 0.899 mA at VF 0.616 V and 11.56 mA
  at 0.744 V.  `zener` refuses it.
- A red LED: `diode`, IF 0.070 mA at VF 1.556 V and 11.60 mA at 1.897 V.
  `zener` refuses it.
- An STF7LN80K5, an N-channel MOSFET, VGS(on) 4.84 V at 5 mA by the test:
  `id-vgs`, ID 0.261 mA at VGS 4.252 V and 8.48 mA at 5.001 V, VDS 2.4 V;
  `id-vds`, 2.52 mA at VDS 0.736 V and 4.81 mA at 8.23 V, VGS 4.775 V.
- An MCP1703T-3302E, a positive 3.3 V regulator, without its output
  capacitor: `vout-vin` and `iq-vin`, VOUT 3.291 V at VIN 3.34 V and 3.14 to
  3.24 V, unsteady, from 3.86 to 12.35 V; dropout 0.010 V at 2.56 mA; IQ up
  to 0.079 mA in dropout and 0.004 to 0.013 mA above it.
- Ctrl-C and SIGTERM 9 s into `ic-vce`: exit status 130, no file, and the
  unit answers and tests after.

## Worth knowing

- With the collector's supply at 0 V, IC is about -0.02 to -0.03 mA: the
  base's current leaves by the collector.  hFE is then below 0.
- A base current of 0.1 to 0.45 uA takes up to 0.43 s to settle, the longest
  with the part saturated.  IB is read with a standard deviation of about
  0.004 uA.
- With VCE held, a trace of 6 V or more ends at the 12 V of supply before
  12 mA.
- `ic-vbe` holds VCE within 0.003 V, or 0.1%, where 20 tries reach that: a
  Darlington's at 9.8 mA was 1.88 V at 2 V set.  The CSV has the VCE measured.
- With VGS below about -0.5 V, a trace to 12 V of supply ends early: the gate
  cannot go that far below the source.
- The unit may turn itself off in the middle of a curve: it leaves the bus,
  the command fails with `Input/Output Error`, and writes no file.

## Not tried

- On a fake only: a digital transistor; `id-vds` and `id-vgs` of a P-channel
  MOSFET and a P-channel JFET; `igbt-ic-vce` and `igbt-ic-vge` of an IGBT;
  `vout-vin` and `iq-vin` of a negative regulator.
