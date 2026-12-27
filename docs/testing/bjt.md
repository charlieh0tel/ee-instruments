# bjt

Tried on a simulated circuit (tests/fake_bjt.py), and on 2026-12-27 with a
B2901A, an SPD1305X behind 117 ohm and a 34461A:

- 10 ohm from collector to emitter, the base open: refused as a short at
  20 mA and 1 V, the base not driven, both outputs off.  The B2901A read the
  resistor as 10.059 ohm, 4-wire.
- An NPN power device with its base's lead not on the base: 1.3 uA at 1 V, and
  reversed 10 mA at 0.605 V, none of it in the base's lead.

## Not tried

- `measure` past the polarity check on a transistor.
- The polarity check on an NPN and a PNP device, and with a lead off.
- IB read by the meter through a pulse: that the 34461A's readings show the
  pulse at 5 ms, and that they settle within it.
- The SMU's measurement ranges held below its current limit: whether a
  current beyond the range reads as `overflow`, `limited` or neither.
- IC and VCE settled 2.5 ms into the pulse: the same with a longer delay.
- Self-heating: hFE at 2 A, 5 V with a 5 ms pulse against a shorter one.
- Oscillation of a power device at the end of its leads (needs a scope; a
  ferrite bead at the base is the usual cure).
- `--no-meter` against the meter on the same device.
- The turn-off order on Ctrl-C, on the outputs.
- A 34401A in place of the 34461A, and an E3631A in place of the SPD1305X.
- A PNP device.
