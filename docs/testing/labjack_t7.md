# labjack_t7

Tried on a T7-Pro (serial 470035215, firmware 1.0299, hardware 1.35) on
the LAN by Ethernet, by Modbus TCP, not streaming, with nothing on the
inputs.

## Works

- Every address in labjack_t7_registers' table, read from the device:
  `TEST` 0x00112233, `PRODUCT_ID` 7, `HARDWARE_VERSION` 1.35,
  `FIRMWARE_VERSION` 1.0299, `HARDWARE_INSTALLED` 0xF, `SERIAL_NUMBER`
  470035215, `LAST_ERR_DETAIL` 0, `INTERNAL_FLASH_READ_POINTER` 0, and
  for AIN0, 1, 14 and 15 `AIN#`, `AIN#_RANGE` 10, `AIN#_NEGATIVE_CH` 199,
  `AIN#_RESOLUTION_INDEX` 0 and `AIN#_SETTLING_US` 0.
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
- The first sample of every stream, AIN0's, was 65534.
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
- Refused before anything was written: 50001 scans/s on 2 channels at
  +-10 V, and resolution index 9.  The device itself started 50001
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

## Not tried

- A T7 without the Pro's high-resolution ADC.
- WiFi and USB.
- Several T7s answering discovery, and a network that drops the
  broadcast.
- An input with a known voltage on it.
- A stream on an external clock on CIO3 (STREAM_CLOCK_SOURCE 2): it needs
  wiring; only the fake has run it.
- `aligned()` over several devices' streams: there is one T7.
