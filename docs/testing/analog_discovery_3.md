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
- W1 to scope channel 1 by fly wire: a 1 V sine at 1 kHz (FDwfAnalogOut*
  directly), taken at 1 MHz, 4000 samples, 5 V range, rising edge at 0 V.
  With no hysteresis set, 19 records of 30 had their edge 0.5 ms from
  t = 0 (triggered on the falling slope by noise); with
  FDwfAnalogInTriggerHysteresisSet 0 V, 10; 20 mV, 3; 50 mV, 0; by the
  driver's default, 0 of 100.  With 50 mV, at `position_s` -1.9, -1, -0.3, -0.1, 0, 0.3 and 1 ms, the rising
  zero crossing nearest t = 0 was within 3.4 us of it, as
  `sample_times()` has it.
- Input settling, W1 at 1 V DC on scope channel 1, 1000 samples at
  1 MHz, the ranges alternated: started at once after the change from
  5 V to 50 V, the record read 11.43 V, the 5 V range's gain under the
  50 V range's scale; 1 ms, 10 ms and 30 ms after, the same, or wrong in
  part; 0.1 s and after, 1.019 V.  An offset change from 0 to 2 V and
  back on the 5 V range read wrong at once, right after 10 ms.  With
  `SETTLE_S`: 5 V range 0.998 to 0.999 V, 50 V range 1.019 to 1.020 V,
  each change 0.31 s, a repeat 0.01 s.
- The Analog Out limits, from its FDwfAnalogOut*Info functions: 4
  channels (FDwfAnalogOutCount); W1 and W2 each: nodes bit field 7,
  1 uHz to 100 MHz, amplitude 0.01 to 5 V, offset +-5 V, 1 to 16384
  samples.
  Symmetry 0 to 100 percent.  DwfParamOnClose 1, the outputs stopped on
  close; FDwfAnalogOutIdleGet 2.
- `wavegen(channel=1)`, W1 to scope channel 1, 5 V range (50 V for 9.9
  Vpp), 10000 samples at 1 MHz; the amplitude is half what is sent, the
  peak:
  - Sine 2 Vpp at 1 kHz, offset 0.5 V: -0.501 to +1.499 V, 1000.00 Hz.
  - Square 3 Vpp at 2 kHz, duty cycle 25: +-1.52 V, 2000.00 Hz, high 25.2
    percent of the time.
  - Triangle 4 Vpp at 500 Hz: -1.995 to +1.998 V, 500.00 Hz.
  - Ramp 2 Vpp at 1 kHz: a sawtooth, -1.011 to +0.998 V, mean 0.000 V,
    1000.00 Hz.  At symmetry 50 the library's ramp up rose for half the
    period and held +1 V the rest, mean +0.499 V; at 0, held +1 V.
  - Noise 1 Vpp: -0.470 to +0.444 V.
  - DC -1.25 V: -1.249 to -1.246 V.
  - Sine 9.9 Vpp at 10 kHz: -4.969 to +5.006 V.
  - `waveform()` read each back: function, frequency, amplitude within
    0.1 mV of 2 x the peak, offset within 0.4 mV, symmetry.
  - Applied while stopped, a sine sat at its offset, 0.500 V; a square
    wave at its high level, +1.498 V; stopped after running, the same.
    After the device closed and opened again (DwfParamOnClose 1),
    0.000 V.
- DwfParamOnClose 0, W1 to scope channel 1, a 1 kHz sine of 2 Vpp
  started by `set_waveform()` and `set_output(True)`, 0.708 V rms: after
  the device closed and opened again, by FDwfParamSet before the open
  and FDwfDeviceParamSet after, each 0, it ran on through two records,
  0.703 and 0.702 V rms; `set_output(False)` from another run stopped
  it.  FDwfParamSet 0 alone: the close stopped it.  FDwfDeviceParamSet
  0 alone: an open by the default, 1, stopped it.  So did an open with
  FDwfParamSet 1.
- The command, W1 to scope channel 1: `set sine --load inf --frequency
  1k --amplitude 2` returned, and the sine ran on, 0.706 V rms;
  `output on` was refused; `acquire` read it, 0.706 V rms, and left it
  running; `output off` stopped it.
- Opened without a reset, FDwfAnalogOutNode*Get read 0 for the
  amplitude, frequency and function, not what W1 ran; after
  `set_output(False)`, the frequency was right and the amplitude 0, and
  FDwfAnalogOutConfigure start from a later run gave 0 V.  An Analog In
  record not reset first kept a run before's 2048-sample buffer.

- AnalogIO, from its FDwfAnalogIO*Info functions: 4 channels; V+ set
  0.5 to 5 V, V- -5 to -0.5 V, each read -16 to 16 V; master enable
  settable and readable; the power limit 0 (automatic) to 15.2 W, on USB
  alone 0.6 W.
- V+ to scope channel 2 by fly wire, no load: V+ 3.3 V read 3.304 V on
  the scope, 3.295 V by `supply_voltage()`; 5 V, 5.003 and 5.001 V; V-
  -2.5 V read -2.501 V.  Set on with the supplies off: nothing at the pin
  until `set_supplies_on(True)`.
- DwfParamOnClose 0: V+ at 3.3 V, on, read 3.296 V by
  `supply_voltage()`; after the device closed, the next run read
  2.783 V, the one after 1.270 V, falling: the close turned it off.

- DigitalIO, from its FDwfDigitalIO*Info functions: output enable,
  output and input masks 0xffff.
- Pins 0 and 1 jumpered: `set_dio(levels={0: True})` read 0 and 1 high
  by `dio()`, `{0: False}` none; the same from pin 1; `{0: True, 5:
  True}` read 0, 1 and 5; `{}` none.  DIO0 left high, the device closed
  and opened again (DwfParamOnClose 1): none.  With DwfParamOnClose 0,
  `dio()` read DIO0 high after each of two closes, until `set_dio(levels={})`.

## Not tried

- The scan drive (`start_scan_drive()`, `stop_scan_drive()`): the
  clock on a DIO line, its phase against W1, W2 in antiphase, and the
  sine frequency read back; tested only against the fake.  The
  DigitalOut limits it reads (FDwfDigitalOutInternalClockInfo,
  FDwfDigitalOutDividerInfo, FDwfDigitalOutCounterInfo) have not been
  read from an Analog Discovery 3; the fake's (100 MHz, divider 1 to
  2^31 - 1, counts 0 to 32768) are assumed values.


- A supply under load, and its current or power limit.

- FDwfAnalogInStatusAutoTriggered, by which `acquire()` warns of a record
  taken untriggered after `auto_timeout_s`: written from the SDK manual,
  tried against the fake only.

- A wavegen output into 50 ohm, and its 30 mA limit: no load was
  connected.

- A device open in another process (WaveForms, say): `chosen()` refuses
  it by FDwfEnumDeviceIsOpened; only the fake has been open.
- More than one Analog Discovery 3.

- `from_settings()` and the command's serial number from the settings
  file: tried against the fake only.
