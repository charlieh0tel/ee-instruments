# Modules

What each module of `src/ee_instruments/` does.  What each driver was tried
on is in `docs/testing/<module>.md`.

- **agilent-82357** -- not of this repository: the package
  [agilent-82357](https://github.com/charlieh0tel/agilent-82357), a
  dependency, which is the Agilent 82357A and 82357B USB/GPIB adapters'
  pyvisa backend (`@agilent82357`) and the `agilent_82357` command
  ([README](../README.md#agilent-82357-usbgpib-adapter))
- **calibration_file** -- `SavedCalibration`, a network analyzer's
  calibration as read from it: the identity, the date, the type, the
  measurement it was made on, a response calibration's standard if
  given, the kit, the stimulus and the error coefficient arrays (file
  version 2; a version 1 file, which has no measurement, is read); `json()` is its file's
  text and `parse()` reads one, refusing what is not of the form
- **calibration_kit** -- `parse()` reads a calibration kit definition, a
  TOML file, as a `Kit`: a label, the analyzer's built-in kit it
  modifies, and by standard number each standard's type, offset delay
  (s), offset loss (ohm/s), offset Z0 (ohm), minimum and maximum
  frequency (Hz) and, for an open, C0 to C3 (1e-15 F, 1e-27 F/Hz,
  1e-36 F/Hz^2, 1e-45 F/Hz^3)
- **dmm** -- `Dmm`, a SCPI multimeter.  Setters send their commands and
  raise if the meter queues an error; nothing is read back, so a value the
  meter rounds or coerces is taken (a 3 V range becomes the 10 V range).
  `configure()` sets a function, its range (or auto) and integration time,
  or for frequency and period its aperture; a setting the function lacks
  raises `ValueError` before anything is sent.  `configure_trigger()` sets
  the trigger source (immediate, bus, external), delay (or automatic),
  trigger count and sample count, each checked against the model's limits
  first; `set_autozero()`.  Getters read what the meter has: `function()`,
  `range_()`, `auto_range()`, `nplc()`, `aperture_s()`, `trigger_state()`
  (a `TriggerState`), `autozero()`, and `terminals()`, the front or rear inputs
  in use.  `read_value()` is one reading, `read_values()` all of them
  (`READ?`); with a bus trigger, `initiate()`, `trigger()` (`*TRG`), then
  `fetch_values()` (`FETCh?`).  Each of the three takes `timeout_s` (the
  class's `TIMEOUT_S` unless given) for a long measurement; a reading
  that does not come raises `TimeoutError` after `recover()`, which ends
  the measurement by a device clear and drops a late answer
- **function_generator** -- `FunctionGenerator`, the interface every
  function generator implements: `set_waveform()` takes a `Waveform`
  (function, the load it drives, frequency, amplitude in Vpp, Vrms or dBm,
  offset, a square wave's duty cycle), which refuses what its function
  lacks when made and is checked against the model's limits before anything
  is sent; `waveform()` reads what the generator has; `set_output()` turns
  the output on or off
- **hpgl** -- `svg()` draws HP-GL plotter instructions as an SVG picture,
  cropped to what is drawn: lines by pen and line type, labels with their
  size and direction, the scaling points and user units; an instruction
  it does not draw is skipped and logged, whatever its parameters; a
  number with an exponent raises `ValueError`, HP-GL having none.  The plotter's defaults, dash
  patterns and pen colors are not from an instrument's manual
- **hp_33120a** -- HP 33120A function / arbitrary waveform generator, a
  `FunctionGenerator` by SCPI: a waveform goes in one `APPLy`, with nothing
  read back; frequencies are from 100 uHz; the output is held off by a
  burst waiting for a bus trigger nobody sends, which leaves the offset on
  it and does not work for noise or DC: `set_output(False)` reads the
  carrier (`FREQ?`), refuses one outside a burst's 10 mHz to 5 MHz and
  sets the burst count the carrier needs (`BM:NCYC`); `output()` reads
  whether it is held; `set_sync()` and `sync()` are
  the SYNC terminal, whose signal the generator tried kept for a square
  wave when off; `download_arbitrary()` puts a waveform of 8 to 16000
  points in volatile memory and `select_arbitrary()` names the one the
  USER function makes (`arbitrary()`, `arbitrary_names()`);
  `store_arbitrary()` copies it to non-volatile memory under a name,
  replacing a stored one of that name, and `delete_arbitrary()` deletes
  one.  `APPLy` ends the burst, so `set_waveform()` reads
  whether the output is held off and, if it is, sends each setting alone
  in its place: the output stays held and no signal appears; a waveform a
  burst cannot hold is refused.  Tried on a 33120A through
  an 82357B, by what the generator read back and by its output on an
  oscilloscope; `docs/testing/hp_33120a.md` says what
- **hp_34401a** -- HP 34401A multimeter, and the Keysight 34461A, which
  answers its commands the same: a `Dmm` that refuses an integration time or
  aperture it lacks, or an integration time on a function without one (only
  DC volts, DC current and resistance take one); `initiate()` reads the
  model and the trigger and sample counts and refuses more readings than
  the model stores, 512 on a 34401A and 10,000 on a 34461A (which would
  drop the oldest with no error); tried on a 34461A and on two 34401As through an 82357B; `set_high_impedance()` sets DC volts' input resistance to
  >10 Gohm on the 100 mV to 10 V ranges, or 10 Mohm, and `high_impedance()`
  reads it; `start_statistics()`
  (the min-max math function) and `statistics()`, the minimum, maximum, mean
  and count of the readings since
- **hp_8560e** -- HP 8560E spectrum analyzer, 30 Hz to 2.9 GHz, a
  `SpectrumAnalyzer` by its own commands, not SCPI (`CF`, `SP`, `FA`, `FB`,
  `RL`, `AT`, `RB`, `VB`, `ST`, `DET`), from the user's guide, 08560-90158:
  a setter waits (`DONE?`) and raises if the analyzer lists an error
  (`ERR?`) that was not listed when the connection opened: a programming
  error (100 to 199), a hardware fault or a user error (900 to 999), with
  nothing read back; the hardware errors listed at open, which can
  persist, are logged once then, `hardware_errors()` reads them all, and
  `error_codes()` every code listed;
  `take_sweep()` is `SNGLS`, `TS` and a bounded wait, and raises
  likewise; `find_peak()` is `MKPK HI`, `MKF?` and `MKA?`; `trace()` is 601
  points in format P (`TDF P`, `TRA?`), in the analyzer's amplitude unit;
  `preset()` is `IP`; `identity()`, `serial_number()` and
  `firmware_revision()`, and `options()`, those `ID?` lists; `plot()` is
  the display as HP-GL; `dump_state()` is the state and the values that
  have a query, stopping at one not answered (the device clear after it
  presets); `restore_state()` sets those of them a command sets, each
  parsed as a number, checked against the command's range and written
  anew, and passes over the tracking generator's on an analyzer without
  Option 002; `read_memory()` reads the configuration memory, which holds
  the calibration constants, or the program ROM, by undocumented commands,
  and reads every answer however it ends, but for a timeout; `drain()`
  reads answers left unread.  A device clear presets the analyzer, so
  opening it sends none and keeps the front panel's setup: it asks `ID?`,
  which must answer a model number, reads answers left waiting from
  before if it does not (`InstrumentError` if that does not help), then
  reads the errors; a sweep that timed out is cleared, and so preset.  A
  value out of range is clamped by the analyzer without an error, so the
  checks before sending are the only ones.  Tried on an 8560E, `drain()` and
  opening with an answer left waiting included;
  `docs/testing/hp_8560e.md` says what was and what was not (among it an error that is not a
  programming error raising)
- **hp_8662a** -- HP 8662A and 8663A signal generators, by HP-IB program codes
  (nothing read back), each a `Connection`:
  `HP8662A(resource_manager, resource_name)`, as every driver here.
  Opening sends nothing, `reset()` is a device clear and closing returns
  the generator to local.  `set_power()` keeps the level for
  `set_output(True)` while the output is off and sends it at once while
  it is on.  The level limits are the data sheet's: +13 to -139.9 dBm on
  the 8662A (not tried on a generator), +16 to -129.9 dBm on the 8663A.
  The resource's `::INSTR` is in capitals, as pyvisa takes it.
  Used on generators through python-vxi11; not tried through pyvisa
- **hp_53132a** -- HP 53132A counter as a time-interval counter (`tic`);
  noise rejection is its hysteresis percentage, read back as on at the
  most and off at the least, `ValueError` at one between; `continuous()` and `reference_check()` read `INIT:CONT` and
  `ROSC:EXT:CHEC`
- **hp_436a** -- HP 436A power meter, a `Connection` by its single-character
  program codes: `HP436A(resource_manager, resource_name)`, as every
  driver here.  Opening sends a device clear and closing returns the
  meter to local; `zero_meter()`, `read_with_settling_dBm()` and
  `reading()`, a 14-byte output message read by count and parsed to a
  `Reading` (value, status, range, mode, mantissa, exponent).  A reading that
  does not come raises `NoReading`; one whose status is not measurement
  valid, or whose mode is not the one asked, raises `InvalidReading`
  (`reading()` for any message, `read_with_settling_dBm()` for the
  settled one); bytes that are not an output message raise `BadMessage`;
  `TimeoutError` is a zero or a reading that did not settle in the time
  given.  The
  resource's `::INSTR` is in capitals, as pyvisa takes it.  Tried on a
  436A through an 82357A, with an 8482A on the meter's reference; 
  `docs/testing/hp_436a.md` says what was tried
- **hp_5334** -- HP 5334A and 5334B universal counters, 100 MHz, by HP-IB
  program codes (`FN`, `AT`, `GA`, `XA`), from the operating and
  programming manual, 05334-90028.  Written from the manual and tried on
  a 5334B through an 82357A and an E5810A gateway:
  `docs/testing/hp_5334.md` says what was tried and what was not, and the
  module's docstring how the 5334B differs.  It stands apart from `tic`, which is SCPI, and shares its
  `Slope`, `Coupling` and `Attenuation`.  `configure()` takes a `Setup` (a
  `Function`, and optionally `Inputs`, a `Gate` and `Arming`), checked
  against the model's limits and what the function disallows before
  anything is sent, the function first and a restart (`RE`) last, but in
  a totalize, where a function given alone is sent alone: any other code
  zeroes the count, so `totalize-stop` alone holds it and
  `totalize-start` alone resumes it; no arming code goes to the voltmeter, trigger-levels and
  peaks functions, which disallow them all; a level off its 20 mV step or
  a gate time off 1 ms is refused; `set_inputs()`, `set_gate()` and
  `set_arming()` send one group.  A setter reads the status byte by a
  serial poll and, only if it has the error or the failure bit, asks for
  the error (`TE`, which restarts the measurement) and raises, after a
  device clear, which ends the error state; a measurement read in the
  error's place is dropped; nothing is read back, the counter having no
  query of a setting.  At x10 attenuation the trigger level at the
  connector is ten times the level given.
  `reading()` is the next measurement, with a bound, as a `Reading` (its
  kind and value; an overflow is a kind); `read_ti()` is seconds, or `None`
  for none in time; `levels()` and `peaks()` select the read-levels
  functions; `status()` is the status byte by a serial poll;
  `initialize()` is `IN`, `restart()` `RE`; `set_math()`, `set_hold()`
  (`WA`), `store()` and `recall()` (5334A).  Opening it asks for the
  error if the status byte has one (kept as `error_at_open`), then sends a device clear, which
  changes no setting but aborts the measurement in progress and zeroes a
  totalize count
- **hp_8753a** -- HP 8753A vector network analyzer, a `NetworkAnalyzer`
  by its HP-IB mnemonics (not SCPI).  Written from the manual; tried on
  an 8753A but for calibration: `docs/testing/hp_8753a.md` says what was
  and what is still to check.  Opening sends a device clear and reads nothing but
  answers, so it takes well under a second through a gateway.  The
  analyzer's "CAUTION: SWEEP TIME INCREASED" (error 11) is logged and is
  no refusal.  A
  setter sends, waits (`OPC?;NOOP;`) and raises if the error queue
  (`OUTPERRO`) or the event status register reports an error; nothing is
  read back.  `preset()`; `set_channel()`; `set_stimulus()`,
  `set_measurement()`, `set_display_format()`, `set_averaging()`,
  `restart_averaging()`, `set_correction()` (a calibration on or off), `set_continuous()`, `autoscale()`;
  `set_marker()`, `search()` (maximum or minimum), `markers_off()`.
  Getters read what the active channel has: `stimulus()`, `measurement()`,
  `display_format()`, `averaging()`, `correction()`, `continuous()`,
  `marker()` (a `MarkerState`), `test_set()`, `identity()`.  `take_sweep()`
  waits on `OPC?;SING;` (or `NUMG`) for no longer than it is told;
  `data()` reads the trace in binary (`FORM2;OUTPDATA;`, 32-bit
  floating point behind a `#A` header and a two-byte length), then
  clears the device, or in ASCII (`FORM4;OUTPDATA;`) with
  `binary=False`;
  `frequencies_hz()` is worked out from the stimulus; `measure_each()`
  refuses forward and reverse S-parameters together without an 85046A/B
  test set; `measure_columns()` is `measure_each()` with whether
  correction was on for each measurement, read once it is selected (a
  calibration is of one parameter, p. 5-9): it raises `Uncorrected` for
  an uncorrected measurement, and for several measurements without a
  two-port calibration, unless `uncorrected=True`; `plot()` reads the display as HP-GL (`OUTPPLOT`), which
  `hpgl.svg()` draws.  `set_frequency_list()` replaces the frequency
  list (`ListSegment`s: 30 segments and 1632 points at most) and selects
  the list sweep; the segments the list has are counted
  (`SEDI 30;SEDI?;`) and deleted first, and the points are then read
  (`POIN?`): a total that is not the new segments' raises
  `SettingsMismatch`.  `set_power_sweep()` (`PowerSweep`) and
  `set_cw_time_sweep()` (`CwTimeSweep`) set the sweeps at one frequency;
  `stimulus_values()` is then each point's dBm or seconds, where
  `frequencies_hz()` raises; `cw_frequency_hz()`.  `channel()` is the
  active channel as the driver last made it (1 after `preset()`, what
  `set_channel()` set, `None` when not known), not read from the
  analyzer, which has no query for it.  `save_register()` and
  `recall_register()` (`SAVEn`, `RECAn`, 1 to 5, each waited for 30 s at
  most) save and recall the instrument state with its frequency list
  and limit tables; a calibration saved with it is lost at power off,
  and a recall leaves `channel()` `None`.  `learn_string()` reads the
  instrument state as one binary block (`OUTPLEAS`: `#A`, a two-byte
  length, then 3000 bytes at most), header and all, then clears the
  device; it holds the settings, the frequency list and the limit
  tables, and no calibration, calibration kit or trace.
  `restore_learn_string()` refuses a block whose header or length is
  wrong before sending, sends `FORM1;INPULEAS;` and the block in one
  message, waits (`OPC?;NOOP;`, 30 s at most unless told), raises if
  the analyzer reports an error and leaves `channel()` `None`.
  `set_limit_table()` replaces the active
  channel's limit table (`LimitSegment`s: a stimulus value, upper and
  lower limits and a `LimitType`, sloping, flat or point; 15 at most),
  its segments counted and deleted first likewise; nothing then checks
  the table;
  `set_limit_lines()`, `set_limit_test()` and `limits()` (a
  `LimitState`); `limit_results()` (`OUTPLIML`: a `LimitPoint` a point,
  pass, fail or untested, which `verdict()` sums up),
  `limit_at_marker()` (`OUTPLIMM`) and `limit_failed()` (`ESB?`, either
  channel, latched, cleared by the read)
  - Calibration kits: `select_kit()` selects one of the four built in
    (7 mm, 3.5 mm, type N 50 ohm, type N 75 ohm) or the user kit and
    checks it is selected; `kit()` reads which is; `define_kit()` sends a
    `calibration_kit.Kit` as the user kit (`kit_commands()`: the base kit,
    `MODI1`, each standard's `DEFS`, type, C0 to C3 and offsets, `COAX`,
    a load's `FIXE`, `LABK`, `KITD`, `SAVEUSEK`) and selects it.  A preset selects the 7 mm kit
  - Calibration: `calibrate()` makes a response, S11 one-port, S22
    one-port, full two-port or one-path two-port calibration of the
    active channel at its stimulus (`calibration_steps()`): it calls
    `prompt` with what to connect, measures each standard and waits for
    it (`OPC?`) no longer than it is told, saves (`SAV1`, `SAV2`,
    `RESPDONE`), turns correction on and checks that it is.  `sex` is the
    test port's, for a kit with an open and a short for each (type N);
    a full two-port or S22 calibration needs an 85046A/B test set
  - Saved calibrations: `calibration_type()` reads which calibration
    the channel has; `read_calibration()` reads it as a
    `calibration_file.SavedCalibration`, with the measurement it is on
    and its error coefficient arrays in ASCII (`FORM4;OUTPCALCnn;`), and
    refuses with correction off, or (`NotRestorable`) in a list, power or
    CW-time sweep; `restore_calibration()` checks the type, the number of
    arrays and their points before sending, sets the stimulus, checks the
    number of points, selects the measurement, sends the type and each
    array (`INPUCALCnn`, each written within 60 s or `TimeoutError`
    after a device clear), `SAVC`, takes a sweep, turns correction on and
    checks that it is
- **hp_e3631a** -- HP E3631A triple output DC power supply (+6 V at
  5 A, +25 V and -25 V at 1 A), by SCPI, from the user's guide,
  E3631-90002.  `set_limits()` takes an `Output` and `Limits` (a voltage,
  negative for the -25 V output, and a current limit), checked against
  the output's range before anything is sent, in one `APPLy`, which also
  selects that output at the front panel; nothing is read back.
  `limits()` reads what the supply has and `measure()` the voltage and
  current at the terminals, each naming its output and selecting
  nothing; `set_outputs_on()` and `outputs_on()` are the one switch of
  all three outputs; `set_tracking()` and `tracking()` have the -25 V
  output follow the +25 V output.  Opening sends no reset.  Tried on an
  E3631A through an 82357B, its +6 V output only;
  `docs/testing/hp_e3631a.md` says what was tried
- **keithley_2015** -- Keithley 2015 THD multimeter: a `Dmm` with distortion
  (`configure_distortion()`: THD, THD+N, SINAD, with its filters), nothing
  read back; a set fundamental (20 Hz to 20 kHz), the cutoffs (20 Hz to
  50 kHz), the highest harmonic (2 to 64) and SINAD in percent are refused
  before anything is sent; the shaping filter is a `Shaping`; the
  acquisition of the fundamental is checked for errors; refuses an
  integration time or aperture outside its limits; `configure_trigger()` also
  turns continuous initiation off
- **keysight_53230a** -- Keysight 53230A counter as a time-interval counter
  (`tic`); `timeout_s()`, `probe(c)`, `sample_count()`, `trigger_count()`
  and `reference_frequency_hz()` read what it has
- **keysight_mso** -- Keysight InfiniiVision 4000 X-Series oscilloscope (a
  `ScpiInstrument`).  Setters send their commands and raise if the scope
  queues an error; nothing is read back, so a value the scope rounds or
  clamps is taken (a scale to three digits, an offset to its range):
  `set_channel()` (`ChannelSetup`: scale, offset, `Input` (coupling and
  impedance together: DC or AC at 1 Mohm, DC at 50 ohm, sent in the order
  the scope takes), bandwidth limit, probe ratio, display), `set_timebase()`
  (`Timebase`: scale, position, reference), `set_edge_trigger()`
  (`EdgeTrigger`: channel, level, slope, sweep), `set_glitch_trigger()`
  (`GlitchTrigger`: a pulse's polarity and width range, level, noise
  reject), `set_main_timebase()`, `set_acquire_type()`
  (normal, average with its count, high resolution, peak),
  `set_segmented()` and `set_real_time()` (segmented memory, with
  `segment_count()`, `select_segment()`, `segment_time_tag()`), each
  ending any acquisition first (`end_acquisition()`: `:STOP`, then the
  status polled, with a bound, until the scope takes commands),
  `set_canfd_channel()` and `set_decode_display()`;
  `setup()` and `load_setup()` (every setting, saved and restored);
  `solo_channel()` (one analog channel displayed, the pods off) and
  `prepare_channel()` (mask test off, `*RST`, the channel solo, its
  `Input` and probe ratio, both read back); `reset()` turns the mask test
  off before `*RST`; `setup_canfd_decode()` (`CanFdBus`: bit
  rates, sample points, threshold; a `CanTrigger`); `wgen_arb()` (an
  arbitrary waveform on the built-in generator, 8192 points at most).  A
  setup raises `ValueError` when made with values the scope would not
  take, a `CanFdBus` and a `GlitchTrigger` by the programmer's guide's
  limits.  Getters
  read what the scope has, as types of their own that take any state:
  `channel()` (a `ChannelState`), `timebase()` (a `TimebaseState`, with the
  mode), `trigger_mode()`, `edge_trigger()`, `glitch_trigger()`,
  `acquire_type()`, `averages()`, `acquire_mode()`, `segments()`,
  `selected_segment()`, `can_decode()`, `can_trigger()`,
  `decode_display()`, `wgen_output()`, `wgen_points()`, `mask_test_on()`,
  `run_state()`, `triggered()` (the trigger latch, `:TER?`).  What starts or stops an acquisition, starts the eye
  test or switches the generator's output is written without `*OPC?`: `run()`, `single()`,
  `stop()`, and, the error queue then checked, `wgen_arb()`'s output,
  `wgen_off()` and `start_canfd_eye()`; `stop_mask_test()` raises if the
  test is still on afterwards;
  `acquire_single()` waits for a single acquisition by polling status
  queries that answer at once, and ends the acquisition if it does not
  finish in time or is cancelled; `get_png()`, `get_lister()`, `setup()`
  and `get_mask()` raise `TimeoutError` for a block query left
  unanswered, the connection then settled; `load_mask()` and
  `load_setup()` wait with `*OPC?`; `waveform()` fetches a channel's record as
  times and volts, scaled by its `Preamble`, and refuses a zoomed timebase;
  `measure_channel()` makes a
  `Measurement`, infinite when the scope cannot measure it.  Tried on an
  MSO-X 4054A over the LAN, `end_acquisition()` and `triggered()`
  included; not tried on it: a block query's `TimeoutError`, and
  `reset()`'s mask test off
- **network_analyzer** -- `NetworkAnalyzer`, the interface a vector
  network analyzer implements: `set_stimulus()` takes a `Stimulus` (a
  linear or log frequency sweep by start and stop, or `Stimulus.centered()`
  by center and span; points, source power, IF bandwidth, sweep time),
  checked against the model's limits before anything is sent, and
  `stimulus()` reads what the analyzer has; `set_measurement()` (S11, S21,
  S12, S22, or A/R, B/R, A/B, A, B, R), `set_display_format()`,
  `set_averaging()` and their getters; `take_sweep()` takes one sweep or
  several and waits no longer than it is told; `data()` is the trace as
  complex numbers at `frequencies_hz()`; `measure_each()` sweeps each of
  several measurements, `TWO_PORT` being a Touchstone two-port file's
- **rs_smb100a** -- Rohde & Schwarz SMB100A signal generator, by SCPI; a
  setter raises if the generator queues an error and reads nothing back;
  `output()`, `frequency_hz()`, `power_dBm()` and `fm()` read what it has.
  A level below the range the level error is specified over (below
  -120 dBm on the one tried) is taken, and the generator's "Level
  Underrange" notice is logged, not raised.
  Tried on an SMB100A over the LAN, over GPIB on an 82357B adapter and
  over USB; over USB there is no device clear, and `serial_poll()` and
  `local()` are USB488 class requests (`usb488_link`)
- **signal_generator** -- `SignalGenerator`, the interface every generator
  implements: frequency, power, output and internal FM, each model's ranges checked
  before anything is sent
- **scpi** -- `Connection`, an instrument's open resource, the base for
  one with no error report to read; `MessageInstrument`, the base for a
  message-based instrument
  of any command language, which supplies `errors()` and `wait()`, and
  `ScpiInstrument`, the base for SCPI drivers: device clear,
  stale-output flush and error-queue drain on open (over USB pyvisa-py
  has no device clear: the clear is logged and left out, seen on an
  SMB100A, and `usb488_link` says why none is added; a USB instrument
  needs a udev rule for its vendor and product ID); `reset()` (`*RST`,
  waited for); `settle()`, after a timed-out read, aborts the pending
  operation where the resource can (its own `abort()`, or, for a driver
  whose `ABORT_CHANNEL` is true, `vxi11_link`), then a device
  clear, tried twice for an E5810A gateway; `flush()` raises
  `EndlessOutput` after 100 messages or 10 s, so it is not for an
  instrument that answers every read; an `open()` that fails closes the
  resource; every I/O error of a read is raised as `TimeoutError`;
  `read_bytes()` reads a count of bytes as they come and
  `write_bytes()` sends bytes as they are; `serial_poll()` reads the
  status byte of a resource that has one, and of a pyvisa-py USB
  instrument by USB488's READ_STATUS_BYTE (`usb488_link`); `local()`
  returns the instrument
  to its front panel (the resource's `local()`, pyvisa's
  `control_ren()` with go to local for a GPIB instrument, VXI-11's
  `device_local`, or USB488's GO_TO_LOCAL for a pyvisa-py USB
  instrument), logged and not done where the resource cannot; `set()`
  sends commands, waits and raises on a refusal, with nothing read back; a
  `Parameter` is a
  header and a `Codec` (`FLOAT`, `INT`, `BOOL`, `keyword(Enum)`) that makes
  a typed value's command and parses its answer, read with `get()`;
  `expect()` reads one back and raises `SettingsMismatch` unless it is
  the value given, for a setting made once that all else depends on;
  `check_errors()` raises on reported errors (`InstrumentError`; a SCPI
  instrument's are `ScpiError`; or a subclass
  given), `clear_errors()` logs and drops them.
  `resource_manager(resource_name)` is the pyvisa resource manager for a
  resource name, and what every command and bench script here opens its
  instruments with: a name starting `GPIB<board>::`, as
  `GPIB0::22::INSTR`, is address 22 on an Agilent 82357 adapter
  (`pyvisa.ResourceManager("@agilent82357")`), whose boards the
  environment variable `AGILENT_82357_BOARDS` assigns by serial number
  (`GPIB0=MY64433027,GPIB1=MY51234567`; without it, in the order of
  their serial numbers); any other name (`TCPIP::...`, `USB0::...`) is
  pyvisa-py's (`"@py"`).  Resources of one backend share its manager.
  Tried through it: `Keithley2015` and `RhodeSchwarzSMB100A` on an
  adapter; no command or bench script
- **vxi11_link** -- what pyvisa-py's VXI-11 session leaves out.  `local()`
  is `device_local` for a resource's link.  The abort channel is for a
  resource behind
  a LAN/GPIB gateway (`TCPIP::<gateway>::gpib0,<address>::INSTR`): only
  for a driver whose `ABORT_CHANNEL` is true (it is false unless set, and
  no driver sets it true), opening such a resource makes a second link to
  the device, destroyed at once, to learn the abort port, and
  `GatewayLink.abort()` calls `device_abort` for the resource's link.
  `scpi` imports this module only when it uses it; it uses pyvisa-py's
  internals, so pyvisa-py is held to 0.8 (`pyproject.toml`).
- **usb488_link** -- what pyvisa-py's USB instrument
  (`USB0::...::INSTR`) leaves out, by USB488 class requests: `local()` is
  GO_TO_LOCAL and `status_byte()` is READ_STATUS_BYTE, the status byte
  read from the interrupt-IN endpoint, or from the answer for an
  interface that has none.  Each asks the interface's capabilities
  first, once for a resource; any other resource is told apart and sent
  nothing.  No device clear: USBTMC's INITIATE_CLEAR left an SMB100A
  refusing every write until its USB cable was replugged (the module's
  docstring).  `scpi` imports this module only when it uses it; it uses
  pyvisa-py's internals, as `vxi11_link` does.  Tried on an SMB100A through `rs_smb100a`: the
  status byte (0x04 with an error queued, 0 once it was read; about 90
  polls a second) and go to local
  **The abort is not tried on a gateway**; `docs/testing/vxi11_link.md`
  lists what to check
- **spectrum_analyzer** -- `SpectrumAnalyzer`, the interface every swept
  analyzer implements: `set_sweep()` takes a `Sweep` (frequencies as a
  `CenterSpan` or a `StartStop`, reference level, detector, and
  attenuation, resolution and video bandwidth and sweep time, each a value
  or left to the analyzer), checked against the model's limits before
  anything is sent; `sweep()` reads what the analyzer has; `take_sweep()`
  takes one sweep and waits for it, with a bound; `find_peak()` puts the marker
  on the highest point and reads it; `trace()` reads the trace, its
  amplitudes and their frequencies
- **tic** -- `TimeIntervalCounter`, the base for time-interval counters:
  `configure(measurement)` checks the model, resets and sets every setting
  of a `Measurement`, a channel 1 to channel 2 time interval, armed at once
  or by an external edge (`Arm`), with a measurement timeout (5 s by
  default, 0.01-2000 s), and sets the resource's timeout to suit.  Given a
  timebase (`reference`, internal or external) it sets it with automatic
  selection off (on the 53230A, where they are non-volatile, writing only
  the timebase settings that differ, each read first; the source always
  when the counter was selecting it itself), reads the timebase back
  (`SettingsMismatch` if it is otherwise) and checks an external reference
  (`NoExternalReference`); without one it leaves the timebase as it is.  Each input's `Channel` is
  its level, slope, coupling, impedance (50 ohm or 1 Mohm), attenuation (x1 or x10;
  the 53230A's 5 V or 50 V range), 100 kHz low-pass filter and noise
  rejection (the 53132A's most hysteresis); an impedance or level outside
  the counters' range raises `ValueError`.  `set_channel(c, channel)` and
  `set_reference(reference)` set one input or the timebase alone, with no
  abort or reset.  Setters raise `WrongModel` for another model and
  `ScpiError` if the counter queues an error; but for the timebase nothing
  is read back, so a
  level the counter rounds to its step is taken.  Getters read what the
  counter has: `channel_state(c)` (a `ChannelState`), `arm()` (an
  `ArmState`), `function()` (it starts with `TINT`), `reference()` and
  `reference_auto()`.
  `read_ti()` is one interval in seconds, or `None` when no pulse came
  within the measurement timeout
- **touchstone** -- `touchstone()` makes a Touchstone version 1 file's
  text (`.s1p`, `.s2p`) from frequencies and S-parameters: option line
  `# HZ S RI R 50`, comment lines first, a two-port line in the order
  S11 S21 S12 S22; `ports_of()` is a suffix's number of ports
