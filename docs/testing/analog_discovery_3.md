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

## Not tried

- A device open in another process (WaveForms, say): `chosen()` refuses
  it by FDwfEnumDeviceIsOpened; only the fake has been open.
- More than one Analog Discovery 3.
