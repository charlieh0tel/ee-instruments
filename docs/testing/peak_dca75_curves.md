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

- Ctrl-C and SIGTERM 9 s into `ic-vce`: exit status 130, no file, and the
  unit answers and tests after.

## Worth knowing

- With the collector's supply at 0 V, IC is about -0.02 to -0.03 mA: the
  base's current leaves by the collector.  hFE is then below 0.
- With VCE held, a trace of 6 V or more ends at the 12 V of supply before
  12 mA.
- `ic-vbe` holds VCE within 0.01 V up to about 0.5 mA, and above that to
  what 10 tries reach: 3.58 V at 4 V set and 10.7 mA.
- The unit may turn itself off in the middle of a curve: it leaves the bus,
  the command fails with `Input/Output Error`, and writes no file.

## Not tried

- On a fake only: an NPN transistor, a digital transistor, a diode;
  `id-vds` and `id-vgs` of a MOSFET and a JFET, N and P; `igbt-ic-vce` and
  `igbt-ic-vge` of an N IGBT; `vout-vin` and `iq-vin` of a positive and a
  negative regulator.
