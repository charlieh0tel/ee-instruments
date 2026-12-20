# labjack_t7

Tried on a T7-Pro (serial 470035215, firmware 1.0299, hardware 1.35) on
the LAN by Ethernet, by Modbus TCP.

## Works

- Every address in labjack_t7_registers' table, read from the device:
  `TEST` 0x00112233, `PRODUCT_ID` 7, `HARDWARE_VERSION` 1.35,
  `FIRMWARE_VERSION` 1.0299, `HARDWARE_INSTALLED` 0xF, `SERIAL_NUMBER`
  470035215, `LAST_ERR_DETAIL` 0, `INTERNAL_FLASH_READ_POINTER` 0, and
  for AIN0, 1, 14 and 15 `AIN#`, `AIN#_RANGE` 10, `AIN#_NEGATIVE_CH` 199,
  `AIN#_RESOLUTION_INDEX` 0 and `AIN#_SETTLING_US` 0; `DAC0` -1.0e-05 and
  `DAC1` 0.0055, read only.
- Discovery: a Modbus read of `SERIAL_NUMBER` sent as UDP to
  255.255.255.255:52362 was answered from the device's address, port
  52362, with the same transaction ID.
- `connect()` by host, by serial number, and by both; a wrong serial
  number with the host is refused.
- `configure_ain()` and `read_ain()` on AIN0 and AIN15: range 1 V,
  resolution index 12 and settling 50000 us; AIN0 differential with AIN1;
  each channel then set back to its defaults.
- `configure-ain` with one option: AIN0 `--settling 500`, then
  `--range 1`, then no option, left range 1 V and settling 500 us, the
  others unchanged.
- `calibration()` and `dump-calibration`: the 164 bytes at flash
  0x3C4000, read 26 registers at a time after setting the pointer, are
  big-endian floats; every slope, center and offset is near its nominal
  value, and each NSlope is negative.
- The CLI's `identify`, `read-register`, `write-register` (AIN registers),
  `configure-ain` and `read-ain`.
- From the screw terminals, an Analog Discovery 3 as source and meter,
  GND common: its W1 into AIN0, AIN1 to GND; its scope channel 1 on
  DAC0; its DIO0 on FIO0.  W1 is set within +-10 mV +-0.5 percent (AD3
  datasheet), so levels are checked to that.  Each stream 100 scans/s,
  1000 scans (2000 for the DAC), numbered without gaps:
  - AIN0-1 at +-0.1 V, stream resolution index 1 (the default): W1 at
    0 V read -1.823 mV, sd 0.170 mV; at 50 mV, +48.292 mV, a step of
    50.11 mV.  A 10 Hz sine, 100 mV peak to peak: fit 9.9999 Hz,
    amplitude 50.21 mV, residual 0.20 mV rms.  W1 at 0 V, by resolution
    index: 4, sd 0.061 mV; 8, 0.025 mV.
  - AIN0-1 at +-10 V, index 4: W1 at 0 V read -1.47 mV, sd 0.19 mV; at
    4 V, 3.99475 V; at -4 V, -3.99762 V.  A 10 Hz sine, 8 V peak to
    peak: fit 9.9999 Hz, amplitude 3.99714 V, residual 0.53 mV rms.
  - `write-dac 0` at 1.25, 2.5, 4, 4.5 and 4.8 V read 1.2555, 2.5102
    (scope's 5 V range), 4.0099, 4.5104 and 4.8124 V (50 V range); at
    4.9 V, 4.9109 V; at 4.95 and 5 V, 4.913 V: DAC0 tops out there.
    During a stream, 1 and 3 V read 1.0125 and 3.0160 V; the stream
    lost no scan.
  - `write-fio 0 high` read high on DIO0, `low` low, twice each.
  - Timing within a scan: W1 also on AIN2 and AIN3, the AD3's scope
    channel 2 on SPC; AIN0, AIN2 and AIN3 single-ended, the scan list in
    that order, stream resolution index 1.  A sine's fitted phase lag
    behind AIN0, over 2 pi times its frequency, is the channel's offset
    in the scan.  All at +-10 V, 2 V peak to peak at 50 Hz, 1000
    scans/s: AIN2 0.21 degrees (11.7 us), AIN3 0.43 (23.9 us), twice.
    SPC is high (3.27 V) through a stream and low between conversions:
    low at 0 to 0.5 us, high to 6.2, low to 12.4, high to 18.1, low to
    24.3, high to 30.1, low to 30.6; three conversions 11.9 us apart.
    AIN3 at +-0.1 V, the others +-10 V, 150 mV peak to peak at 5 Hz, 100
    scans/s: AIN2 1.76 degrees (0.978 ms), AIN3 3.56 (1.978 ms); SPC
    high from 0.6, 1002.6 and 2004.4 us, each about 5.7 us: every
    channel settles about 1 ms when one is at +-0.1 V.
    AIN3 at +-1 V, the others +-10 V, 1.5 V peak to peak at 50 Hz, 200
    scans/s: AIN2 3.61 degrees (200.6 us), AIN3 7.24 (402 us), twice;
    SPC high from 0.6, 202.6 and 404.4 us: every channel settles about
    200 us when one is at +-1 V.
- AIN0 at +-10 V and AIN1 to AIN4 at +-1 V, single-ended, stream
  resolution index 0 (Table A.1.7 has 585 scans/s): 1169 and 1200 scans/s ran 20 s without a gap, 1210 and
  1220 ran 2 s; 1230, 1260 and 1300 gave ScanOverlap before scan 0.  A
  scan of 813 to 820 us: 4 x 202 us, the first channel not settled.
  STREAM_SETTLING_US read 199.5 after.
  With no rate check in the driver: `stream 0 1 2 3 4 --rate 1169`, 3 s
  without a gap; `--rate 1300` printed "stream: scan overlap before
  scan 0", exit 1, STREAM_ENABLE 0 after.

## Worth knowing

- A read of AIN15 (ground, +-10 V) took 4.3 ms at resolution index 0,
  1.5 ms at 8, 4.2 ms at 9, 159 ms at 12, and 209 ms at 12 with 50000 us
  settling, each with the request.
- A read of 126 registers is answered; 127 is refused with exception 3,
  `LAST_ERR_DETAIL` 2313 (MODBUS_INVALID_NUM_REGISTERS), so modbus_tcp
  keeps to the specification's 125.  A one-register read of a 32-bit
  register (4990) is refused the same way.
- `LAST_ERR_DETAIL` holds its code after it is read.
- Reading `INTERNAL_FLASH_READ` leaves `INTERNAL_FLASH_READ_POINTER`
  where it was: two reads of 2 registers gave the same words.
- Reads of 28 and 32 registers from `INTERNAL_FLASH_READ` were answered;
  the driver keeps to 26, the datasheet's "about 25" rounded to an even
  number.
- An `AIN#_RANGE` between ranges is not refused: 5 became 10 and 0.5
  became 1, with `LAST_ERR_DETAIL` unchanged.
- `AIN#_RESOLUTION_INDEX` 13 is not refused, and reads back 13; the driver
  refuses it.
- `AIN1_NEGATIVE_CH` 2 is refused, error 2373
  (AIN_NEGATIVE_CHANNEL_INVALID); `AIN0_SETTLING_US` 60000 is refused,
  error 2371 (AIN_SETTLING_INVALID).

## Stream packets

Seen on internal-clock streams of AIN0 and AIN15, +-10 V, 100 samples a
packet, read from TCP port 702 by a script that wrote the registers
itself.

- The packets' transaction IDs start at 0 and go up by one a packet.
  The unit ID is 0, not the datasheet's 1; labjack_t7_stream does not
  check it.
- The first sample of every stream that began with AIN0, left open, was
  65534 (10.12 V), and AIN0 then fell over a few scans to about 0.6 V.
  With AIN15 (ground) first in the scan list, its first sample read
  0.2 mV, as the rest did.  The 65534 is the open input's, not the
  stream's; scan 0 is not dropped by the driver.
- A reader stalled 4 s at 1000 scans/s, with a 2 kB receive buffer:
  20 packets of status 2940, each with 100 samples and a backlog 100
  less than the last (1946 down to 46), so the backlog counted samples,
  not the datasheet's bytes.  Then one packet of status 2941,
  additional 2389 (2387 on a second run): its first 46 samples, the last
  backlog, were old data, then one scan of 0xFFFF, then new data.  The
  transaction IDs had no gap.  Status 0 followed.
- A burst of 6000 scans with the same stall delivered 12000 samples that
  were not 0xFFFF, 6000 scans, with 2387 skipped as well: the skipped
  scans are not in the burst's count, and the separator is no scan.
- A burst's last packet has status 2944 and additional the number of
  samples in it that are data (60 of 100 for a burst of 130 scans); the
  rest are 0xFFFF.

## Stream

Internal clock, AIN0 (open) and AIN15 (ground), by `start_stream()`.

- 1000 scans/s for 2 s: 2000 scans, numbered 0 to 1999; AIN0's first
  read 10.12 V (its first sample, 65534), then about 0.84 V; AIN15 about
  0.5 mV.  STREAM_ENABLE was 0 after.
- A reader stalled 4 s at 1000 scans/s, the data connection's receive
  buffer set to 2 kB: auto-recovery was logged once, then `SkippedScans`
  of 2186 scans, the next scan 4509, after scan 2322.  The last scan of
  an 8.09 s run was 8084, so the numbering kept time across the gap.
- STREAM_ENABLE written 1 by hand before a start: the start logged it,
  stopped it and streamed.  `stream-stop` printed `stopped`, then `no
  stream was running` (error 2620, STREAM_NOT_RUNNING).
- Refused before anything was written: resolution index 9.  The device
  itself started 50001
  scans/s on 2 channels (its rate read 50251) and 5000 scans/s on 2
  channels at +-1 V, whose first packet had status 2942; it refused
  100000 on 2 channels (2608), 513 samples a packet (2618), 2 channels
  at +-0.01 V (2621), and STREAM_RESOLUTION_INDEX 9 (2606).
- AIN0 at +-0.1 V reads back from AIN0_RANGE as 0.1000000015, its
  FLOAT32; the range is matched at that precision.  A 100 scans/s
  stream of it read 0.1012 V, the open input at the range's top.
- `stream 0 15 --rate 1000 --scans 5`: the header, then scans 0 to 4.
  `stream 0 --rate 100` sent SIGINT after 2 s: 80 scans, exit 130,
  STREAM_ENABLE 0 after.  The run before it, killed without SIGINT,
  left a stream running, which this one logged and stopped.
- STREAM_SCANRATE_HZ_ACTUAL (4494) is an illegal address on firmware
  1.0299.

## Stream settings, by what the device did

The scan list AIN0-1, AIN2-3 (+-1 V), AIN4-5, AIN6-7, AIN8-9 (+-0.1 V),
AIN10-11 (+-10 V), each differential, and AIN12 single-ended (+-10 V):
seven channels, set by `configure_ain()` (each its own range and
negative channel), streamed on the internal clock, resolution index 0.

- The stream settles every channel alike.  With STREAM_SETTLING_US 0
  (automatic), it read back 9.5 us for lists at +-10 V, 199.5 us with a
  +-1 V channel and 999.5 us with a +-0.1 V channel, the list's highest
  gain deciding; a single channel read 9.5 us at any range.  Written
  500, it read back 499.5.
- A scan lasts about the settling times the channels after the first:
  - automatic (999.5 us): 165 scans/s ran, 170 gave status 2942
    (ScanOverlap) in every packet; a scan of about 6.0 ms, 6 x 1.0 ms;
  - AIN4 and AIN6 alone: 1000 scans/s ran, 1100 overlapped;
  - 500 us: 320 scans/s ran, 340 overlapped; about 3.0 ms, 6 x 0.5 ms.
- Table A.1.7 has, for this list, its +-0.1 V, 8-channel rate: 120
  scans/s at resolution index 0 or 1; at 2 and up, 7 channels at
  +-0.1 V are not supported.  The table assumes the device's automatic
  settling.  165 scans/s ran.
- Table A.1.8 (same page as A.1.7) gives the interchannel delay, the
  time between samples in a scan, for the highest gain: at resolution
  index 1, 15 us at +-10 V (8 us above 60k samples/s), 210 us at +-1 V,
  1040 us at +-0.1 V.  The 7-channel runs above give 980 to 1010 us at
  +-0.1 V: `sample_offsets_us()` steps by the table's delay, so it is
  long by up to 6% (180 us at the seventh channel).  "Channels in a scan
  list are input or output as quickly as possible after the start of a
  scan, in the order of the scan list", one at a time
  (https://support.labjack.com/docs/3-2-1-stream-timing-t-series-datasheet).
- STREAM_EXTERNAL_CLOCK_DIVISOR read 1 on firmware 1.0299 before any
  external-clock stream; ljm_constants gives its default as 0.  The
  driver writes it whenever the clock is external.

## External clock, from the documentation

Not tried on the device; sources as given.

- CIO3 takes the clock (STREAM_CLOCK_SOURCE 2).  "all devices must have
  Stream configured and started before enabling the external clock"
  (https://support.labjack.com/docs/3-2-2-special-stream-modes-t-series-datasheet).
- The edge that starts a scan, the least pulse width and the fastest
  clock are not in the datasheet or LJM's guide.  LabJack's forum
  (https://old3.labjack.com/forums/t7/externally-clocked-stream, not
  read here: the site did not answer) is reported to say each rising
  edge starts a scan, there is no falling-edge option, and the first
  pulse is not seen.  Measure all three.
- CIO3's input: logic low at most 0.5 V, high at least 2.64 V, typical
  transitions 2.1 V rising and 0.9 V falling, 6 V the most on CIO; the
  device is 3.3 V logic and 5 V tolerant
  (https://support.labjack.com/docs/a-2-digital-i-o-t-series-datasheet).
  3.3 V logic clears the high level by 0.66 V.
- STREAM_SCANRATE_HZ "has no effect on hardware" then; LJM wants the
  fastest rate the clock will give
  (https://support.labjack.com/docs/estreamstart-ljm-user-s-guide).
- "Each scan will start on time, or an error will be thrown if it can't
  for any reason" (https://support.labjack.com/docs/stream-scan-timing):
  a clock faster than a scan takes gives status 2942 (ScanOverlap), as
  on the internal clock.  Nothing says skipped scans, overflow or
  overlap are reported otherwise on an external clock.
- Command-response works during a stream, except reading analog inputs
  (https://support.labjack.com/docs/3-2-stream-mode-t-series-datasheet).
  Scans start from "a top priority hardware interrupt"
  (https://support.labjack.com/docs/stream-scan-timing); nothing says a
  register write delays one, and a late scan would be reported as 2942.

## Long streams

- Packet transaction IDs are 16 bits and wrap; the decoder follows the
  wrap (tests).  At 300 scans/s of 7 channels, 210 samples a packet,
  they wrap every 1.8 h.
- Scan numbers are Python integers; they do not overflow.
- SkippedScans' count is the packet's 16-bit additional field: what the
  device reports for more than 65535 scans lost in one recovery is not
  known.
- Each `start_stream()` reads the ranges and calibration again and
  stops a stream left running; a stream stopped and started again
  numbers its scans from 0.

## Not tried

- `from_settings()` and the command's address from the settings file:
  tried against the fake only.
- `TEMPERATURE_DEVICE_K` (60052): the address is the datasheet's, not
  yet read from the device.
- A T7 without the Pro's high-resolution ADC.
- WiFi and USB.
- Several T7s answering discovery, and a network that drops the
  broadcast.
- A level against a meter better than W1's +-10 mV: none was on AIN0.
- DAC1.
- A stream on an external clock on CIO3 (STREAM_CLOCK_SOURCE 2): CIO3 is
  on the DB15, not the screw terminals; only the fake has run it.  With
  a DB15 breakout: a 10 Hz sine into AIN0-1 at 100 scans/s on the
  external clock, 100 pulses a second into CIO3, 3.3 V logic, started
  after the stream (`stream 0 --rate 100 --external-clock 1 --scans 1000`); drop
  scan 0, since the first pulse may give no scan.
- `aligned()` over several devices' streams: there is one T7.
- FIO0 read by the T7: a read makes it an input.
- The command's `status`: whether a DAC register reads back the volts
  last written.
