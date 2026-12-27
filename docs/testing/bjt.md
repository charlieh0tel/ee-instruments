# bjt

Tried on a simulated circuit only (tests/fake_bjt.py): no instrument.

## Not tried

- Each verb on instruments.  First a power resistor of 10 ohm from collector
  to emitter with the base open: the preflight is to refuse it.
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
