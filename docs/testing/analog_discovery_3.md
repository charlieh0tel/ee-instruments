# analog_discovery_3

Tried on an Analog Discovery 3 (serial 210415BFB128, revision 3) on USB,
WaveForms 3.25.1 on Linux, with nothing connected to it.

## Works

- The library is found as `libdwf.so` by `ctypes.util.find_library`.
- FDwfEnum finds the device; FDwfEnumDeviceName gives
  "Analog Discovery 3", FDwfEnumSN "SN:210415BFB128" (the prefix and 12
  characters), FDwfEnumUserName "Discovery3", FDwfEnumDeviceType DEVID
  10 and revision 3, FDwfEnumDeviceIsOpened 0.
- FDwfDeviceClose of a handle never opened fails, error code 16 (invalid
  parameter 0) and the message "Device handle out of range" then
  "FDwfDeviceClose", a line each.
- `list`, `identify`, `--serial 210415BFB128 identify`, and
  `--serial NOPE identify`, which says no device of that serial number is
  connected and exits 1.

- The Analog In limits, from its FDwfAnalogIn*Info functions: 2
  channels, 14 bits; 0.05 Hz to 100 MHz; 16 to 16384 samples; range
  5 to 50 V in 2 steps, FDwfAnalogInChannelRangeSteps 5 and 50; offset
  and trigger level +-25 V; hysteresis 0 to 25 V; trigger position
  +-20 s; auto timeout 0 to 21.3909504 s; coupling DC only (bit field 1).
  The defaults: 100 MHz, 16384 samples.
- FDwfAnalogInFrequencySet takes the nearest of 100 MHz divided by a whole
  number: 3 MHz gave 3030303.03 Hz, 33 MHz 33333333.3 Hz, 7 kHz
  6999.86 Hz; 1 MHz gave 1 MHz.
- FDwfAnalogInChannelRangeSet takes the step at or above: 0.5, 4 and 5 V
  gave 5.1705 V (the calibrated range, FDwfAnalogInChannelRangeGet), 6
  and 50 V 59.195 V.
- `acquire --rate 1M --samples 16 --channel 1 --channel 2`, open inputs:
  within 2 mV of 0 V.  `--trigger 1 --level 1 --auto-timeout 0.1`: the
  record auto-triggered, its first sample at -0.5 ms.  `--trigger 1
  --level 1 --timeout 1` with no edge: "no record in 1 s", exit 1.
  `--rate 3M` refused before anything is sent.

## Not tried

- A triggered record against a known edge: that `position_s` puts the
  record's middle after the trigger, as the manual has it, and the times
  `sample_times()` gives.

- A device open in another process (WaveForms, say): `chosen()` refuses
  it by FDwfEnumDeviceIsOpened; only the fake has been open.
- More than one Analog Discovery 3.
