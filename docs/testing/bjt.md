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

## Not tried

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
