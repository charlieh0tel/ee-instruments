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

The package's documentation is its docstrings, which CI builds with
[pdoc](https://pdoc.dev) and publishes from main to
<https://charlieh0tel.github.io/ee-instruments/>.  To build it here:

```sh
uv run pdoc ee_instruments --output-directory site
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

Each module, in a line; its docstring, in the
[documentation](https://charlieh0tel.github.io/ee-instruments/), says what
it does.  What each driver was tried on, what was seen and what is still
to check is in `docs/testing/<module>.md`.

- **agilent-82357** -- the Agilent 82357A/82357B USB/GPIB adapters' pyvisa
  backend and `agilent_82357` command; a dependency, [its own
  repository](https://github.com/charlieh0tel/agilent-82357)
  ([below](#agilent-82357-usbgpib-adapter))
- **calibration_file** -- a network analyzer's saved calibration, as a JSON
  file
- **calibration_kit** -- a calibration kit definition, read from a TOML file
- **dmm** -- `Dmm`, the base of the SCPI multimeters
- **function_generator** -- `FunctionGenerator`, the interface of the function
  generators
- **hpgl** -- draws an instrument's HP-GL plot as SVG
- **hp_33120a** -- HP 33120A function / arbitrary waveform generator, by SCPI
- **hp_34401a** -- HP 34401A and Keysight 34461A multimeters, by SCPI
- **hp_8560e** -- HP 8560E spectrum analyzer, by its own commands; command
  `hp_8560e`
- **hp_8662a** -- HP 8662A and 8663A signal generators, by HP-IB program codes
- **hp_53132a** -- HP 53132A counter as a time-interval counter, by SCPI
- **hp_436a** -- HP 436A power meter, by HP-IB program codes
- **hp_5334** -- HP 5334A and 5334B counters, by HP-IB program codes; command
  `hp_5334`
- **hp_8753a** -- HP 8753A vector network analyzer, by its HP-IB mnemonics;
  command `hp_8753a`
- **hp_e3631a** -- HP E3631A triple output power supply, by SCPI; command
  `hp_e3631a`
- **keithley_2015** -- Keithley 2015 THD multimeter, by SCPI
- **keysight_53230a** -- Keysight 53230A counter as a time-interval counter,
  by SCPI
- **keysight_mso** -- Keysight InfiniiVision 4000 X-Series oscilloscope, by
  SCPI; command `keysight_mso`
- **network_analyzer** -- `NetworkAnalyzer`, the interface of the vector
  network analyzers
- **rs_smb100a** -- Rohde & Schwarz SMB100A signal generator, by SCPI
- **signal_generator** -- `SignalGenerator`, the interface of the signal
  generators
- **scpi** -- `Connection`, `MessageInstrument` and `ScpiInstrument`, the
  bases of every driver; `resource_manager()`
- **vxi11_link** -- what pyvisa-py's VXI-11 session leaves out: go to local
  and the abort channel
- **usb488_link** -- what pyvisa-py's USB instrument leaves out: go to local
  and the status byte
- **spectrum_analyzer** -- `SpectrumAnalyzer`, the interface of the swept
  analyzers
- **tic** -- `TimeIntervalCounter`, the base of the time-interval counters
- **touchstone** -- writes Touchstone `.s1p` and `.s2p` files

[bench/](bench/) has a script for most instruments that exercises it on
the bench (`uv run python bench/hp_436a.py [RESOURCE]`; none for
hp_53132a, keysight_53230a, e5810a); the drivers' tests use fakes.  Without a resource a script opens its driver module's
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
  a gateway with firmware A.01.10, whose pages are in `tests/e5810a/`;
  `docs/testing/e5810a.md` says what to check.

## Agilent 82357 USB/GPIB Adapter

The Agilent 82357A and 82357B are driven by the package
[agilent-82357](https://github.com/charlieh0tel/agilent-82357)
(`agilent-82357>=0.9,<0.10` in `pyproject.toml`): a pyvisa backend in user
space, `pyvisa.ResourceManager("@agilent82357")`, and the `agilent_82357`
command (`find`, `load-firmware`, `query`).  Its README has the udev
rule a user other than root needs, the firmware, the board numbering,
the timeouts and what was tried on the adapters.

- A resource name starting `GPIB<n>::`, as `GPIB0::22::INSTR`, is
  address 22 on board `n` of that backend to every command and bench
  script here (`scpi.resource_manager()`):
  `uv run python bench/rs_smb100a.py GPIB0::28::INSTR`
- `AGILENT_82357_BOARDS` assigns the boards by serial number
  (`GPIB0=MY64433027,GPIB1=MY51234567`); without it they are numbered in
  the order of their serial numbers, as `uv run agilent_82357 find`
  prints them
- `tests/test_drivers_on_agilent82357.py` runs the drivers through the
  backend on the fake adapter the package ships
  (`pyvisa_agilent82357.testing`)
- Tried on an adapter with this repository's drivers, each on both
  models and with the package at 0.8.0: `rs_smb100a` on an SMB100A at
  address 28 and `keithley_2015` on a 2015 at address 22.  A read of 1024
  readings (about 17 kB) took 14.6 s, so it needs `timeout_s` above the
  10 s default: a timeout bounds the whole read.  Not tried: any other
  driver, any command or bench script through `resource_manager()`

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
  `--model 5334A|5334B`, by default the 5334A).  Tried on a 5334B
  through an 82357A (`--counter GPIB0::10::INSTR --model 5334B`) and,
  from Python, through an E5810A gateway.
  `identify` restarts the measurement, which zeroes a totalize count.
  Opening it sends a device clear, which keeps the front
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

- **hp_e3631a** -- an HP E3631A power supply from the command line, by
  SCPI (`--supply RESOURCE`, by default `TCPIP::e5810a::gpib0,5::INSTR`,
  5 being the address one ships at).  Opening it changes no output and no
  limit.  `status`, `measure` and `set p6v` are tried
  (`--supply GPIB1::5::INSTR`), `outputs` and `track` are not:
  - `status` prints whether the outputs are on, whether tracking is, and
    each output's limits and measured voltage and current
  - `set p6v|p25v|n25v --voltage V --current A` programs an output's
    voltage (negative for `n25v`) and current limit, and selects it; a
    value outside the output's range is refused before anything is sent
  - `measure p6v|p25v|n25v` prints the measured voltage, V, and current, A
  - `outputs on|off` switches all three outputs
  - `track on|off` has the -25 V output follow the +25 V output, or not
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
  status is 1.  Run on a 436A through an 82357A (`--meter
  GPIB0::13::INSTR`), an 8482A on the meter's reference: five readings
  at 50 MHz, each corrected by the cal factor; and with `--zero` and no
  signal, where it zeroed, reported the reading not valid and exited 1.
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
