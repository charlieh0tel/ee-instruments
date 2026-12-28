# bjt

Wiring for an NPN device in TO-3, with the base driven through four 470 ohm
resistors in parallel and read by a 34461A.  The pins are as in the NTE53
and 2N6308 data sheets; check the device's own.

![Wiring for an NPN device](bjt_wiring_npn.png)

Wiring for the storage time of an NPN device in TO-3, driven by both outputs
of a 33512B in parallel, 25 ohm together, and seen by an MSO-X 4054A.  The
supply's -, the generator's shells and the probes' ground clips meet at one
point, joined to the emitter by one short lead.  The voltages are for a
forced beta of 10 each way.

![Wiring for storage time, an NPN device](bjt_storage_wiring_npn.png)

Tried on a simulated circuit (tests/fake_bjt.py), and on 2026-12-27 with a
B2901A, an SPD1305X behind 117 ohm and a 34461A:

- 10 ohm from collector to emitter, the base open: refused as a short at
  20 mA and 1 V, the base not driven, both outputs off.  The B2901A read the
  resistor as 10.059 ohm, 4-wire.
- An NPN power device with its base's lead not on the base: 1.3 uA at 1 V, and
  reversed 10 mA at 0.605 V, none of it in the base's lead.

- All three tests on a 2N6308, the power profile: hFE 20.7 at 0.1 A, 24.7 at
  1 A and 24.2 at 2 A; VCE(sat) 0.140 V at 2 A.
- The 34461A through a 5 ms pulse: IB 2.836 mA between pulses and 1.990 mA
  in them, about five readings in each pulse, 1 uA of noise.
- The same reading from 0.5 to 7 ms into the pulse: hFE within 0.1% at
  36 mA, and 0.7% higher at 1.14 A, 5 V.

Storage time, on 2026-12-27 with an SPD1305X, an 8.14 ohm load, a 33512B and
an MSO-X 4054A, by scripts with the settings of the power profile's
`[storage]`: IC 1 and 2 A, IB a tenth of it each way, 50 us pulses at 100 Hz,
64 averaged.  From IB's fall to 90% to the collector's 10%; the rise is the
collector's, 10% to 90%.

| Device | Storage, 1 A | 2 A | Rise, 1 A | 2 A |
|---|---|---|---|---|
| 1854-0657 #3 | 3.28 us | 1.86 us | 0.29 us | 0.29 us |
| 1854-0657 #4 | 6.11 us | 3.80 us | 0.39 us | 0.39 us |
| MJ6308 #1 | 5.15 us | 3.98 us | 0.20 us | 0.21 us |
| MJ6308 #2 | 4.79 us | 3.69 us | 0.17 us | 0.18 us |
| MJ16012 O1 | 6.68 us | 5.30 us | 0.58 us | 0.56 us |
| 2N6308 R1 | 1.70 us | 1.07 us | 0.46 us | 0.39 us |
| NTE53 #1 | 3.79 us | 3.00 us | 0.67 us | 0.66 us |
| NTE53 #2 | 3.45 us | 2.69 us | 0.63 us | 0.63 us |

- Two runs of a device agree within 1.5%, but 2N6308 R1's at 1 A, 1.74 and
  1.66 us.  The 1854-0657 at 2 A were run once.
- The collector peaks at 17 to 30 V at 1 A and 37 to 67 V at 2 A, from the
  inductance of the load and its leads.
- With the lead to the collector off, the check at 2 V reads 0.03 V there
  before the pulse, and the base 0.65 V in it.
- The drive's noise, about 1 V, triggers the scope on channel 1; on the
  collector it does not.
- The two 1854-0657 were measured with the grounds joined at the emitter,
  the others as drawn above.

## Not tried

- `bjt storage` on instruments: the figures above are from the scripts it
  was made from, and its analysis gives the same from their records.
- The polarity check on a PNP device.
- The SMU's measurement ranges held below its current limit: whether a
  current beyond the range reads as `overflow`, `limited` or neither.
- Self-heating above 1.2 A.
- Oscillation of a power device at the end of its leads (needs a scope; a
  ferrite bead at the base is the usual cure).
- `--no-meter` against the meter on the same device.
- The turn-off order on Ctrl-C, on the outputs.
- A 34401A in place of the 34461A, and an E3631A in place of the SPD1305X.
- A PNP device.
