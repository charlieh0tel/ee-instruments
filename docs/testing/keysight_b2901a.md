# keysight_b2901a

Not tried on an SMU.  The commands and ranges are the B2900 Series SCPI
command reference's, B2910-90030, edition 8.

## To check

- `bench/keysight_b2901a.py`, into an open output or 1 kohm or more.
- Opening by HiSLIP (`::hislip0::INSTR`) and by VXI-11 (`::inst0::INSTR`):
  the device clear, and that the output and the source stay as they were.
- `set_source()` and `source()` of a voltage and of a current source, each
  read back as set with no error queued, at the ranges' ends.
- What the SMU does with a limit outside its DC envelope, such as 20 V at
  a 3 A limit, which the driver does not check.
- `set_output()` and `output()`.
- `measure()` with the output on into a known resistor, and with it off:
  whether `MEASure?` turns the output on, as `INITiate` and `READ?` do
  under `OUTPut:ON:AUTO`.
- `sweep()`: the points against the levels set, the timeout on a long
  sweep, and the output's state and level after it.
- `MAX_SWEEP_POINTS` (2500) against the unit's license and firmware.
