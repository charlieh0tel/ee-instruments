# ee-instruments

Python drivers for lab test equipment over GPIB/VISA.

## Setup

Dependencies are managed with [uv](https://docs.astral.sh/uv/):

```sh
uv sync
```

Install the hooks so `ruff check` and `ruff format --check` run on staged
Python files (the same checks CI runs), and `.githooks/commit-msg` refuses a
message that credits an AI assistant (AGENTS.md):

```sh
uv run pre-commit install
```

CI also type-checks with mypy (configured in `pyproject.toml`):

```sh
uv run mypy
```

The modules are the `ee_instruments` package (`src/ee_instruments/`); each
module with a `main` is also a command of the same name. Run commands through
uv, which creates/updates `.venv` as needed:

```sh
uv run cal_rf_sensor --sensor rf_sensors/sensors/8482A_SN2652A12432.toml
```

As a library: `from ee_instruments.keysight_mso import KeysightMSO`.  The
package is typed (`py.typed`) and checked with `mypy --strict`.  Extras
beyond the core drivers: `grab` (keysight_mso_grab), `plot`
(rf_sensors/runs/).

## Instruments

- **agilent_82357** -- the command for the Agilent 82357A and 82357B
  USB/GPIB adapters (below: `find`, `load-firmware`, `query`).  A driver
  uses an adapter through pyvisa, given the resource manager of the
  adapters' backend, `pyvisa_agilent82357`:
  `HP8560E(pyvisa.ResourceManager("@agilent82357"), "GPIB0::11::INSTR")`
- **pyvisa_agilent82357** -- the Agilent 82357A and 82357B USB/GPIB
  adapters in user space, on pyusb, as a pyvisa backend: no kernel
  module, no linux-gpib library.  A package beside `ee_instruments` that
  imports nothing of it; `adapter.py` is the adapters' USB side and
  protocol, from the linux-gpib `agilent_82357a` driver's use of the
  protocol and the firmware's code
  ([docs/agilent_82357_protocol.md](docs/agilent_82357_protocol.md)), and
  its docstring has what was seen on the adapters and what is still to
  check.  A read or write that times out is aborted; the adapter
  answering what the protocol does not allow is `AdapterError`, another
  USB error (an adapter unplugged) `usb.core.USBError`.
  `pyvisa.ResourceManager("@agilent82357")` opens
  `GPIB<board>::<address>::INSTR` as pyvisa's `GPIBInstrument` and
  `GPIB<board>::INTFC` as its `GPIBInterface`.  Tried on an 82357A and an
  82357B, each with a Keithley 2015: write, read and query, `read_raw` to
  EOI and in 8-byte chunks, `read_stb`, `clear`, a read that times out
  and the next query, about 95 queries a second, `send_ifc`,
  `group_execute_trigger` and `assert_trigger`, resources closed and
  opened again, both adapters open at once, boards assigned by serial
  number; and at the Keithley's front panel REM following a query,
  `control_ren(address_gtl)`, REN released and asserted, and the manager's
  close.  Not tried: an adapter with the placeholder serial number, two
  adapters of one model, an unplug while open, a second instrument on a
  bus, Ctrl-C during an infinite-timeout wait, SIGTERM.
  `highlevel.py`'s docstring has both lists in full, what each call
  sends, the attributes, the errors and what is not there (secondary
  addresses, locks, events and service requests, `control_atn`,
  `pass_control`).
  - The board number names an adapter: the adapters are numbered from 0 in
    the order of their USB serial numbers.  One with no serial number of
    its own (it says the firmware's placeholder `US12345678`, or its
    serial number cannot be read) comes after those, by USB port.  Or
    each board is given its serial number before the `@`,
    `"GPIB0=MY64433027,GPIB1=MY51234567@agilent82357"`, or in
    `AGILENT_82357_BOARDS` when nothing is before it; the placeholder
    cannot be given.
  - An adapter without firmware has no serial number, so before the
    boards are numbered (a board's first open, and `list_resources()`)
    firmware is uploaded to every adapter that has none.
  - The first session on a board brings the adapter up: it is set up as
    system controller at primary address 21, IFC is pulsed and REN
    asserted.  It stays up, shared by every
    session on the board, until the resource manager is closed: closing a
    resource sends nothing, and opening one again sends no bring-up and
    no IFC.  Closing the manager idles every adapter brought up (REN
    falls) and gives up the USB devices; so does interpreter exit.  A
    process killed outright (SIGKILL, or SIGTERM with no handler of the
    program's; the library installs none) leaves the adapter up and the
    instruments in remote, and the next bring-up tidies it: untalk and
    unlisten, the 9914 reset, IFC, REN, and 100 ms before anyone is
    addressed.
  - `list_resources("?*")` lists each board's `GPIB<n>::INTFC`, and no
    instrument: nothing looks for listeners.  The default query,
    `?*::INSTR`, so matches nothing.
  - A timeout is `VisaIOError` `VI_ERROR_TMO`; an infinite timeout is a
    wait of 24.8 days; an attribute that is not supported is
    `VI_ERROR_NSUP_ATTR`.
  - `write()` and `query()` end what they send with CR LF, pyvisa's
    default `write_termination`, EOI on the line feed, as through any
    pyvisa backend: a driver that wants another sets `write_termination`
    itself.  `read()` strips
    nothing unless `read_termination` is set.
  - An INSTR has `write`, `read`, `query`, `read_raw`, `read_bytes`,
    `write_raw`, `clear` (SDC), `read_stb` (a serial poll),
    `assert_trigger` (GET), `control_ren` (all modes, go to local among
    them), `timeout`, the terminations and `send_end`.  An INTFC has
    `send_ifc`, `control_ren` (assert, deassert, local lockout),
    `send_command`, `group_execute_trigger`, and `primary_address`, the
    adapter's own.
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
  the SYNC terminal.  Not tried on an instrument
- **hp_34401a** -- HP 34401A multimeter, and the Keysight 34461A, which
  answers its commands the same: a `Dmm` that refuses an integration time or
  aperture it lacks, or an integration time on a function without one (only
  DC volts, DC current and resistance take one); `initiate()` stores up to
  512 readings; `set_high_impedance()` sets DC volts' input resistance to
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
  opening with an answer left waiting included; the module's docstring
  says what was and what was not (among it an error that is not a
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
  `reading()`, a 14-byte output message read by count.  A reading that
  does not come raises `NoReading`; one whose status is not measurement
  valid, or whose mode is not the one asked, raises `InvalidReading`
  (`reading()` for any message, `read_with_settling_dBm()` for the
  settled one); bytes that are not an output message raise `BadMessage`;
  `TimeoutError` is a zero or a reading that did not settle in the time
  given.  The
  resource's `::INSTR` is in capitals, as pyvisa takes it.  Used on a
  meter through python-vxi11; not tried through pyvisa
- **hp_5334** -- HP 5334A and 5334B universal counters, 100 MHz, by HP-IB
  program codes (`FN`, `AT`, `GA`, `XA`), from the operating and
  programming manual, 05334-90028.  Written from the manual; not tried on
  an instrument, and its docstring lists what to check on one and how the
  5334B differs.  It stands apart from `tic`, which is SCPI, and shares its
  `Slope`, `Coupling` and `Attenuation`.  `configure()` takes a `Setup` (a
  `Function`, and optionally `Inputs`, a `Gate` and `Arming`), checked
  against the model's limits and what the function disallows before
  anything is sent, the function first and a restart (`RE`) last, but in
  a totalize; no arming code goes to the voltmeter, trigger-levels and
  peaks functions, which disallow them all; a level off its 20 mV step or
  a gate time off 1 ms is refused; `set_inputs()`, `set_gate()` and
  `set_arming()` send one group.  A setter asks for the error (`TE`) and
  raises if there is one, after a device clear, which ends the error state;
  a measurement read in the error's place is dropped; nothing is read
  back, the counter having no query of a setting.
  `reading()` is the next measurement, with a bound, as a `Reading` (its
  kind and value; an overflow is a kind); `read_ti()` is seconds, or `None`
  for none in time; `levels()` and `peaks()` select the read-levels
  functions; `status()` is the status byte by a serial poll;
  `initialize()` is `IN`, `restart()` `RE`; `set_math()`, `set_hold()`
  (`WA`), `store()` and `recall()` (5334A).  Opening it asks for the
  error (`TE`, kept as `error_at_open`), then sends a device clear, which
  changes no setting but aborts the measurement in progress and zeroes a
  totalize count
- **hp_8753a** -- HP 8753A vector network analyzer, a `NetworkAnalyzer`
  by its HP-IB mnemonics (not SCPI).  Written from the manual; tried on
  an 8753A but for calibration: its docstring says what was and what is
  still to check.  Opening sends a device clear and reads nothing but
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
  `local()` (`usb488_link`) are not yet tried on the generator through
  the driver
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
  instrument), logged and not done where the resource cannot; the two
  over USB are not yet tried on an instrument; `set()`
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
  No command is tried on an adapter through it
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
  pyvisa-py's internals, as `vxi11_link` does.  The requests were sent
  by hand to an SMB100A; the module is not yet tried on an instrument
  **The abort is not tried on a gateway**; the module's docstring lists what to check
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

[bench/](bench/) has a script for most instruments that exercises it on
the bench (`uv run python bench/hp_436a.py [RESOURCE]`; none for
hp_53132a, keysight_53230a, e5810a, agilent_82357); the drivers' tests use
fakes.  Without a resource a script opens its driver module's
`DEFAULT_RESOURCE`, which every driver module has: the bench's
instrument, or the address the model ships at behind the bench's
gateway.  `bench/hp_8753a.py` presets nothing and changes no stimulus.

Manuals are in [third_party/](third_party/); see its
[NOTICE](third_party/NOTICE) for sources and licensing.

## Agilent E5810A LAN/GPIB Gateway

- **e5810a** -- the gateway itself, by its web pages (`urllib`; nothing
  goes over VXI-11).  `--host HOST`, default `e5810a`:
  - `status` prints the firmware revision, I/O timeout, LAN keepalive,
    GPIB address and the clients connected, from the status and
    configuration pages
  - `list` prints the instruments the gateway lists, each as its SICL
    address and its VISA resource name, by a plain GET of the instruments
    page.  Tried: it lists the bus as it is, without an instrument
    unplugged since, so the gateway looks at the bus for it
  - `find [--timeout S]` submits that page's Find, and prints the same;
    the answer is waited for the timeout at each of 31 addresses plus
    15 s, 180 s at least.  Tried with two instruments on the bus: the same
    answer as `list`, within 0.3 s; a scan addresses every address of the
    bus

  `status()`, `listed()` and `find()` are the same from Python.  Read from
  a gateway with firmware A.01.10, whose pages are in `tests/e5810a/`; the
  module's docstring says what to check.

## Agilent 82357 USB/GPIB Adapter

- **agilent_82357** -- an Agilent 82357A or 82357B from the command line.
  Tried on both models: `find`, `load-firmware` with both adapters at
  once and the package's own files, and `query --serial`:
  - `find` lists the adapters: for each that has firmware its board
    number as the pyvisa backend numbers them by default, then model,
    state, USB serial number (the firmware's placeholder and one not read
    are said to be so) and USB port; one without firmware has no board
    number yet, and nothing is uploaded
  - `load-firmware [FILE]` uploads the firmware to every adapter that has
    none (twice to an 82357B, which takes two uploads), waits for each to
    come back and prints it, with its serial number.  A file is one
    model's, and refused when adapters of both models have none; a
    directory holds both
  - `query ADDRESS COMMAND [--board N | --serial S] [--timeout S]` sends
    one command to one primary address and prints the answer; a command
    nobody takes, or no answer, is a line on stderr and exit status 1.  It
    goes through the pyvisa backend (`pyvisa_agilent82357`): `--board` is
    the backend's board number (default 0) and `--serial` the adapter's
    serial number instead, firmware is uploaded to every adapter without
    it, the bus is reset (IFC) and no device clear is sent
  - an adapter is named by its serial number or its board number;
    nothing selects by model or by USB port

The adapter has no firmware until it is uploaded, at every power-up.  The
files are package data of `pyvisa_agilent82357`, in
[src/pyvisa_agilent82357/firmware/](src/pyvisa_agilent82357/firmware/)
(its NOTICE has their source and checksums), from linux-gpib's
<https://github.com/fmhess/linux_gpib_firmware>, directory
`agilent_82357a/`: `82357a_fw.hex` for the 82357A,
`measat_releaseX1.8.hex` for the 82357B.  The file is the one given
(`load-firmware FILE`),
else what `AGILENT_82357_FIRMWARE` names, else the package's own, else
the one in `/usr/local/share/usb/agilent_82357a/` or
`/usr/share/usb/agilent_82357a/`; a directory stands for the file of that
name in it.

USB IDs, vendor `0957`: an 82357A is `0007` without firmware and `0107`
with; an 82357B is `0518` and `0718`.  On Linux a user other than root
needs a udev rule, in `/etc/udev/rules.d/99-agilent-82357.rules`:

```
SUBSYSTEM=="usb", ATTR{idVendor}=="0957", ATTR{idProduct}=="0007", MODE="0666"
SUBSYSTEM=="usb", ATTR{idVendor}=="0957", ATTR{idProduct}=="0107", MODE="0666"
SUBSYSTEM=="usb", ATTR{idVendor}=="0957", ATTR{idProduct}=="0518", MODE="0666"
SUBSYSTEM=="usb", ATTR{idVendor}=="0957", ATTR{idProduct}=="0718", MODE="0666"
```

```sh
sudo udevadm control --reload && sudo udevadm trigger
```

linux-gpib's own udev rules, if installed, upload the firmware with
`fxload`, and the kernel's `agilent_82357a` module then holds the adapter;
this module detaches it.

[docs/agilent_82357_protocol.md](docs/agilent_82357_protocol.md) is the
adapters' USB protocol and hardware model as read from the two firmware
images, with what to check on an adapter and what follows for the driver.

[tools/agilent_82357_listing.py](tools/agilent_82357_listing.py) prints an
annotated disassembly of either firmware image.  It runs `dis51` (Debian
package `dis51`) from the entry points in an annotation file and applies
the file's names and comments:

```sh
uv run python tools/agilent_82357_listing.py tools/agilent_82357a.toml
uv run python tools/agilent_82357_listing.py tools/agilent_82357b.toml
```

The listings are not in the repository; the annotation files
(`tools/agilent_82357a.toml`, `tools/agilent_82357b.toml`) are.

## Time-Interval Counter Tools

- **tic_setup** -- sets a 53230A or 53132A up for a 1 PPS time interval from
  channel 1 to channel 2, each level a fraction of the way up its edge as a
  Keysight InfiniiVision scope measures it on the channel showing that line
  (50% by default, ITU-T G.703 section 19), or at given levels, with each
  channel's input impedance (`--impedance Z1,Z2`, required: it depends on the
  cabling); reads each channel's settings back, prints them and takes a few
  readings.  A setting the counter refuses is an error; one it has otherwise
  than asked is a warning on stderr.  An error (a level from the scope
  beyond the counter's range, a refused setting, another model, no valid
  external reference, a timebase read back otherwise, no answer) is a line
  on stderr and exit status 1.  `--reference internal|external` also
  sets the timebase, checks an external reference and prints the timebase
  read back; without it the timebase is left as it is.  `--channel C` sets
  counter channel C alone, with no abort or reset, and prints it as read
  back.  The scope gives edge shapes only, not offsets between counters:
  `uv run tic_setup --scope RESOURCE --scope-channels 1,3 --counter RESOURCE
  --model 53132A --impedance 50,1e6 --reference external`
- **hp_5334** -- an HP 5334A or 5334B universal counter from the command
  line, by HP-IB (`--counter RESOURCE`, by default
  `TCPIP::e5810a::gpib0,3::INSTR`, 3 being the address one ships at;
  `--model 5334A|5334B`, by default the 5334A).  Not tried on an
  instrument.  Opening it sends a device clear, which keeps the front
  panel's setup, aborts the measurement in progress and zeroes a totalize
  count: a totalize started by one run cannot be read by the next:
  - `identify` (what `ID` answers), `status` (the status byte's bits, by a
    serial poll), `errors` (print the error the counter was in when
    opened, if any; opening's device clear clears errors 1.0 to 4.4),
    `initialize` (the power-on state, `IN`), `restart` (a new measurement,
    `RE`), `hold on|off` (wait for each reading to be read, `WA`)
  - `configure FUNCTION` selects a function (`frequency-a`, `frequency-b`,
    `frequency-c`, `period-a`, `time-interval`, `time-interval-delay`,
    `ratio`, `totalize-start`, `totalize-stop`, `pulse-width-a`,
    `rise-fall-time-a`, `voltage`, `trigger-levels`, `peaks-a`, `peaks-b`)
    and sets the inputs (`--auto-trigger`, or `--level-a V`, `--level-b V`,
    `--attenuation-a 1|10`, `--attenuation-b`; `--slope-a
    positive|negative`, `--coupling-a ac|dc`, `--impedance-a OHM` and the
    same for b; `--common`; `--filter`), the gate (`--gate-time S`,
    `--single-cycle`, `--average`) and the external arming (`--start-arm`,
    `--stop-arm positive|negative`); what the function disallows is
    refused before anything is sent, as is a level off its 20 mV step or
    a gate time off 1 ms; it ends with a restart (`RE`), but in a totalize
  - `read [--count N] [--timeout S]` prints readings, one a line (hertz,
    seconds, volts, a ratio or a count; `overflow` for one)
  - `levels` prints the trigger levels of A and B and `peaks peaks-a|peaks-b`
    an input's upper and lower peaks; each selects that function
  - `store N`, `recall N`: a setup register, 0 to 9 (5334A)

  1 PPS from input A to input B, 50 ohm, 1 V:
  `uv run hp_5334 configure time-interval --level-a 1 --level-b 1
  --impedance-a 50 --impedance-b 50`, then `uv run hp_5334 read --count 10
  --timeout 5`

## Keysight MSO Tools

- **canfd_eye_test** -- CAN FD eye-diagram mask test for any nominal/data bit
  rate (Keysight only ships 500k/4-10M masks); writes `.msk` files, or with
  `--scope` loads the mask and runs the eye test; refuses a trigger
  window, computed or given (`--window`), that can hold another recessive
  pulse
- **canfd_frame_gen** -- plays valid CAN FD frames (optionally with a fault,
  slow edges, or several senders) on the scope's built-in wavegen, for
  testing without a bus
- **canfd_trigger_check** -- measures the bus's BRS widths, suggests the eye
  test's trigger window, and checks that every trigger lands on a BRS bit
  (`segments`, `analyze`, `suggest`), at any rates with data at least
  twice nominal; `segments` does a Default Setup first unless given
  `--no-reset` (which the wavegen's frame needs: the setup turns the
  wavegen off); leaves segmented memory however the capture ends, unless
  a query went unanswered
- **canfd_monitor** -- counts CAN FD frames, error frames, spec errors and bus
  utilization with the scope's decoder, until Ctrl-C or for `--seconds`;
  saves the totals, then a screenshot, and the decoder's lister only if
  the fault triggered on came
- **keysight_mso** -- the scope from the command line, by SCPI
  (`--scope RESOURCE`, the bench's scope by default): `identify` prints its
  `*IDN?` answer; `errors` prints and empties the error queue; `grab [FILE]`
  writes a screenshot (PNG) to the file or stdout; `save FILE` writes every
  setting to a file and `restore FILE` loads it, turning the mask test off
  first and restoring whether the scope was running:
  `uv run keysight_mso save setup.bin`
- **keysight_mso_grab** -- writes a screenshot to stdout, fetched from the scope's
  web interface (network only; takes a hostname, not a VISA resource, and
  has no `--help`: any argument is the hostname):
  `uv run keysight_mso_grab [host] > screen.png`

These tools hold no SCPI of their own: each scope setting is a `KeysightMSO`
method, which raises if the scope queues an error; nothing is read back
but the input and probe ratio `prepare_channel()` sets.  Tried on the
scope over the LAN as they are now, on the wavegen's frame at 1M/2M:
`canfd_frame_gen`, `canfd_eye_test`, `canfd_monitor`, and
`canfd_trigger_check segments` with a capture that completes, one that
times out and one interrupted, each leaving the scope stopped in real-time
mode with no error; not over USB, and not at other rates.  The `.msk` text
`canfd_eye_test` writes is the scope's mask-file format, whose setup
section is SCPI the scope runs itself.

Pass the scope with `--scope RESOURCE`:

- network: `TCPIP::<host>::5025::SOCKET` (VXI-11 `::INSTR` is unreliable)
- USB: `USB0::0x0957::0x17B2::<serial>::0::INSTR`. On Linux this needs a udev
  rule; before a run, turn any running eye test off on the front panel.

```sh
echo 'SUBSYSTEM=="usb", ATTR{idVendor}=="0957", MODE="0666"' |
    sudo tee /etc/udev/rules.d/99-keysight.rules
sudo udevadm control --reload && sudo udevadm trigger
```

See [canfd_eye_testing.md](canfd_eye_testing.md) (eye masks: usage, how the
trigger window is derived, what was verified on the scope) and
[canfd_monitoring.md](canfd_monitoring.md) (traffic and error counting).

## Spectrum Analyzer Tools

- **hp_8560e** -- the HP 8560E from the command line, by HP-IB
  (`--analyzer RESOURCE`, by default the bench's, at address 11).  Opening
  it sends no device clear, so the front panel's setup stays; it asks
  `ID?` and reads any answers left unread from before:
  - `identify` (model and options, serial number, firmware), `errors` (print
    the error codes listed when opened and since; reading clears them),
    `drain` (print the answers left unread from before, which opening
    read), `preset`, `state` (the sweep read back)
  - `sweep --center HZ --span HZ` or `--start HZ --stop HZ`, with
    `--reference-level DBM`, `--detector` (`normal`, `positive-peak`,
    `negative-peak`, `sample`), `--attenuation DB`, `--rbw HZ`,
    `--vbw HZ`, `--sweep-time S` (each coupled when not given) and
    `--timeout S`: sets the sweep, takes it and prints its peak; `peak` prints
    the trace's highest point
  - `trace [FILE]` writes trace A as CSV, a frequency and an amplitude a
    line
  - `grab [FILE] [--hpgl FILE]` writes the screen as an SVG drawn from the
    HP-GL the analyzer plots (`PLOT`)
  - `restore-state FILE` prints, for each adjustable value a
    command sets (`RLCAL`, `SRCCRSTK`, `SRCFINTK`, `CNVLOSS`), what the
    analyzer has and what a `dump-state` file has, then sets them,
    refusing a file of another serial number; each value must be a number
    in its command's range and is written anew; `SRCCRSTK` and `SRCFINTK`
    are passed over on an analyzer without Option 002.  `RLCAL` is then
    stored only at the front panel (CAL, REF LVL ADJ, STORE REF LVL)
  - `dump-state [FILE]` writes, as JSON, the state, the frequency
    diagnostics and the values a query reads (`RLCAL`, the tracking
    generator's adjusts, the conversion loss, the elapsed time); it stops
    at a query not answered, after which the analyzer is preset
  - `dump-cal FILE` writes the configuration memory, 8 KiB, which holds the
    serial number, the model and options and the calibration constants
    (the frequency response correction); it is read a byte at a time with
    the undocumented `ZSETADDR` and `ZRDWR?`, and takes 80 s:
    `uv run hp_8560e dump-cal cal_backups/8560E_SN<serial>_<yyyymmdd>_eerom.bin`
  - `dump-rom FILE` writes the program ROM, the firmware, 1.5 MiB, read the
    same way; it takes hours (4 h 24 min on the 8560E tried), and a file already
    there is resumed

## Network Analyzer Tools

- **hp_8753a** -- the HP 8753A from the command line, by HP-IB
  (`--analyzer RESOURCE`, by default `TCPIP::e5810a::gpib0,16::INSTR`, 16
  being its factory address).  Tried on an 8753A but for `cal`, `cal-save`,
  `cal-restore` and a kit file.  Settings are
  of the active channel (`channel 1|2`):
  - `identify`, `errors` (print the errors queued when opened, which
    opening read, and since; reading empties the queue), `preset`,
    `state` (the settings read back)
  - `stimulus --start HZ --stop HZ` or `--center HZ --span HZ`, with
    `--points`, `--power DBM`, `--if-bandwidth HZ`, `--sweep-time S`
    (the fastest when not given) and `--log`; what is not given is the
    preset's (201 points, 0 dBm, 3000 Hz)
  - `measure WHAT [--format FORMAT]` (S11, S21, S12, S22, A/R, B/R, A/B,
    A, B, R; log-magnitude, phase, delay, smith, polar, linear-magnitude,
    real, swr), `autoscale`, `average FACTOR|off`, `correction on|off`
    (an existing calibration), `trigger continuous|hold`
  - `sweep [--count N] [--timeout S]` takes sweeps and waits for them, 60 s
    at most unless told
  - `marker [--marker N] [--at HZ] [--search max|min]` prints the active
    marker; `marker --off`
  - `grab [FILE] [--hpgl FILE] [--softkeys]` writes the display as an
    SVG picture, drawn from the HP-GL plot the analyzer sends, to the
    file or stdout; `--hpgl` keeps the plot as read; a plot that cannot
    be drawn is kept as read (the `--hpgl` file, else `FILE` with
    `.hpgl`, else `hp_8753a_plot.hpgl`) and the command exits saying
    where
  - `touchstone FILE [--ports 1|2] [--measurement WHAT] [--count N]
    [--timeout S] [--ascii] [--uncorrected]` sweeps and writes a Touchstone
    file: `.s2p`, the four S-parameters each from a sweep of its own (an
    85046A/B S-parameter test set is needed), or `.s1p`, one measurement
    (S11 unless told).  It refuses a measurement no calibration corrects,
    and a `.s2p` without a two-port calibration (full or one-path),
    unless given `--uncorrected`; it refuses before opening a suffix that
    is neither (unless `--ports` says), and before sweeping a sweep with
    a frequency twice.  The data are read in binary unless `--ascii`.
    Its comments give the instrument, the date and the settings, with
    whether correction was on for each column and how many sweeps an
    average is of; the analyzer is left sweeping or holding as found, on
    the measurement and display format it was found on, whether or not
    the sweeps succeed (`measure_columns()`, the library's, leaves the
    last measurement selected)
  - `list-sweep SEGMENT...` replaces the frequency list and selects the
    list sweep; a segment is `HZ` or `START:STOP:POINTS`; the segments
    the list has are counted and deleted first; it raises if the sweep's
    points are not then the segments' total
  - `power-sweep --cw HZ --start DBM --stop DBM` and `cw-time --cw HZ
    [--power DBM]`, each with `--points`, `--if-bandwidth HZ` and
    `--sweep-time S` as `stimulus` has them; `touchstone` refuses both
    sweeps
  - `trace` prints the trace last swept, a point a line: its stimulus
    value (Hz; dBm in a power sweep; seconds in a CW time sweep), real
    and imaginary parts
  - `save-register N` and `recall-register N`, the internal registers 1
    to 5
  - `dump-state FILE` writes the instrument state, the learn string as
    read: the settings, the frequency list and the limit tables, and no
    calibration, calibration kit or trace.  `restore-state FILE [--timeout
    S]` sends it back, refusing before sending a file that is not a
    learn string, and prints what it did
  - `limit-table [SEGMENT...]` replaces the active channel's limit
    table; a segment is `STIMULUS:UPPER:LOWER[:TYPE]` (sloping, flat or
    point; sloping unless told), and none empties the table; the
    segments the table has are counted and deleted first; `limit-lines
    on|off`
    and `limit-test on|off`; `limit-results [--failures]` prints the
    verdict (pass, fail or untested), then each point's stimulus value,
    result and limits
  - `cal-kit FILE` defines the analyzer's user calibration kit from a
    kit file ([cal_kits/example.toml](cal_kits/example.toml), all
    placeholders) and selects it; `cal-kit --select 7mm|3.5mm|n50|n75|user`
    selects a kit.  Every standard is sent as coaxial and a load as fixed
    (`COAX`, `FIXE`, as the manual's example).  A preset selects the 7 mm
    kit, so select the kit again after one
  - `cal TYPE [--sex male|female] [--port2-sex male|female] [--standard
    short|open|thru] [--isolation] [--timeout S]` prints the stimulus and the
    kit the calibration is made with, then makes it
    (`response`, `s11-1-port`, `s22-1-port`, `full-2-port`,
    `one-path-2-port`), asking on stderr for each standard to be connected
    and Enter pressed, and ends with correction on.  Set the stimulus and
    select the kit first: a calibration holds only at the stimulus it was
    made at.  `--sex` is the test port's and is needed with a type N kit;
    `--standard` is what a response calibration measures; `--isolation`
    measures a two-port calibration's isolation with loads, otherwise
    omitted.  If it stops part way (interrupt, end of input, timeout,
    error) it exits saying what stopped it, that no calibration was
    saved, and how to go on (RESUME CAL SEQUENCE, p. 5-11, or `cal`
    again)
  - `cal-save FILE [--standard short|open|thru]` writes the calibration
    in use (correction must be on) as JSON: the analyzer's identity, the
    date, the calibration's type, the measurement selected, what a
    response calibration measured (`--standard`: no query reads it), the
    kit selected, the stimulus and each error coefficient array as
    `[real, imaginary]` pairs.  It refuses, writing nothing, a
    calibration made in a list, power or CW-time sweep.  `cal-restore
    FILE [--timeout S] [--measurement WHAT]` sets the file's stimulus,
    selects its measurement, sends its calibration and turns correction
    on, leaving the analyzer holding; it refuses, before sending, a type
    or a number of points the analyzer does not take.  A file without a
    measurement (version 1) is read; its response calibration needs
    `--measurement`.  A kit's label cannot be
    read from an 8753A, so the file names the kit selected, not its label

## RF Sensor Calibration

- **cal_rf_sensor** -- calibrates a sensor on the 436A against a generator:
  `uv run cal_rf_sensor --sensor rf_sensors/sensors/<file>.toml [--siggen rssmb100a]
  [--notes "sensor directly on the generator"]`.  Set CAL ADJ first, as the
  sensor's label says; a run starts by reading the 436A's POWER REF and warns
  if it is more than 0.05 dB from the expected value (0.1 dB through a pad: an
  11708A is 30 +/- 0.05 dB).  It writes the readings to
  `rf_sensors/runs/sensor_<model>_SN<serial>_<siggen>_<yyyymmdd>.csv` (or
  `--out-dir`) and the run's settings (date, sensor, generator, meter,
  levels, POWER REF reading, notes) to a `.toml` of the same name: the
  settings once POWER REF is read and each reading as it is taken, so a
  failed run keeps them.  A level outside the sensor's range is an error
  before any instrument is opened; levels and frequencies the generator
  cannot make are listed and left out.  Not run since the 436A and 8662A
  drivers moved to pyvisa.
- **measure_power** -- measures a signal with the 436A and a sensor, corrected
  by the sensor's cal factor at the signal's frequency (linear between the
  label's points): `uv run measure_power --sensor rf_sensors/sensors/<file>.toml --mhz F
  [--readings N] [--zero]`.  Set CAL ADJ first, as the label says.  Warns when
  the cal factor comes from a CF% not fully legible or found suspect (refuses
  it with `--strict`), or a reading is outside the sensor's range.  A
  reading the meter marks not valid is reported on stderr and the exit
  status is 1.  Not run since the 436A driver moved to pyvisa.
- **rf_sensor** -- loads a sensor file and corrects a 436A reading by its cal
  factor
- **rf_sensors/sensors/** -- one TOML file per sensor (`<model>_SN<serial>.toml`): range,
  the levels a run measures at, and the label's data (REF CF, pad, and each
  point's MHz, CF% and Rho, with how legible the CF% was), and a photo of the
  label in `labels/` (EXIF stripped).
- **check_sensors** -- checks each sensor's factory cal factors against the
  calibration runs (`uv run check_sensors`), each run's raw readings corrected
  by the sensor file's cal factors as they are now: a point is suspect if a
  run's residual exceeds the generator's level error plus mismatch (its
  larger side, `-20 log(1 - rho_generator * rho_sensor)`), or the sensor sits apart from the
  other sensors on the same generator and frequency, each sensor counting
  once, by the mean of its runs;
  trusted if every run of it is within both (consistent, if its CF% was not
  fully legible: the runs agree but cannot prove it); unchecked if none
  measured it.  A sensor file's `suspect_above_mhz` (with `suspect_why`)
  marks every point above it suspect.
  Writes `rf_sensors/sensors/checks/<sensor>.toml` (generated; do not edit) and prints
  the suspect points.
- **rf_sensors/generators/** -- each generator's level error by frequency and output
  VSWR, from its data sheet in `third_party/`.
- **rf_sensors/runs/** -- calibration runs (CSV and settings), their plots and
  the plotting scripts; [sensors_20250513.md](rf_sensors/runs/sensors_20250513.md)
  shows the 2025-05-13 runs' plots

## License

MIT
