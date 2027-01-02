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

CI's `commit-msg` job runs shellcheck on `.githooks/commit-msg`, and the
hook on the message, author and committer of every commit of the history.

The package's documentation is its docstrings, which CI builds with
[pdoc](https://pdoc.dev) and publishes from main to
<https://charlieh0tel.github.io/ee-instruments/>.  To build it here:

```sh
uv run pdoc ee_instruments --output-directory site
```

The modules are the `ee_instruments` package (`src/ee_instruments/`); each
module with a `main` is also a command of the same name, but for
`scpi_command`, whose command is `scpi`. Run commands through uv, which
creates/updates `.venv` as needed:

```sh
uv run cal_rf_sensor --sensor rf_sensors/sensors/8482A_SN2652A12432.toml --siggen hp8663a
```

As a library: `from ee_instruments.keysight_mso import KeysightMSO`.  The
package is typed (`py.typed`) and checked with `mypy --strict`.  Extras
beyond the core drivers: `plot` (the plots and the PDF reports),
`adev` (`tiny_pfa analyze`).  `analog_discovery_3`
needs Digilent WaveForms installed, whose library it calls.

## Instruments

Each module, in a line; its docstring, in the
[documentation](https://charlieh0tel.github.io/ee-instruments/), says what
it does.  What each driver was tried on, what was seen and what is still
to check is in `docs/testing/<module>.md`.

- **agilent-82357** -- the Agilent 82357A/82357B USB/GPIB adapters' pyvisa
  backend and `agilent_82357` command; a dependency, [its own
  repository](https://github.com/charlieh0tel/agilent-82357)
  ([below](#agilent-82357-usbgpib-adapter))
- **analog_discovery_3** -- Digilent Analog Discovery 3, by the WaveForms
  library (`dwf`): the scope, one record at a time; the wavegen, W1 and
  W2, each a `FunctionGenerator`; the supplies, V+ and V-; the
  digital I/O lines, static; and a scan drive, a sine on W1 (and,
  inverted, W2) and a scan clock on a DIO line, a whole number of clock
  periods a sine period, started together by the PC trigger, the rates
  made reported; command `analog_discovery_3`
- **bitmap** -- a Windows bitmap, as an instrument sends its screen, written
  as a PNG
- **cal_backups** -- the path of cal_backups/, where calibration backups
  go unless told
- **calibration** -- `CalibrationMismatch`, the refusal of a calibration
  file not of the fixture or the instrument, and the fixture's check
- **calibration_file** -- a network analyzer's saved calibration, as a JSON
  file
- **calibration_kit** -- a calibration kit definition, read from a TOML file
- **check_instruments** -- each instrument of the settings connected to by
  its driver and asked for its identity; command `check_instruments`
- **cli** -- what the command lines share: the `--RESOURCE`, `--host`,
  `--config`, `--calibration`, `--no-calibration` and `--fixture` options,
  `setting()`, the `identify` verb, and the `errors` verb, which prints the
  errors opening cleared, then those since
- **common_cli** -- the verbs the instruments' commands share, `identify`,
  `errors`, `query` and `send`, and `clear`, `reset` and `preset` where the
  instrument has them,
  which each one adds by `add_verbs()`; and `grab`, a PNG, by `add_grab()`
- **config** -- the site's settings file, below: each instrument's address,
  default calibration file and fixture
- **counter_cli** -- the counters' core verb, `read`, which each one's
  command adds by `add_read()`, and a reading printed
- **correction_table** -- a power sensor's cal factors, or offsets by
  frequency, as a power meter's memory holds them: from a sensor file or
  a CSV file, and as a JSON file
- **danl** -- a `SpectrumAnalyzer`'s displayed average noise level, its
  input terminated, by its noise marker on a grid of frequencies
- **danl_file** -- a displayed average noise level measurement as a JSON
  file
- **dmm** -- `Dmm`, the base of the SCPI multimeters
- **dwf** -- Digilent's WaveForms library (libdwf) by ctypes, the functions
  used, each raising `DwfError` when it fails
- **firmware_update** -- a Keysight instrument's firmware updated from its
  `.upd` file over SCPI, or a USB drive prepared for its front-panel
  update, as Keysight's utility does; command
  `firmware_update`
- **function_generator** -- `FunctionGenerator`, the interface of the function
  generators
- **function_generator_cli** -- the function generators' core verbs, which
  each one's command adds by `add_verbs()`
- **function_generator_source** -- the 33120A and the 33500B as a
  `CwSource`: a sine at a level in dBm into 50 ohm
- **generators** -- the bench's generators by name, as `--siggen` takes
  them: the signal generators (`hp8663a`, `rssmb100a`) and, for
  cal_rf_sensor, the function generators (`hp33120a`, `keysight33500b`)
- **hpgl** -- draws an instrument's HP-GL plot as SVG
- **hp_33120a** -- HP 33120A function / arbitrary waveform generator, by SCPI;
  command `hp_33120a`
- **hp_34401a** -- HP 34401A and Keysight 34461A multimeters, by SCPI;
  command `hp_34401a`
- **hp_34970a** -- HP 34970A data acquisition / switch unit, by SCPI: its
  modules, scan state and relay cycle counts; command `hp_34970a`
- **hp_8560e** -- HP 8560E spectrum analyzer, by its own commands; command
  `hp_8560e`
- **hp_8560e_flatness** -- the 8560E's flatness table in its configuration
  memory: measured, and a corrected image computed
- **hp_8662a** -- HP 8662A and 8663A signal generators, by HP-IB program
  codes; command `hp_8662a`
- **hp_53132a** -- HP 53132A counter, by SCPI;
  command `hp_53132a`
- **hp_436a** -- HP 436A power meter, by HP-IB program codes
- **hp_4263b** -- HP/Agilent 4263B LCR meter, by SCPI: measurement
  parameter pair, test frequency and level, range, measurement time and
  cable length, a triggered reading of both parameters and its status,
  the trigger source left internal, and open/short/load correction,
  taken with prompts and written to a file
  naming the fixture and its cable length, and checked against the meter
  and turned on from one at that cable length, which it sets, by default
  the settings' before measuring or turning correction on, another cable
  length, or a frequency the file's cable length lacks, refused while one
  is named, a dump of the calibration EEPROM, and Options 001 and 002
  enabled or disabled in it; command `hp_4263b`
- **bjt_bench** -- pulsed tests of a bipolar transistor: a B2901A at the
  collector, a supply and a resistor at the base, and optionally a multimeter;
  command `bjt`
- **bjt_storage** -- the storage time of an NPN transistor: a supply at the
  collector, a 33500B at the base and a Keysight scope; command `bjt`
- **bjt_data**, **bjt_plots**, **bjt_profile** -- its results and which pairs
  match, its plots, and its devices, profiles and limits
- **hp_5334** -- HP 5334A and 5334B counters, by HP-IB program codes; command
  `hp_5334`
- **hp_8753** -- what the HP 8753 vector network analyzers share: their HP-IB
  mnemonics, the class and the command's verbs
- **hp_8753a** -- HP 8753A vector network analyzer, on `hp_8753`; command
  `hp_8753a`
- **hp_8753_state** -- an HP 8753D's state as a file: its learn string and what
  it is of
- **hp_8753d** -- HP 8753D vector network analyzer, on `hp_8753`; command
  `hp_8753d`
- **hp_e3631a** -- HP E3631A triple output power supply, by SCPI; command
  `hp_e3631a`
- **hp_e4418b** -- HP E4418B single-channel power meter, by SCPI; command
  `hp_e4418b`
- **hp_e4418b_flash** -- an HP E4418B's firmware written from Keysight's
  `.dload` file; command `hp_e4418b_flash`
- **idn** -- the fields of an identity answer (`*IDN?`): manufacturer,
  model, serial number and firmware revision
- **json_fields** -- checks of the values read from a JSON or TOML file,
  and a JSON file's format and version
- **keithley_2015** -- Keithley 2015 THD multimeter, by SCPI; command
  `keithley_2015`
- **keysight_33500b** -- Keysight 33500B Series 20 MHz waveform generators,
  by SCPI, each output a `FunctionGenerator`; command `keysight_33500b`
- **keysight_53230a** -- Keysight 53230A counter, by SCPI; command `keysight_53230a`
- **keysight_b2901a** -- Keysight B2901A source/measure unit, by SCPI: a
  voltage or current source with its limit and whether it is at that
  limit, the output, remote sense, the
  low terminal and the output's automatic on and off, source and
  measurement ranges and auto range, the integration time, the
  resistance's manual or automatic mode, offset compensation and range, a
  spot measurement of voltage, current and resistance, the arm and
  trigger layers and an acquisition of a count of measurements, a
  linear or logarithmic, single or double staircase sweep, a list
  sweep, and the pulsed source; command `keysight_b2901a`
- **keysight_mso** -- Keysight InfiniiVision 4000 X-Series oscilloscope, by
  SCPI; command `keysight_mso`
- **labjack_t7** -- LabJack T7 and T7-Pro data acquisition device, by its
  registers through a `Backend`, and its stream on the internal clock or
  an external clock on CIO3 (gated: every device's stream started before
  the clock), in numbered scans of volts; `aligned()` joins several
  devices' streams by scan number; command `labjack_t7`
- **labjack_t7_modbus** -- the T7 by Modbus TCP (`ModbusBackend`), and
  discovery by serial number with a UDP broadcast; the stream's packets
  from TCP port 702
- **labjack_t7_stream** -- the T7's stream packets, and the scans in them
  numbered, with skipped scans, overlaps, overflows and lost packets
  raised
- **labjack_t7_registers** -- the LabJack T7's Modbus registers the driver
  uses, by name (families such as `AIN#_RANGE` included), their codec and
  the device's error codes
- **lanes** -- calls made in parallel lanes, one at a time in each, which
  Ctrl-C unwinds
- **memory_dump** -- an instrument's memory dumped to a file a chunk at a
  time, for the dump verbs
- **meter_correction** -- a power meter's readings uncorrected for a while,
  its cal factor at 100% and then put back
- **modbus_tcp** -- a synchronous Modbus TCP client: functions 3 (read
  holding registers, split over requests) and 16 (write multiple
  registers)
- **multimeter_cli** -- the multimeters' core verbs, `configure`, `read`
  and `status`, which each one's command adds by `add_verbs()`
- **network_analyzer** -- `NetworkAnalyzer`, the interface of the vector
  network analyzers
- **noise_cli** -- the spectrum analyzers' noise verbs
  (`measure-phase-noise`, `measure-danl`, `measure-floor` and the plots),
  which the command of an analyzer whose noise is known adds by
  `add_verbs()`
- **noise_floor** -- a `SpectrumAnalyzer`'s own noise floor under a phase
  noise run: its sweeps taken again, the input terminated
- **noise_floor_file** -- a noise floor measurement as a JSON file
- **noise_marker** -- a `SpectrumAnalyzer`'s noise marker averaged: the mean in
  dB of several readings, each of a fresh sweep, and their standard
  deviation
- **oscilloscope_cli** -- the oscilloscopes' core verb, `acquire`, which
  each one's command adds by `add_acquire()`, and its CSV
- **output_files** -- a command's files written, none over another or over
  what it read
- **pdf_report** -- the pages of a report as a PDF: titles, charts and tables
- **peak_dca75** -- Peak Atlas DCA Pro (DCA75) semiconductor analyzer, by
  USB: its test, its calibration constants, and its supply, DACs, gate
  drive and ADCs; command `peak_dca75`
- **peak_dca75_curves** -- a part's curves on a DCA75, as CSV and a plot;
  command `peak_dca75_curves`
- **peak_dca75_flash** -- a DCA75's firmware written from Peak's file, by its
  bootloader; command `peak_dca75_flash`
- **peak_dca75_results** -- a DCA75's test result decoded: each class of
  part, its leads and what was measured
- **phase_noise** -- a carrier's single-sideband noise against offset, by a
  `SpectrumAnalyzer`: HP's direct spectrum method
- **phase_noise_file** -- a phase noise measurement as a JSON file
- **power_supply** -- `PowerSupply`, the interface of the power supplies, of
  one channel or several: the voltage and current limit, the measured
  voltage and current, and the output on or off
- **power_supply_cli** -- the power supplies' core verbs, which each one's
  command adds by `add_verbs()`
- **power_meter** -- `PowerMeter`, what the sensor calibration,
  measure_power and hp_8560e_flatness use of a power meter
- **power_meters** -- the bench's power meters by name (`hp436a`,
  `hpe4418b`), as `--meter-model` takes them
- **rs_smb100a** -- Rohde & Schwarz SMB100A signal generator, by SCPI;
  command `rs_smb100a`
- **sampled** -- what the sampling instruments share: an array of
  samples, and a channel's record of them (`Waveform`)
- **sensor_runs** -- the power sensors' calibration runs and the generator
  files, read for check_sensors and report_sensors
- **siglent_spd1000x** -- Siglent SPD1000X linear DC power supplies
  (SPD1168X, SPD1305X), by SCPI; command `siglent_spd1000x`
- **siglent_ssa3000x** -- Siglent SSA3000X Plus spectrum analyzers
  (SSA3015X Plus, 3021X Plus, 3032X Plus, 3075X Plus), by SCPI; command
  `siglent_ssa3000x`
- **siglent_ssa3000x_base** -- what the modes of an SSA3000X Plus share: the
  models' limits, the errors, the wait and the choice of mode
- **siglent_ssa3000x_emi** -- an SSA3000X Plus's EMI measurement mode, an
  option: CISPR scans, limits and meters; the `emi-` verbs of
  `siglent_ssa3000x`
- **siglent_ssa3000x_modulation** -- an SSA3000X Plus's analog modulation
  analysis, an option: AM and FM, the filters, the results and the demodulated
  waveform; the `modulation-` verbs of `siglent_ssa3000x`; [transmitter
  tests](docs/siglent_ssa3000x_modulation.md)
- **siglent_ssa3000x_sinad** -- the SINAD of an AM or FM carrier, from an
  SSA3000X Plus's demodulated waveform; its verb `modulation-sinad`
- **signal_generator** -- `SignalGenerator`, the interface of the signal
  generators, and `CwSource`, its frequency, level and output alone
- **signal_generator_cli** -- the signal generators' core verbs, `set`,
  `output`, `fm` and `preset`, which each one's command adds by
  `add_verbs()`
- **scpi_function_generator** -- what the SCPI function generators share:
  the function, load and unit codecs, and the order a low and a high
  level are sent in
- **scpi_command** -- any SCPI instrument, by `*IDN?` and its error queue;
  command `scpi`
- **scpi** -- `Connection`, `MessageInstrument` and `ScpiInstrument`, the
  bases of every driver; `Connection.at(RESOURCE)`, a driver at a resource
  name, with the manager `resource_manager()` gives
- **vxi11_link** -- what pyvisa-py's VXI-11 session leaves out: go to local,
  and `has_listener()`, whether anything listens at a gateway's GPIB
  address
- **usb488_link** -- what pyvisa-py's USB instrument leaves out: go to local
  and the status byte
- **spectrum_analyzer** -- `SpectrumAnalyzer`, the interface of the swept
  analyzers, of the tracking generator one may have and of normalization
- **spectrum_analyzer_cli** -- the spectrum analyzers' core verbs, `sweep`,
  `peak`, `marker` and `trace`, which each one's command adds by
  `add_verbs()`, and those of a tracking generator and of normalization
  (`add_tracking_generator()`, `add_power_offset()`,
  `add_normalization()`), with their state printed for `status`
- **tic** -- `TimeIntervalCounter`, the base of the time-interval counters,
  and their commands' verbs (`command()`)
- **tiny_gtc** -- tinyGTC counter, by SCPI on its command port; command
  `tiny_gtc`
- **tiny_pfa** -- tinyPFA phase/frequency analyzer, by its USB serial
  console; command `tiny_pfa`
- **serial_port** -- a serial port taken by one program at a time: one
  another program has open is refused (`PortInUse`), by Linux's `/proc` and
  a lock
- **tiny_pfa_analysis** -- a tinyPFA log's phase, frequency, ADEV, MDEV,
  TDEV and steps
- **touchstone** -- writes Touchstone `.s1p` and `.s2p` files
- **units** -- scale factors between units (`MS_PER_S`, `HZ_PER_MHZ`,
  ...), the only home of each; `check_range`, which refuses a value outside
  its limits; `si_number`, the argparse type of a number with an SI
  prefix; `arguments`, the command line with a negative number joined to
  its option

[bench/](bench/) has a script for most instruments that exercises it on
the bench (`uv run python bench/hp_436a.py [RESOURCE]`); the drivers' tests
use fakes.  Without a resource a script opens the `resource` of its driver
module's table in the settings ([below](#settings)).

Manuals are in [third_party/](third_party/); see its
[NOTICE](third_party/NOTICE) for sources and licensing.

Instruments' calibration backups are in [cal_backups/](cal_backups/).
Commands default to files there, in rf_sensors/ and in bjt/; installed from
a wheel, which has none of the three, they need the option that names
another.
Analyzers' noise surveys, `measure-danl` files, are in
[noise_floors/](noise_floors/), named
`<model>_SN<serial>_<yyyymmdd>_danl.json`, as
`8560E_SN3517A01898_20261214_danl.json`.

## Settings

Each instrument's address is the site's, so none is in the code: it is in
a TOML file outside the repository,
`$XDG_CONFIG_HOME/ee-instruments/instruments.toml`, by default
`~/.config/ee-instruments/instruments.toml`.  A command's `--config FILE`
reads another, refused if it is not there, and an option naming the instrument (`--resource`,
`--host`, ...) is used in place of the file's setting.  A setting a
command needs that is neither given nor in the file is refused, naming the
key and the file: `hp_8560e: no [hp_8560e] resource in
/home/USER/.config/ee-instruments/instruments.toml`.

An option that takes a VISA resource also takes the name of an instrument in
the file: its table's name, or one of its `nicknames`.  What has `::` is a
resource, anything else a name; a name not there, or of two instruments, is
refused.

The file has a table for each driver module, by the module's name, with:

- `resource` -- the VISA resource name of the module's instrument, as its
  command's `--resource` takes it
- `nicknames` -- a list of short names for that instrument, as `["53230a"]`:
  `uv run tic_setup --counter 53230a --scope mso --impedance 1M,1M`
- `host` -- a host name or address, where the command takes `--host`
- `port` -- a serial port, where the command takes `--port`
- `serial` -- a serial number, where the command takes `--serial`: an
  integer where `--serial` takes one
- `calibration` -- the instrument's default calibration or correction
  file, where the command takes `--calibration`: a path relative to the
  settings file's directory (`~` expanded), or absolute.  The command's
  docstring says which verbs load it.  `--calibration FILE` names another,
  `--no-calibration` none.  A file named that does not exist, or is not
  for the instrument or the fixture, is an error.
- `fixture` -- the ID of the instrument's fixture, as `"0001"`, where the
  command takes `--fixture`: a calibration taken names it, and one loaded
  must

[instruments.example.toml](instruments.example.toml) has every key, with
placeholder values:

```toml
[hp_8560e]
resource = "TCPIP::gateway.example::gpib0,18::INSTR"
```

## Revision

Each plot a command draws says, at its top right, the revision of
ee-instruments that drew it, and each JSON file of a format (a phase noise
run, a noise floor, a DANL survey, a network analyzer calibration) has it
as its `revision` (`provenance.revision()`); a file without one is read.
Each CSV file a command makes (not the scope's lister, saved as sent, nor
`labjack_t7 stream` on stdout) begins with a comment line,
`# revision: REV`, which this package's readers skip; a file appended to
says the revision that began it.  A Touchstone file's first comment is
`! revision: REV`; a `cal_rf_sensor` run's settings (TOML) and an
`hp_8560e dump-state` file have it as their `revision`.  The revision is the git commit, abbreviated to 7
digits, with `+dirty` when a tracked file differs from it (untracked files
do not count).  Outside a git checkout it is the installed package's
version, and stderr says so.

## Commands

Each command is a module with a `main`, of the command's name (`scpi` is
`scpi_command`).  `uv run COMMAND --help` lists its
verbs and options, and its docstring, in the
[documentation](https://charlieh0tel.github.io/ee-instruments/), says the
rest.  A command takes its instrument as a VISA resource,
`--resource RESOURCE`, by default the settings' ([above](#settings)),
except e5810a, which takes a host (by
default the settings'), labjack_t7, which takes a host, a serial number or
both (by default the settings'), tiny_pfa, which takes a serial
port (by default the settings'), analog_discovery_3 and the peak_dca75 commands, which
take a serial number (by default the settings', else the only one connected),
and scpi and firmware_update, which have no default.  canfd_eye_test and
canfd_frame_gen have no default either: left out, they do without the
scope.  tic_setup takes an option for each instrument's role
(`--scope`, `--counter`), as bjt does (`--smu`, `--meter`,
`--supply-resource`), the settings' by default; cal_rf_sensor takes its instruments from the settings, and check_instruments every instrument
there.

An instrument's command has the universal verbs: `identify`; `errors`,
where the instrument has an error queue; `status`, the settings read
back.  analog_discovery_3 has no `status` (the library reads back no
waveform a run before set) and e5810a no `identify` (its pages give no
model or serial number).  The commands of an instrument class have its
core verbs, each defined once, in the class's builder: the function
generators' are [below](#function-generators).  tests/test_cli_shape.py
checks each command's option and verbs against these rules, and that a
class's commands have exactly its core verbs, options, choices and
defaults.

A command that fails for its input, the instrument, the connection or a
file prints one line, `COMMAND: message`, and exits 1; Ctrl-C exits 130.
`EE_INSTRUMENTS_TRACEBACK=1` keeps the traceback.  Any other exception is
a bug, and prints its traceback.

A number of hertz, seconds, volts, amperes or ohms may end in an SI
prefix, one of `G M k m u n p`: `--center 300M`, `--impedance 50,1M`,
`--span 10n`.  Case matters (`1m` is 0.001) and no unit follows it.  A
negative number follows its option as any other does: `--start -10n`,
`--levels -1.5,1.5`; a negative positional goes after `--`.  dBm,
percentages, `--mhz`, widths in ns and bit rates are as each command's
help says.

### Agilent E5810A LAN/GPIB gateway

- **e5810a** -- the gateway by its web pages, not VXI-11 (`--host HOST`,
  by default the settings' `[e5810a] host`).  `status` prints its firmware, settings and the
  clients connected; `list` prints the instruments it lists, each with
  its VISA resource name; `find` submits the page's Find, which may scan
  the bus and so disturb whatever is using it:
  `uv run e5810a list`

### The settings' instruments

- **check_instruments** -- checks that the instruments of the settings
  are there (`--config FILE`, by default the settings; `TABLE ...`, the
  tables to check, by default every one).  Each is connected to by its
  driver at the table's address and asked for its identity, at the driver's
  own timeout, with no device clear and its error queue left as it is.  A line each: the
  table, the address, and the identity or `opened: no identity query`
  (hp_436a, hp_8662a, e5810a: the driver has none; `listening: no identity
  query` where a gateway says something listens there), `polled: ...`
  (hp_5334, a serial poll: `ID` would restart its measurement),
  `skipped: WHY`,
  `in use: ...` (a serial port another program has open, not contacted), or
  a failure, `timeout:`, `refused:`,
  `no such resource:` (a host name that does not resolve among them) or
  `failed:` with the error, one line of 120
  characters at most (`MAX_FAILURE_LENGTH`), or `nothing listens`: a
  gateway is asked first whether anything listens at a GPIB address, and
  one where nothing does is not opened.  A table no driver is named for,
  as a misspelled one, is `failed: no driver is named TABLE`.  It exits 1 if
  any failed.
  Tables that
  share an address are named in a warning on stderr first, and checked.
  Hosts are checked in parallel, the tables of one host (a gateway's GPIB
  instruments and its web page among them) one at a time, as are those of a
  GPIB board, and those of this machine's serial ports and USB; the lines are
  in the settings' order.  Name a gateway the same way in each table: under
  two names it is taken for two.
  After a timeout behind a gateway, the next table behind it waits out
  the gateway's 10 s of being busy (`scpi.GATEWAY_BUSY_S`).  Only the addresses in the file are contacted, nothing is
  scanned or broadcast: `[labjack_t7]` with a serial number and no host
  is skipped, and `[analog_discovery_3]` is skipped unless named
  (libdwf probes every FTDI device of the machine).  Nothing is sent
  but the bus commands of that question and the identity query; the
  module's docstring lists it for each table.  A GPIB instrument is then
  returned to local, also one that failed:
  `uv run check_instruments`, `uv run check_instruments hp_8560e hp_8753a`

### Query, send and clear

Every command of an instrument with an error queue or list has `query` and
`send`, which take messages in the instrument's own language, sent as given,
in order, with no check of their ranges:

- `query QUERY...` prints each answer on a line:
  `uv run hp_e4418b query "SENS:FREQ?" "OUTP:ROSC?"`
- `send MESSAGE...` prints nothing, and refuses a query:
  `uv run hp_e4418b send "SENS:FREQ 1GHZ"`

Each fails if the instrument has an error after.  `clear`, every SCPI
instrument's, sends `*CLS`: it empties the status registers and the error
queue, and a 34970A's alarm queue.

### Reset and preset

`reset` sends `*RST`: every SCPI instrument's command has it but tiny_gtc;
an SPD1000X takes it from firmware 2.1.2.12R3.
`preset` sends `SYST:PRES`, or an older instrument's own preset (8560E,
8662A, 8753A); a 34401A, 33120A, 33500B, 53132A, E3631A and SPD1000X have none.  Where
they differ:

| Instrument | `reset` | `preset` |
|---|---|---|
| E4418B | idle | free run |
| 2015 | idle | measuring continuously |
| 4263B | correction data kept, correction off | correction data cleared, correction on |
| 34461A | histogram and statistics off | on |
| 34970A | scan list, scaling and alarm limits erased | kept |
| MSO | factory default, preferences too | Default Setup, preferences kept |
| SSA3000X | the factory's settings | the preset type's, set at the front panel |

Either sets a 4263B's cable length to 0 m, and erases a 34970A's stored
readings and opens its channels.

### Any SCPI instrument

- **scpi** -- any SCPI instrument (`--resource RESOURCE`, no default):
  `identify`, `errors`, `query`, `send`, `clear`, `reset`, `status` (the status byte, `*STB?`, and its bits
  set).  Opening clears the device:
  `uv run scpi --resource TCPIP::generator.example::5025::SOCKET identify`

### Firmware

- **firmware_update** -- updates a Keysight instrument's firmware from its
  `.upd` file (`--resource RESOURCE FILE`, no default), by the SCPI sequence of
  Keysight's Firmware Update Utility: the file's description and image
  copied by `MMEM:DOWN`, unpacked by `DIAG:UPD:NKBIN`, progress polled,
  then a restart.  The image's MD5 and the model are checked before
  anything is sent.  `--code CODE` unlocks a locked instrument's
  calibration security first and locks it again before the restart.
  Anything that ends the update before the unpack, Ctrl-C included, stops
  it (`DIAG:UPD:STOP`) and locks the instrument again.  An instrument
  that takes the files by FTP is refused:
  `uv run firmware_update --resource TCPIP::generator.example::5025::SOCKET
  33500.upd`.
  `--usb DIR`, in place of `--resource`, sends nothing: it writes what the
  utility's `Prepare a USB drive` does under `DIR`, a USB drive's root,
  for the instrument's front-panel update: a folder for the family
  (`335xx`, `336xxA`, `DAQ970A`, `34461A`, or a 53200A counter's model)
  holding `Nk.bin`, the image decompressed, and `build.xml`, the
  description: `uv run firmware_update --usb /media/usb 33500.upd`
- **hp_e4418b_flash** -- writes an HP E4418B's firmware from Keysight's
  `.dload` file, which is not in the repository, over GPIB, as Keysight's
  Dload 2.1 does.  `recover` is not tried on a meter.  The meter's GPIB has to be
  behind a LAN gateway, and nothing else on it in use.  `check FILE` checks a
  file and sends nothing.  `flash FILE --backup DIR` saves the calibration
  tables and the service data to a new directory, writes the
  firmware, which empties the tables, the saved states and the settings, asks
  for the meter to be turned off and on, checks its version, and writes the
  tables back, and the service data if any of it was lost.  It refuses a boot
  ROM other than A.02.00 without `--force-run-on-old-bootloader`, which
  requires GPIB address 13.  `restore FILE --backup DIR` does the part after
  the download again.  `recover FILE` sends the file to a meter whose
  download stopped part way, turned on with the top softkey held, at address
  13:
  `uv run hp_e4418b_flash flash E4418-A1-09-01.dload --backup work/e4418b`

### Agilent 82357 USB/GPIB adapter

The Agilent 82357A and 82357B are driven by the package
[agilent-82357](https://github.com/charlieh0tel/agilent-82357)
(`agilent-82357>=0.9,<0.10` in `pyproject.toml`): a pyvisa backend in user
space, `pyvisa.ResourceManager("@agilent82357")`, and the `agilent_82357`
command.  Its README has the udev rule a user other than root needs, the
firmware, the board numbering and the timeouts.

- A resource name starting `GPIB<n>::`, as `GPIB0::22::INSTR`, is
  address 22 on board `n` of that backend to every command and bench
  script here: `uv run python bench/rs_smb100a.py GPIB0::28::INSTR`
- `AGILENT_82357_BOARDS` assigns the boards by serial number
  (`GPIB0=<serial>,GPIB1=<serial>`); without it they are numbered in
  the order of their serial numbers, as `uv run agilent_82357 find`
  prints them
- A timeout bounds a whole read: 1024 readings (about 17 kB) from a
  Keithley 2015 took 14.6 s, so a long read needs `timeout_s` above the
  10 s default
- `tests/test_drivers_on_agilent82357.py` runs the drivers through the
  backend on the fake adapter the package ships

### Counters

A counter's command has this verb (counter_cli):

| Verb | Options |
|---|---|
| `read` | `--channel N` where the counter has more than one (default the first); `--count N` (default 1); `--timeout S` (for each reading or for all, as the command's help says; default the model's).  Prints each reading on a line, in the function's units |

How a counter is configured, and what its `status` reads, are each
command's own.

- **tic_setup** -- sets a 53230A or 53132A up for a 1 PPS time interval
  from channel 1 to channel 2, each trigger level at the midpoint of its
  edge as a Keysight scope measures it (or at levels given), then reads
  the settings and the timebase back and takes a few readings.  A running
  scope is stopped while it measures, then run again.  `--impedance` has no
  default: it depends on the cabling.  `--channel C` sets one input
  alone, without resetting the counter, but opening it sends a device
  clear, which aborts a 53230A's measurement in progress:
  `uv run tic_setup --scope RESOURCE --scope-channels 1,3 --counter RESOURCE
  --model 53132A --impedance 50,1M --reference external`
- **hp_5334** -- an HP 5334A or 5334B (`--model`, by default the 5334A):
  `identify`, `status`, `errors`, `initialize`, `restart`, `hold`,
  `configure FUNCTION`, `levels`, `peaks`, `store`, `recall` and `read`
  above, the next readings, `overflow` for an overflow, `--timeout` for
  each.
  Every run opens the counter with a device clear, which keeps the front
  panel's setup but aborts the measurement in progress and zeroes a
  totalize count.  1 PPS from input A to input B, 50 ohm, 1 V:
  `uv run hp_5334 configure time-interval --level-a 1 --level-b 1
  --impedance-a 50 --impedance-b 50`, then
  `uv run hp_5334 read --count 10 --timeout 5`
- **hp_53132a**, **keysight_53230a** -- an HP 53132A or a Keysight
  53230A: `identify`, `errors`, `status` (the function, its gate time, each
  input's settings, the time interval's arming and the timebase, read
  back), `configure FUNCTION` and `read` above, by `READ?`, `none` for no
  measurement, `--timeout` for each, by default the model's (5 s; 7 s on
  the 53230A, which also ends a reading at its own timeout, `SYST:TIM`)
  and the gate time.  `configure` resets nothing, and an option left out
  leaves its setting as it is: `--channels C[,C]` (by default 1, or 1,2),
  `--gate-time S` (frequency, ratio, period, totalize), and for channel 1,
  and 2 likewise, `--level-1 V`, `--auto-level-1 on|off`, `--slope-1`,
  `--coupling-1`, `--impedance-1`, `--attenuation-1`, `--low-pass-1` and
  `--noise-rejection-1`.  `--help` lists each model's functions.
  tic_setup sets them up for a time interval at levels a scope measures.
  10 MHz into 50 ohm at a 1 s gate:
  `uv run hp_53132a configure frequency --gate-time 1 --impedance-1 50`,
  then `uv run hp_53132a read --count 10`
- **tiny_gtc** -- a tinyGTC in SCPI SERIAL mode (`--resource RESOURCE`, a
  serial port's, as `ASRL/dev/ttyACM0::INSTR`): `identify`, `status`, `errors`,
  `configure FUNCTION` and `read` above, a counter by `--channel 1|2`,
  input A or B.  `configure` stops the counter and sets its sample count
  to 1; `--frequency HZ` is the expected input frequency, or the NCO's for
  a phase, and `--gate S`, left out, stays as it is.  `read` sets the
  sample count, restarts the counter and prints its next `--count`
  readings, `none` for no reading; `--timeout` is for all of them, by
  default their gates and 15 s, which `read` waits in any case for late
  ones, to drop them:
  `uv run tiny_gtc configure freq --frequency 10M --gate 1`, then
  `uv run tiny_gtc read --count 10`

### Data acquisition

- **analog_discovery_3** -- a Digilent Analog Discovery 3 on USB, by
  `--serial SN` (the 12 characters after the library's `SN:`), by default
  the settings' `[analog_discovery_3] serial`, else the only one
  connected (`analog_discovery_3.from_settings()` for a program); one
  open in another process is refused.  Wavegen outputs and DIO lines
  left on stay on after the command; the supplies turn off.
  `list` prints every device the library finds, `identify` the one
  chosen: `uv run analog_discovery_3 identify`.  `acquire [FILE]` takes
  one record of the scope's channels (`--channel N`, repeated; by default
  1) and writes it as CSV, time and volts: `--range` 5 or 50 V peak to
  peak, `--offset V`, `--rate HZ` (100 MHz divided by a whole number),
  `--samples N` (16 to 16384); `--trigger N --level V` (`--slope`,
  `--hysteresis V`, by default 50 mV, `--position S`, the record's middle
  after the trigger, `--auto-timeout S`) waits for an edge, up to
  `--timeout S`:
  `uv run analog_discovery_3 acquire --rate 1M --samples 1000 --trigger 1 --level 1`.
  `set` and `output` drive the wavegen ([below](#function-generators))
- **hp_34970a** -- an HP 34970A: `identify`, `errors`, `query`, `send`,
  `clear`, `reset`, `preset`, `status` (the modules, the internal DMM, the
  scan, the readings and alarms held, the calibration's count, message and security) and `cycles
  [RELAY...]` (the relays' cycle counts, by default all):
  `uv run hp_34970a cycles 101 199`.  Opening it sends no
  device clear and no `*CLS`, so a scan goes on and queued alarms stay.
  `clear` erases the alarm queue; `reset` the stored readings, the scan
  list, the scaling and the alarm limits; `preset` the stored readings.
  `reset` and `preset` also open the channels and set the DACs to 0 V.
  Never `query "CAL?"`: it performs a calibration
- **labjack_t7** -- a LabJack T7 or T7-Pro by Modbus TCP, by `--host HOST`,
  `--serial N` (found by UDP broadcast) or both (the serial number
  checked); with neither, the settings' `[labjack_t7] host` and `serial`,
  either or both (`labjack_t7.from_settings()` for a program).
  `identify`, `status` (whether a stream runs, and DAC0's and DAC1's volts
  as set), `read-register NAME...` (an
  integer in decimal and in hex padded to its register's width,
  `1122867 (0x00112233)`),
  `write-register NAME VALUE` (a register the table has as writable),
  `write-dac DAC VOLTS` (DAC0 or DAC1, 0 to 5 V, also while a stream
  runs), `write-fio LINE high|low` (FIO0 to FIO7 made an output),
  `configure-ain CHANNEL` (`--range`, `--resolution`, `--negative`,
  `--settling`; one left out is not written) and
  `read-ain CHANNEL...`, volts as the device calibrates them;
  `calibration` prints the calibration constants from internal flash and
  `dump-calibration FILE` writes their 164 bytes to a new file;
  `stream CHANNEL... --rate HZ` writes a stream to standard output as CSV,
  scan number and volts per channel, after `#` lines with the settings
  (the scan rate the device's, read from it), each channel's negative
  channel and calibration, and stops it at `--scans N`, Ctrl-C or an error
  (`--read-timeout S` makes S s without a packet one);
  `stream-stop` stops a stream left running.  A stream settles every
  channel for its highest gain; its rate is left to the device, which
  reports one too fast as ScanOverlap, and
  `LabJackT7.scan_rate_limit_hz()` gives Table A.1.7's;
  `Stream.sample_offsets_us()` gives each channel's offset
  in the scan by Table A.1.8; docs/testing/labjack_t7.md has the timing measured, the
  external clock's documented behavior and long-stream limits:
  `uv run labjack_t7 --serial <serial> configure-ain 0 --resolution 12`,
  then `uv run labjack_t7 --serial <serial> read-ain 0`

### Function generators

A function generator's command has these verbs (function_generator_cli),
each with `--channel N` where the generator has more than one output, by
default the first:

| Verb | Options |
|---|---|
| `set FUNCTION` | FUNCTION `sine`, `square`, `triangle`, `ramp`, `noise`, `dc` or `user`; `--load 50\|inf` (required); `--frequency HZ` (none for noise and DC); `--amplitude A` (none for DC); `--unit vpp\|vrms\|dbm` (default `vpp`); `--offset V` (default 0; DC's level); `--duty PCT` (a square wave's; default the model's) |
| `status` | none: the waveform read back, and whether the output is on |
| `output on\|off` | none |

`set` leaves the output on or off, but on analog_discovery_3, below,
starts it.
What a model lacks (a function, a
frequency, an amplitude's unit) is refused by its driver before anything
is sent.

- **analog_discovery_3** -- the wavegen, `set` and `output` of the verbs
  above, `--channel 1|2` (W1, W2), no `status`.  `set` starts the
  output, which runs on after the command; `output off` stops it;
  `output on` is refused (the library has no waveform from a run before):
  `uv run analog_discovery_3 set sine --load inf --frequency 1k
  --amplitude 2`
- **hp_33120a** -- an HP 33120A: `identify`, `errors` and the verbs
  above.  It has no output switch: `output off` holds the output with a
  burst waiting for a trigger, at the offset (a square wave at one of its
  levels); noise, DC and a carrier above 5 MHz cannot be held off:
  `uv run hp_33120a set square --load inf --frequency 10k --amplitude 2
  --duty 25`
- **keysight_33500b** -- a Keysight 33500B Series generator: `identify`,
  `errors` and the verbs above, `--channel 1|2`:
  `uv run keysight_33500b set sine --channel 2 --load 50 --frequency 1M
  --amplitude 1`, then `uv run keysight_33500b output on --channel 2`.
  An amplitude in Vpp is sent as the low and high levels, in the order
  that keeps the levels in between within the old and the new together

### Multimeters

A multimeter's command has these verbs (multimeter_cli):

| Verb | Options |
|---|---|
| `configure FUNCTION` | FUNCTION `dc_volts`, `ac_volts`, `dc_current`, `ac_current`, `resistance`, `four_wire_resistance`, `frequency` or `period`; `--range R` (in the function's units; default auto range); `--nplc N` (integration time, power-line cycles); `--aperture S` (frequency's and period's gate time).  NPLC and aperture left out stay as the meter has them |
| `read` | `--count N` (default 1); `--timeout S` (for all the readings; default the model's).  Sets the triggering, immediate, one trigger of N readings at the meter's automatic delay, then prints each reading on a line, in the function's units, `none` for an overload |
| `status` | none: the function, its range and auto range, its NPLC (where it has one) or aperture (frequency, period), autozero, the input terminals and the triggering, read back |

A setting the function or the model lacks (an NPLC or aperture it does
not take, a count past its limit) is refused by its driver before
anything is sent.

- **hp_34401a** -- an HP 34401A or Keysight 34461A: `identify`, `errors`
  and the verbs above:
  `uv run hp_34401a configure dc_volts --nplc 10`, then
  `uv run hp_34401a read --count 10`.  Its own: `statistics on` starts
  the minimum, maximum, mean and count of the readings (the min-max math,
  cleared), `statistics off` stops them, `statistics` prints them,
  `none` for what an overload among them spoils, and refuses when they are
  off.  `high-impedance on` makes DC volts' input
  above 10 Gohm on the 100 mV, 1 V and 10 V ranges (refused, DC volts'
  range read first, at a fixed range above 10 V), `off` 10 Mohm on every
  range.  `status` also prints both settings
- **keithley_2015** -- a Keithley 2015: `identify`, `errors` and the
  verbs above; `status` in the distortion function prints its settings
  (kind, unit, range, fundamental, highest harmonic, shaping filter,
  cutoffs) in place of a function's:
  `uv run keithley_2015 status`.  Its own: `distortion KIND` (`thd`,
  `thd_n` or `sinad`) selects the distortion function, auto ranged, with
  `--unit db|percent` (default dB), `--fundamental HZ|acquire|auto`
  (default `acquire`: measured once, now), `--shaping` (`none`,
  `c_message`, `ccitt`, `ccir_arm`, `a_weighting` or `ccir`),
  `--low-cutoff HZ`, `--high-cutoff HZ` (left out, off) and
  `--highest-harmonic N` (THD only), each checked before the meter is
  opened; `read` then takes the readings:
  `uv run keithley_2015 distortion thd --unit percent`.
  `fundamental HZ|acquire|auto` sets the fundamental alone; `fundamental`
  prints the frequency in use, in Hz, the one set or the last acquired

### Signal generators

A signal generator's command has these verbs (signal_generator_cli):

| Verb | Options |
|---|---|
| `set` | `--frequency HZ`; `--level DBM`; one or both, each in the model's range; given both, a level above the model's specified maximum at that frequency is refused.  The output stays on or off, but for a level on hp_8662a, below |
| `output on\|off` | none |
| `fm` | `--rate HZ` and `--deviation HZ`, FM from the internal source; `--external ac\|dc` and `--deviation HZ`, from the external input, where 1 V peak gives the deviation; or `--off`, FM off (hp_8662a `--model 8662A`: all modulation off) |
| `preset` | none: the generator's preset, output off |

What a model lacks (a frequency, a level, an FM rate) is refused by its
driver before anything is sent.

- **hp_8662a** -- an HP 8662A or 8663A (`--model 8662A|8663A`, default
  8663A): `status` (the STATUS key message, which reading clears of
  an entry error) and the verbs above; no `identify` or `errors` (no
  identity query or error queue).  Its level's code
  turns the output on, so `set --level` does; `set --frequency` alone
  leaves the level and the output as they are; `output on` sends
  nothing and warns, the level from before not being known.  Opening sends nothing, so `fm`
  leaves the output as it is: `uv run hp_8662a --model 8663A fm --rate 1k
  --deviation 5k`, then `uv run hp_8662a --model 8663A set --frequency
  100M --level -10`, then `uv run hp_8662a --model 8663A set --frequency
  150M`
- **rs_smb100a** -- an R&S SMB100A: `identify`, `errors`, `status` (the
  frequency, the level, the output and FM, read back) and the verbs
  above.  A level above the one specified at the frequency queues
  "Level Overrange", which is raised:
  `uv run rs_smb100a set --frequency 100M --level -10`, then
  `uv run rs_smb100a output on`

### Phase analyzer

- **tiny_pfa** -- a tinyPFA (`--port`, by default the settings'
  `[tiny_pfa] port`, as a udev rule's symlink; refused while another program,
  as a running `log`, has it open): `identify`, `status`, `log`, `log-off`,
  `analyze LOG`.  `log` sets decimation, tau and frequency (by default 10,
  0.1 s and 10 MHz), logs unwrapped phase over USB and writes it, one row
  per line with host UTC and monotonic time, to `logs/` (gitignored) until
  interrupted; then it turns the log off.  A gap row gives the lines missing,
  found from the host's monotonic clock, before the first line after them:
  one lost alone too, but none in the log's last 2 s;
  a lost port is reopened and set up again, if the unit there is the one
  the log began with, and the log ended if it is another.  `analyze` (the `adev` extra: `uv sync --extra adev`) writes, beside
  the log, plots of phase, frequency, ADEV with MDEV, and TDEV, out to a
  tenth of the run; the deviations as CSV; and the phase and frequency steps
  found, with UTC and, given `--timezone`, local time.  Run `log` in tmux:
  `uv run tiny_pfa log`, then `uv run tiny_pfa analyze logs/FILE.csv`

### Power supply

A power supply's command has these verbs (power_supply_cli), `--channel`
required on a supply of several channels:

| Verb | Options |
|---|---|
| `set` | `--voltage V --current A` (required), `--channel NAME`: the output stays on or off |
| `measure` | `--channel NAME`: the measured voltage, V, and current, A |
| `output on\|off` | `--channel NAME`; none where the channels switch together |
| `status` | none: whether the output is on, and each channel's limits and measured voltage and current |

- **hp_e3631a** -- an HP E3631A: `identify`, `errors`, the verbs above and
  `track on|off`; a channel is `p6v`, `p25v` or `n25v`, and `output`
  switches all three.  Opening it changes no output and no limit:
  `uv run hp_e3631a set --channel p6v --voltage 3.3 --current 0.5`

- **siglent_spd1000x** -- a Siglent SPD1168X or SPD1305X: `identify`,
  `errors`, the verbs above, `remote-sense on|off` (4-wire or 2-wire),
  `current-protection A` and `voltage-protection V` (what turns the output
  off; the voltage's from firmware 2.1.2.12R2).  `status` prints the
  regulation, the sense, the timer and the current protection too.  By LAN,
  `TCPIP::<host>::INSTR`, not the socket.  A measurement is up to about
  0.2 s old: `uv run siglent_spd1000x set --voltage 5 --current 0.5`, then
  `uv run siglent_spd1000x output on`

### Source/measure unit

- **keysight_b2901a** -- a Keysight B2901A: `identify`, `errors`,
  `status` (every setting, read back), `output on|off`,
  `set-source voltage|current --level --limit` and `measure-resistance`,
  readings of V, A and ohms, then their count, mean and standard
  deviation, the output off and its settings (remote sense, the low
  terminal) as they were at the end however it ends (`--count`
  readings, 10 by default, or Ctrl-C, or an error).  By default 4-wire
  (`--two-wire`), the low terminal floating (`--grounded`), 1 mA at a 2 V
  limit (`--current`, `--limit`), the voltage in auto range
  (`--voltage-range`), 1 PLC (`--nplc`); `--auto` is the SMU's automatic
  resistance mode, auto range from 2 kohm to 200 Mohm (`--lower`,
  `--upper`, `--range`), the test current 1 mA at most and 10 nA as the
  SMU set it with the output off; `--offset-compensation`.  A reading at the limit is marked
  and left out of the summary:
  `uv run keysight_b2901a measure-resistance --count 20 --nplc 10`

### Oscilloscope and CAN FD

- **keysight_mso** -- the scope: `identify`, `errors`, `status` (the run
  state, trigger mode, acquisition, timebase and each channel's settings,
  read back), `acquire [FILE]` (a single acquisition as the scope is
  set, each `--channel N`'s record as CSV, of `--samples N` points or
  every one, `nan` for one not acquired and `-inf` or `inf` for one
  clipped at the bottom or the top of the display, waiting `--timeout S`
  for the trigger), `grab [FILE]` (a screenshot, PNG), `save FILE` (every
  setting, to a new file) and `restore FILE`, `save-mask FILE` (the mask
  loaded, as `.msk` text, to a new file) and `restore-mask FILE` (it, or a
  `.msk` file on `--channel N`, the mask test turned off first):
  `uv run keysight_mso save setup.bin`
- **keysight_mso_serial** -- the RX and TX packets in a serial decode the
  scope's Lister saved as CSV: `uv run keysight_mso_serial scope_0.csv`
- **canfd_eye_test** -- a CAN FD eye-diagram mask test at any nominal and
  data bit rate (Keysight ships masks for 500k/4-10M only); writes `.msk`
  files, or with `--resource` loads the mask and runs the test
- **canfd_frame_gen** -- plays valid CAN FD frames (optionally with a
  fault, slow edges, or several senders) on the scope's waveform
  generator, for testing without a bus; the generator's output is off
  while the frame and its levels are sent, and stays off if the scope
  refuses any
- **canfd_trigger_check** -- measures the bus's BRS widths, suggests the
  eye test's trigger window and checks that every trigger lands on a BRS
  bit (`segments`, `analyze`, `suggest`).  `segments` does a Default
  Setup first unless given `--no-reset`, which the waveform generator's
  frame needs
- **canfd** -- what the CAN FD tools share: bit rates and labels, the
  BRS trigger window, polarity, the `--channel`/`--impedance`/`--probe`
  options, Ctrl-C between queries, a timed run's polling and files
- **canfd_monitor** -- counts CAN FD frames, error frames, spec errors
  and bus utilization with the scope's decoder, until Ctrl-C or for
  `--seconds`, then saves the totals and a screenshot

Pass the scope with `--resource RESOURCE` (canfd_monitor and
`canfd_trigger_check segments`: by default the settings' `[keysight_mso]
resource`):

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

### Spectrum analyzers

A spectrum analyzer's command has these verbs (spectrum_analyzer_cli):

| Verb | Options |
|---|---|
| `sweep` | `--center HZ` and `--span HZ`, or `--start HZ` and `--stop HZ`; `--reference-level DBM` (default 0); `--detector` (default normal); `--attenuation DB`, `--rbw HZ`, `--vbw HZ`, `--sweep-time S` (default: left to the analyzer); `--timeout S`.  Sets the sweep, takes it and prints its peak |
| `peak` | none: prints the highest point of the trace |
| `marker HZ` | `--noise`, the noise in 1 Hz; `--count N` with it, the mean in dB of N readings, each of a fresh sweep, then the count and the standard deviation.  Prints the trace at a frequency |
| `trace [FILE]` | none: writes the trace as CSV |

A sweep or a marker outside the model's limits is refused before the
analyzer is opened.

The command of a spectrum analyzer that can have a tracking generator has
these verbs (spectrum_analyzer_cli):

| Verb | Options |
|---|---|
| `tracking-generator on\|off` | `--level DBM`, in the model's range: set before the output is turned on, or after it is turned off.  Refused on an analyzer without a tracking generator |
| `power-offset DB` | none: offsets the generator's displayed level, for a loss or a gain after it |
| `store-thru` | none: stores the trace as the thru normalization subtracts, over the one stored, then takes a sweep (`store_thru()` takes none), leaving the analyzer in single sweep |
| `normalize on\|off` | `--reference-level DB`; `--reference-position`, from the bottom of the display, in the model's measure: set before normalization is turned on, or after it is turned off.  On, the trace shown is the trace less the thru.  Where it changes normalization, or the reference with normalization on, the verb takes a sweep after (`set_normalization()` takes none), leaving the analyzer in single sweep, so that the trace is of that state.  On, it warns on standard error of a trace at the highest value the model holds, past the top of the screen, above which it reads low (the 8560E); the settings stand |

Its `status` prints the generator's state and offset, then the
normalization, after the sweep's, on an analyzer that has a generator.
With normalization on, `peak`, `marker` and `trace` give dB.

- **hp_8560e** -- the HP 8560E.  Opening it sends no device clear, so the
  front panel's setup stays.
  - `identify`, `errors`, `drain`, `preset`, `status`
  - With Option 002, the tracking generator (300 kHz to 2.9 GHz), the
    verbs above, its level -10 to +2.8 dBm:
    `uv run hp_8560e tracking-generator on --level -10`.
    `status` prints its level, the offset added, not whether it is
    on, which has no query, then its offset, the power sweep's range and
    the normalization; a preset turns the output off.  `tracking-peak`
    runs the tracking peak routine, with the output on, a thru
    connected and trace A or B in clear-write, which it cannot check; it is
    refused above 2.9 GHz and in a sweep of 30 ms or less; `power-sweep on|off [--range DB]`
    sweeps the level up from the one set, by 0 to 12.75 dB; `leveling
    internal|external` levels it from the ALC input instead, which with
    nothing there leaves the output unleveled, above the level set.
    Without the option each is refused
  - `store-thru` also writes over state register 9; `normalize`'s
    `--reference-position` is in divisions; `--reference-level` is the
    level at that position, by default the top of the screen, and a trace
    more than a sixth of a division above the top (1.67 dB at 10 dB a
    division) reads as that, with no error: `normalize on` warns of a trace
    that high; a preset turns normalization off
  - the core verbs above; `sweep` with an
    `--attenuation` below 10 dB is refused if the whole band, swept
    first, has anything above -10 dBm at the mixer through it, and on a
    model other than the 8560E, whose band that is (as are
    `measure-phase-noise` and `measure-danl`); a reference level above
    the attenuation less 10 dB is refused, as the analyzer would lower
    it
  - `grab [FILE]` writes the screen as SVG, drawn from the HP-GL the
    analyzer plots
  - `dump-state [FILE]` and `restore-state FILE` (JSON: the revision,
    then each query and its answer).  A restored
    `RLCAL` is then stored only at the front panel (CAL, REF LVL ADJ,
    STORE REF LVL)
  - `dump-cal FILE` writes the 8 KiB configuration memory, which holds
    the calibration constants, in 80 s:
    `uv run hp_8560e dump-cal cal_backups/8560E_SN<serial>_<yyyymmdd>_eerom.bin`
  - `dump-rom FILE` writes the firmware; it takes hours, and resumes a
    file already there
  - Each dump prints its progress to stderr, then the file's size and
    SHA-256; `dump-cal` refuses a file already there and writes the file
    only once the read is done
  - With an HP 85620A mass memory module fitted: `catalog` prints what
    its memory stores (functions, variables, traces, limit lines), each
    with its bytes, and the bytes free, or with `--card` what its memory
    card holds (the card stays selected); `load-dlp PATH...` defines
    functions (downloadable programs) in it, each from a file `NAME.dlp`
    holding the function's text, or from a directory of them, and stops
    at the first one the analyzer refuses; it sends none if one holds
    `ZRDWR` with a value, `ZET`, `ZENTID` or `ZENTSER`:
    `uv run hp_8560e load-dlp third_party/hp/Phase_Noise_and_Spur_Measurement_Utilities_Firmware_EPROM_A/dlp/`
    (the functions of HP's 85671A and 85672A utilities)
  - `dispose NAME` deletes one thing the module stores and
    `dispose-all` everything in its memory, the traces and limit lines
    too; neither asks
  - `card-store [NAME...]` copies functions and limit lines
    (`NAME.DLP`, `NAME.LIM`, names of 1 to 9 characters) to the module's
    memory card, every one unless told; the card is the only way to keep
    a copy of them (the module has no query for a function's text).  A
    card written by module firmware 910116 or later cannot be read by an
    earlier module.  `card-load FILE...` copies files from the card to
    the module.  A card is formatted at the front panel (FORMAT CARD), or
    by the module when a function is first copied to a blank one
  - `set-clock [WHEN]` sets the module's clock, to the computer's
    local time unless told (`2026-12-08T14:30:00`); `date` prints its
    date (the module has no query for the time)
  - `measure-phase-noise FILE --carrier HZ` presets, measures the carrier's
    single-sideband noise from 100 Hz to 1 MHz of offset, presets again
    (also after a failure or Ctrl-C) and writes the run
    as JSON (`phase_noise_file`), to a file not there already (refused
    before the analyzer is opened); it prints each spur's offset and level in
    dBc; `--integrate LOW_HZ HIGH_HZ` prints the
    noise/carrier ratio, the jitter and the residual FM between two offsets,
    with the spurs there and without (where the points with a noise value
    span none of the limits, the run is written without integrals and the
    command fails);
    `--cross-check` prints the analyzer's own noise marker beside it in each
    decade; `--label TEXT` says what is measured; `--csv FILE` writes the
    points as CSV too; `--plot FILE` (a PNG or an SVG; the `plot` extra);
    an output that is the `--danl` file or another output (by its path or
    as a link to it) is refused before the analyzer is opened;
    `--danl FILE`, a `measure-danl` file of the same analyzer, puts its
    displayed noise in place of the specified for the analyzer-noise flag
    and the plot: for each decade, through its own resolution bandwidth
    and by the reference level less the attenuation (at the mixer), along
    the line between the file's levels (each reference level less its
    attenuation) either side of the decade's, the lowest's below them;
    between two frequencies the greater of the two; the specified outside
    the frequencies or through a bandwidth not measured, and above the
    levels the greater of it and the highest's (each such decade warned
    of on stderr);
    where the analyzer's noise is of a bound in the file, a point is
    flagged `analyzer-bound` too (in the file, the CSV and the plot),
    flagged `analyzer-noise` against the bound; the run's file names it
    (`measured_noise`: its name, date and SHA-256); one measured more than
    30 days from the run is warned of on stderr, and used:
    `uv run hp_8560e measure-phase-noise vco.json --carrier 300M --label "VCO board 3" --plot vco.png`
  - `plot-phase-noise FILE... PLOT` draws runs saved by
    `measure-phase-noise`, one over another, without the analyzer;
    `--label TEXT` for each run names it anew, and `--integrate LOW_HZ
    HIGH_HZ` integrates each between two offsets; `--danl FILE`, as
    above, and a run whose file has another displayed noise (or, without
    `--danl`, a measured one; by its SHA-256, so also the same file
    edited) has its analyzer noise and the flags it
    puts on its points worked out again with this one, and nothing else,
    which stderr says (refused for a run without its decades);
    `--floor FILE`, a `measure-floor` file of one of the runs (by the
    SHA-256 of the run's file, so not of the same file edited), at most
    one a run, flags that run's points against its floor in place of the
    displayed noise, the readings unchanged; a floor of another analyzer
    or of no run plotted is refused, one measured more than 30 days from
    its run is warned of on stderr and used, and at a point it has not the
    displayed noise (`--danl`'s, or the specified) is taken, which stderr
    says; with the first run's floor, the plot's dotted line is that
    floor, the displayed noise where it has no point, and each point of it
    that is a bound is marked (a gray tri-down, in the legend); a plot that
    is one of the files it reads is refused:
    `uv run hp_8560e plot-phase-noise baseline.json vco.json both.png`.
    [examples/phase_noise](examples/phase_noise/README.md) has a run, its
    floor and their plot.
  - `measure-floor RUN OUT`, the input terminated, presets and takes a
    `measure-phase-noise` run's sweeps again as its file has them (span,
    resolution and video bandwidths, reference level, detector, sweep
    time, attenuation, number of sweeps), reduces them over the run's
    points as the run's were, prints the floor at each beside the run's
    reading, and writes it as JSON (`noise_floor_file`) naming the run,
    its date and its file's SHA-256, not over a file there.  A run of
    another analyzer, or an analyzer other than an 8560E, is refused.  It
    presets the analyzer again after, also after a failure or Ctrl-C.  A
    floor with a trace point it averages pinned at the display's bottom
    edge (the reference level less 100 dB), or their mean within 1 dB of
    it, clipped, is kept as a bound, the floor at or below it: printed
    after `<=`, `bounded` in the file, and with `--floor` a point flagged against it is flagged
    `analyzer-bound` too.  Below 10 dB of attenuation the band is swept
    first, as for `measure-danl`:
    `uv run hp_8560e measure-floor vco.json vco_floor.json`
  - `measure-danl FILE`, the input terminated, presets and reads the
    noise marker, in 1 Hz, at each frequency of a grid (`--start HZ`,
    100 kHz or a span of the widest bandwidth; `--stop HZ`, the top of
    the band less half that span; `--points-per-decade N`, 3, about 35
    to 40 minutes), each moved off the 10 MHz reference's harmonics,
    where the analyzer shows residual lines of its own, by 3 spans of the
    widest bandwidth or 5 MHz if less, through each resolution bandwidth (`--rbws HZ,...`, those
    `measure-phase-noise` sweeps its decades with: 10, 100, 300, 3k and
    30k) and at each reference level (`--reference-levels DBM,...`,
    -60,-50,-40,-30,-20,-10), each in a sweep 100 resolution bandwidths
    wide about the frequency with the sample detector; it prints each
    frequency's readings by bandwidth, less the
    attenuation (`--attenuation DB`, 0), beside the specified displayed
    noise, and writes the table as JSON (`danl_file`), not over a file
    there.  A reading with a trace point it averages pinned at the
    display's bottom edge (the reference level less 100 dB), or with
    their mean within 1 dB of it, where the analyzer holds a level below
    the screen, clipped, is kept as a bound, the noise at or below it: printed after `<=`, and `bounded` in the
    file.  Any other in the bottom division is noise read, not clipped.
    A reading with a trace point at the reference level is refused.  A reading with a discrete line among the trace points
    it averages, as `measure-phase-noise` finds a spur, is read again a
    quarter span lower; with one there too it is kept as a bound, printed
    after `<=`, `residual` in the file, and logged on stderr.  The file
    has where each reading was taken (`measured_hz`), beside its point's
    frequency (`frequency_hz`).  It presets the analyzer
    again after, also after a failure or Ctrl-C.  Below 10 dB of
    attenuation
    the band is swept first, and refused if anything in it would be
    above -10 dBm at the mixer:
    `uv run hp_8560e measure-danl noise_floors/8560E_SN<serial>_<yyyymmdd>_danl.json`
  - `plot-danl FILE PICTURE` draws a `measure-danl` file as a .png or
    .svg (the `plot` extra), written over a file there but not over
    `FILE`; the analyzer is not opened.  On the left, the noise against
    frequency, a line for each resolution bandwidth, at one reference
    level (`--reference-level DBM`, the lowest measured), with the
    specified displayed noise of the analyzer's serial number; on the
    right, the noise against the reference level (the level at the mixer
    if the file's attenuation is not 0), the mean in dB over frequency.
    A reading clipped or of a residual line is a bound and drawn hollow,
    and so is a mean with any such reading in it, an upper bound of the
    mean:
    `uv run hp_8560e plot-danl noise_floors/8560E_SN3517A01898_20261214_danl.json danl.png`
  - `measure-flatness --siggen NAME --sensor FILE` reads the
    configuration memory, measures the flatness at the 8560E's 88
    frequencies (2 MHz to 2.89 GHz) against a 436A or an E4418B
    (`--meter-model hpe4418b`) at a cal factor of 100%, as for
    measure_power, through a power
    splitter (`--splitter DB` or `--splitter-table FILE`, the analyzer
    arm less the meter arm) with the display at 1 dB a division, so the
    level at the input has to be within 10 dB below `--reference-level`.
    The splitter being passive, `--power` and the splitter's ratio bound
    the level at the input: a bound above `--reference-level` is refused
    before anything is sent (0 dBm and a ratio of -10 dB: -10.41 dBm).
    A peak more than 15 kHz from the generator's frequency stops the run.  It
    writes the memory read, the readings, a
    table, a new 8 KiB image with the flatness entries corrected for
    each error less the error at 300 MHz (whose entry stays), and its
    diff.  An error is the level at the input less the analyzer's
    reading: above zero the analyzer reads low, below zero high; the
    table's second comment line says so, and the lines printed give each
    in words (`reads 0.39 dB high`).  They go to cal_backups/
    (`--out-dir DIR`), named
    `8560E_SN<serial>_<yyyymmdd>_flatness_before_eerom.bin`,
    `_flatness_readings.csv`, `_flatness_table.csv`,
    `_flatness_eerom.bin` and `_flatness_diff.csv`.  Each reading is
    written as it is taken, so a run that fails keeps those it took.  With
    any of these files there, the run's have `_flatness_2` in place of
    `_flatness`, then `_flatness_3`.  It writes nothing to
    the analyzer and over no file.  A generator level (`--power`) above
    the sensor's `max_dBm` is refused, the splitter's loss not counted.
    The image is not loaded by any command here:
    `uv run hp_8560e measure-flatness --siggen rssmb100a --sensor rf_sensors/sensors/8482A_SN2652A12432.toml --splitter 0`
  - `reduce-flatness READINGS DUMP --sensor FILE` computes the table,
    image and diff again from saved readings and a dump, without the
    analyzer, named by the readings' serial number and today's date,
    `_flatness_reduced_table.csv`, `_flatness_reduced_eerom.bin` and
    `_flatness_reduced_diff.csv`, so a measurement's files of the same
    day do not stop it; the
    readings carry the analyzer's serial number and the DAC words they
    were taken with, and a dump holding another serial number or other
    words is refused, so an image with the correction is not corrected
    twice.  READINGS may be a measurement's table as well, which holds the
    same
  - `report-flatness TABLE` writes a report of a table as a PDF beside
    it, `_report.pdf` in place of `_table.csv` (`--out FILE` for another
    place), over no file and without the analyzer: the figures in words,
    the error less the error at 300 MHz by frequency, its half above zero
    marked as the analyzer reading low and its half below as reading
    high, the splitter ratio by frequency, and the table.  Everything in
    it is from the table; the day is the one in the table's name.  It
    needs the plot extra (`uv sync --extra plot`):
    `uv run hp_8560e report-flatness cal_backups/8560E_SN3517A01898_20261222_flatness_table.csv`
  - `measure-splitter-arm FILE --siggen NAME --sensor FILE` is one pass
    for a splitter table: it steps the generator over the same 88
    frequencies and writes the level the sensor on the meter
    (`--meter-model`, as for `measure-flatness`) reads,
    corrected by its cal factor, to `FILE`, over no file.  The analyzer
    is not opened.  A level above the sensor's maximum is refused.  Two
    passes with the same sensor make a table: on the
    meter's arm, then on the end of the analyzer's arm, its pad and
    cable with it, the other arm terminated each time:
    `uv run hp_8560e measure-splitter-arm meter_arm.csv --siggen rssmb100a --sensor rf_sensors/sensors/8482A_SN2652A12432.toml`
  - `reduce-splitter METER_ARM ANALYZER_ARM TABLE` writes the
    `--splitter-table` file from the two passes, the analyzer arm less
    the meter arm at each frequency, over no file, and opens nothing;
    passes not at the same frequencies are refused:
    `uv run hp_8560e reduce-splitter meter_arm.csv analyzer_arm.csv splitter.csv`
- **siglent_ssa3000x** -- a Siglent SSA3000X Plus, its spectrum
  analyzer, EMI measurement and modulation analyzer modes, on its LAN port (`TCPIP::<host>::INSTR`, or
  `TCPIP::<host>::5025::SOCKET`).  The limits are those of the model
  `*IDN?` names (data sheet), the widest model's before it is opened.
  - `mode` prints the analyzer's mode, and `mode spectrum|modulation|emi`
    changes it; no other verb does.  A verb of one mode is refused in another, before
    it sets or reads anything; `identify`, `errors`, `query`, `send`,
    `clear`, `reset`, `preset`, `grab` and `mode` are for any.  `mode emi` needs the
    option EMI and `mode modulation` the option AM.  What was set in a mode is
    not kept when it is left: set the sweep again.  Each change takes a second
    more than the analyzer's answer, as two with no pause between crash it.
    Example:
    `uv run siglent_ssa3000x mode`
  - `identify`; `errors` (the error bits of `*ESR?`: the programming
    guide has no error queue query); `status` (the start, stop, center
    and span, the reference level, the attenuation, bandwidths and sweep
    time with whether each is coupled, the preamplifier, single or
    continuous sweep and its count, the detector, the trace mode, the
    averaging, the scale and the unit, read back); `reset`; `preset`;
    `preamp on|off`, the internal preamplifier, 20 dB: turned on, the
    analyzer lowers a reference level above the attenuation less 40 dB,
    or raises a coupled attenuation, with no error
  - the tracking generator's and the normalization's verbs above: its
    level -20 to 0 dBm, from -40 on the SSA3075X Plus; `normalize`'s
    `--reference-position` is a whole percent:
    `uv run siglent_ssa3000x tracking-generator on --level -20`
  - the core verbs above, by trace 1 and marker 1; `sweep` refuses a
    reference level above the attenuation less 20 dB, or less 40 with the
    preamplifier on (the attenuation left out, the model's most), which
    the analyzer would lower with no error, and leaves the analyzer
    in single sweep, and the preamplifier, trace mode and averaging as
    they are; `marker --noise` takes a sweep of its own, with the noise
    marker on, and sets the detector back after; one reading is of one
    sweep, and ten in a row scattered by 10 to 18 dB.  Narrow the video
    bandwidth first: after `sweep --rbw 100e3 --vbw 1000`, eight in a row
    lay within 1.1 dB; or average with `--count N`.  Example:
    `uv run siglent_ssa3000x sweep --center 100M --span 1M --rbw 10k`,
    then `uv run siglent_ssa3000x trace trace.csv`
  - `limit-line 1|2 upper|lower` sets a limit line to one level (`--level
    DBM`) or to points (`--points HZ:DBM,...`) and turns it on, and
    `limit-line 1|2 off` turns it off; `limit-test on|off` turns the test
    of the trace against them on or off, and `limit-test read` prints
    `pass` or `fail`.  Not tried on an analyzer.  Example:
    `uv run siglent_ssa3000x limit-line 1 upper --points 88M:-50,108M:-50`
  - `channel-power`, `adjacent-channel-power`, `occupied-bandwidth`,
    `time-power`, `intercept` and `carrier-to-noise`, the analyzer's
    built-in measurements: each turns its measurement on, sets and takes
    the sweep its arguments give, as `sweep`'s, and prints the results.
    For power in noise or a signal like it, `--detector average
    --average-type power`.  `reflection HZ` prints the return loss,
    reflection coefficient and VSWR there, with the reflection measurement
    on and calibrated by a bridge at the front panel.  `measurement`
    prints the one that is on, and `measurement off` turns it off.  Not
    tried on an analyzer.  Example:
    `uv run siglent_ssa3000x channel-power --center 100M --span 10M
    --bandwidth 1M --detector average --average-type power`
  - `measure-phase-noise`, `plot-phase-noise`, `measure-floor`,
    `measure-danl` and `plot-danl` as the hp_8560e's above, by the data
    sheet's noise of the model, the preamplifier off: not tried on an
    analyzer.  The carrier is held to -20 dBm at the mixer; each decade
    is swept 8 times; `measure-danl`'s reference levels stop, unless told,
    at the attenuation less 20 dB, and it takes two sweeps a reading,
    each of one trace point.  Signals above -20 dBm in the band, the
    first LO's feedthrough at 0 Hz among them, refuse 0 dB:
    `--attenuation 10` checks none.  Example:
    `uv run siglent_ssa3000x measure-danl danl.json --points-per-decade 1`
  - the EMI measurement mode's, after `mode emi`:
    `emi-scan` sets a CISPR band (`--band A|B|C|BC|D`) or `--start` and
    `--stop`, scans once with up to three detectors (`--detector
    peak|quasi-peak|average`, each its own trace) and prints each one's
    highest point; `emi-trace [FILE] [--trace N]` writes a trace as CSV;
    `emi-status` prints the settings; `emi-limit-line 1|2|3 on|off` sets a
    line in dBuV (`--level` or `--points HZ:DBUV,...`), its margin and its
    trace, and `emi-limit-test on|off|read` tests against them, on only after
    a line is, and off with the last; `emi-meters
    HZ` and `emi-meter 1|2|3 on|off` set the meters, and `emi-read-meters
    [--peak-hold]` prints the level of each that is on, by a command that is
    not in the programming guide.  The signal list is on the screen alone: no
    command reads it.  The quasi-peak needs a dwell time (`--dwell`) of 100 ms
    or more.
    A tone between two points of a scan reads up to 6 dB low;
    `--points-per-rbw 3` narrows the step.
    Example: `uv run siglent_ssa3000x emi-scan --band C --detector peak
    --detector quasi-peak`
  - analog modulation, after `mode modulation`: `modulation-measure am|fm
    --center HZ` sets the trigger to free run, which the mode has not after a
    power-up, waits for the third new result after its settings, or
    averages `--average N`, and prints the carrier's power, the rate, the
    depth or the deviation, and the carrier's offset.  The offset is
    without its sign, which the analyzer reverses at some settings: move
    `--center` a known amount and see whether it grows or shrinks.  `--ifbw HZ`
    and `--low-pass off|HZ`, the IFBW over 6, 20, 60, 200, 600 or 2000, set
    the filters: the defaults, 1.2 MHz and 200 kHz, are too wide for a rate
    of 1 kHz, and a low-pass under about three times the rate takes the
    harmonics away.  These commands are not in the programming guide; they
    are in the V6.3R16 firmware's command table, and tried.
    `modulation-sinad am|fm --center HZ`, with the same filters, computes the
    SINAD, (S+N+D)/(N+D) in power, from the demodulated waveform, over
    `--captures N`, 5 by default, the tone near the rate measured or `--tone
    HZ`; what the analyzer's screen calls SINAD is not.  What is below
    `--high-pass off|HZ`, 300 Hz by default, does not count, and FM's CTCSS
    tone is measured apart.
    `modulation-marker X [--trace N]` prints a trace at an X, and
    `modulation-status` the settings.  More in
    [docs/siglent_ssa3000x_modulation.md](docs/siglent_ssa3000x_modulation.md).
    Example:
    `uv run siglent_ssa3000x modulation-measure fm --center 100M --ifbw 60k
    --low-pass 3k`
  - `grab [FILE]` writes a screenshot, a PNG, in any mode.  Its command is
    not in the programming guide; it is in the V6.3R16 firmware's command
    table, and tried in each of the three modes

### Network analyzer

- **hp_8753a** -- the HP 8753A.  Settings are of the active channel
  (`channel 1|2`).  Not tried on an analyzer: `cal`, `cal-save`,
  `cal-restore` and `cal-kit` with a kit file.
  - State: `identify`, `errors`, `preset`, `status`, `save-register`,
    `recall-register`, `dump-state`, `restore-state`, `dump-eeprom`,
    `dump-ram`
  - Stimulus: `stimulus`, `list-sweep`, `power-sweep`, `cw-time`,
    `low-pass-frequencies`
  - Measurement: `measure`, `autoscale`, `average`, `correction`,
    `trigger`, `sweep`, `marker`, `trace`, `time-domain`, `gate`
  - Limits: `limit-table`, `limit-lines`, `limit-test`, `limit-results`
  - `grab [FILE]` writes the display as SVG, drawn from the HP-GL the
    analyzer plots
  - `touchstone FILE` sweeps and writes a `.s1p` or a `.s2p`.  A `.s2p`
    takes a sweep for each S-parameter and needs an 85046A/B test set.
    A `.s1p` is of `--measurement`: an S-parameter, A/R or B/R; A, B,
    R and A/B are refused.
    Uncorrected data is refused unless given `--uncorrected`.  With the
    transform to the time domain on, the start and stop the analyzer
    answers are times, so `touchstone`, `trace`, `cal-save` and
    `cal-restore` refuse:
    `uv run hp_8753a touchstone dut.s2p`
  - `cal-kit FILE` defines the user calibration kit from a kit file
    ([cal_kits/example.toml](cal_kits/example.toml), all placeholders),
    saving it only if the definition left no error;
    `cal-kit --select KIT` selects one.  A preset selects the 7 mm kit,
    so select the kit again after one
  - `cal TYPE` makes a calibration, asking for each standard in turn.
    Set the stimulus and select the kit first: a calibration holds only
    at the stimulus it was made at
  - `cal-save FILE` and `cal-restore [FILE]` keep a calibration as JSON,
    naming the fixture's ID (`--fixture`, by default the settings'
    `fixture`); `cal-restore` without FILE restores `--calibration`'s or
    the settings' `calibration`, and refuses a file of another fixture or
    model of analyzer (an 8753A's `IDN?` answers 0 for its serial number,
    so two 8753As are told apart by the fixture's ID only).  No other
    verb restores one: `--calibration FILE` with another verb is refused.  `cal-save`, `dump-state`,
    `dump-eeprom` and `dump-ram` refuse a file already there
- **hp_8753d** -- the HP 8753D, by the same verbs.  Its differences:
  - 30 kHz to 3 GHz, 6 GHz if it answers that it has Option 006
  - `status` prints its options, where the firmware answers them, and
    serial number too
  - `cal` makes a response calibration only: calibrate from the front panel,
    then `cal-save`
  - `cal-restore` refuses the calibration of another 8753D, by its serial
    number, which firmware before 5.34 does not give
  - `dump-state` writes the learn string as JSON with the model and firmware
    revision it is of; `restore-state` refuses another's, unless it is of an
    older revision the analyzer can be told to take (`SELL`)
  - `save-register` and `recall-register` take registers 1 to 31
  - `interpolation on|off`: interpolated correction, a calibration kept on as
    the stimulus changes; `cal-save` refuses with it on
  - `power-range N|auto` holds the source in a range or lets it choose,
    `port-power coupled|uncoupled` gives the ports one power or two, and `source`
    prints both.  Uncoupled, `measure` first selects the port that `stimulus
    --power` is of: S11 or S21 port 1, S22 or S12 port 2
  - `harmonic second|third|off` measures a harmonic of the source's frequency,
    with Option 002; frequencies printed stay the source's
  - `dump-eeprom` reads nothing but the serial number if that is not the
    analyzer's
  - `dump-rom` writes the program ROM, 1 MiB, in over 4 hours, and
    `dump-ram` the CMOS RAM, 512 KiB, in over 2; each resumes a file that
    is there

### Transistors

- **bjt** -- tests bipolar transistors with pulses, hFE against IC, VCE(sat)
  at a forced beta and output curves, to match pairs and qualify
  substitutes.  Wiring: the B2901A 4-wire, High to the collector and Low to
  the emitter; a supply's + through a resistor and the 34401A or 34461A,
  reading current, to the base, its - to the emitter (reversed for PNP)
  - `bjt plan --part NTE53 --profile power` prints a run's limits and opens
    no instrument
  - `bjt measure --part NTE53 --sample A1 --profile power --out DIR` checks
    the device at 1 V, its polarity with the base off and then its gain,
    runs the profile's tests (`--test` names fewer) and writes a CSV file
    each.  `--resistor OHM` and `--resistor-power W`
    give the resistor used, `--supply` and `--channel` the supply
  - `--no-meter` does without the multimeter: IB is computed from the
    supply's voltage and the resistor, and may be off by 0.2 V over the
    resistance (2 mA with 100 ohm), so hFE at low IC is poor
  - `bjt report FILE... --profile power --out DIR` prints and writes each
    device's results and which pairs of a part match, with plots (the `plot`
    extra)
  - `bjt storage --part NTE53 --sample A1 --profile power --out DIR` measures
    an NPN device's storage time and collector rise at the ICs of the
    profile's `[storage]`, in a circuit of its own
    (`docs/testing/bjt_storage_wiring_npn.png`), after checking its leads at
    2 V; it writes a CSV file, which `report` passes over, and a `.npz` of
    each record.  `--load OHM` gives the collector's resistance as measured.
    It changes the scope's settings and leaves them so
- **peak_dca75** -- a Peak Atlas DCA Pro (DCA75) on USB, by `--serial SN`, by
  default the settings' `[peak_dca75] serial`, else the only one connected
  (`peak_dca75.from_settings()` for a program).  `test` tests what is on the
  leads and prints the part, its leads and what was measured; `dump-cal FILE`
  writes the calibration constants; `status` says whether it tests.  Firmware
  0029 is needed, but for `identify`, `status` and `dump-cal`.  Turned off,
  which it does by itself, it is not on the bus.  The udev rule a user other
  than root needs is in the module's docstring:
  `uv run peak_dca75 test`
- **peak_dca75_curves** -- the curves of the part on a DCA75, which it tests
  first for its leads, polarity and ranges: a transistor's `ic-vce`,
  `hfe-vce`, `hfe-ic`, `ic-ib` and `ic-vbe`; a `diode`'s, and a Zener diode's
  reverse one, `zener`; a MOSFET's or a JFET's `id-vds` and `id-vgs`; an
  IGBT's `igbt-ic-vce` and `igbt-ic-vge`; and a regulator's `vout-vin` and
  `iq-vin`, up to 12 mA and 12 V (a regulator's input to 12.5 V: `--sweep`
  for one rated less).  CSV to a file or standard output, and `--plot FILE` (needs the plot extra).
  `--steps FIRST,LAST` and `--traces N` set the traces, `--sweep FIRST,LAST`
  and `--points N` the points, in A and V.  A P part's voltages and currents
  are given with their signs reversed:
  `uv run peak_dca75_curves ic-vce curve.csv --plot curve.png --steps 20u,100u`
- **peak_dca75_flash** -- writes a DCA75's firmware from the Intel HEX file
  that Peak's updater installs, in about 30 s.  The file and the bootloader's
  memory map are checked before anything is erased, and the serial number and
  the calibration constants read before and after.  Stopped halfway, the same
  command begins again.  The bootloader needs a udev rule of its own, in the
  module's docstring:
  `uv run peak_dca75_flash DCAPro0029.hex`
- **bjt/devices.toml** -- the parts: polarity, ratings, and the data sheet's
  hFE and VCE(sat).  `vebo_v`, taken as 5 V if left out, limits the reversed
  base of `bjt storage`.  The limits are by default half the rated IC, a tenth of
  it for IB, and a quarter of VCEO and of the power; a profile's `[limits]`
  overrides them
- **bjt/profiles/** -- `small_signal`, `medium_power` and `power`: the pulse,
  the base resistor, the tests' currents and voltages, and the matching
  tolerances; `power` has the storage time's circuit too

### RF power sensors

- **cal_rf_sensor** -- calibrates a sensor on a power meter
  (`--meter-model`: `hp436a`, the default, or `hpe4418b`) against a
  generator, and writes the readings (CSV) and the run's settings (TOML)
  to `rf_sensors/runs/`, named by the sensor, generator, day and time.  It
  measures at the sensor file's levels and label's points, or at
  `--levels DBM,...` and `--frequencies HZ,...` (within the label's; between
  its points the cal factor is linear); what the generator cannot make is
  printed and left out, a level above the one it is specified for at a
  frequency at that frequency only, and the TOML has what was asked.
  The meter is zeroed, with the output off, before each level, and at a
  level 10 dB or less above the sensor's minimum before each point.
  `--siggen hp33120a` (15 MHz, -22.04 to +23.97 dBm) and `keysight33500b`
  (output 1, both outputs reset; 20 MHz, -56.02 to +23.97 dBm) are for the
  8482A's points from 100 kHz to 10 MHz.
  `--siggen manual --siggen-name NAME` is for a generator with no driver,
  set by hand: the command prints the frequency and the level to set at each
  point and waits for Enter, or `s` to skip it, and asks for the output off
  before each zero.  check_sensors takes such a run once the generator has a
  file in `rf_sensors/generators/`.
  `--no-reference` skips the reading of POWER REF and its prompts, the meter
  calibrated and the sensor on the generator already.  It
  refuses to run if either file is there, a level is outside the
  sensor's range, or POWER REF less the sensor's `reference_pad_dB` is
  above its `max_dBm`.  Set the 436A's CAL ADJ first, as the sensor's
  label says; calibrate an E4418B first, its reference cal factor the
  label's REF CF.  The meter reads at a cal factor of 100%, as for
  measure_power.
  Not run on a 436A or an 8663A since their drivers moved to pyvisa:
  `uv run cal_rf_sensor --sensor rf_sensors/sensors/<file>.toml --siggen NAME`,
  or with `--levels -20,-10,0,10 --frequencies 100k,1M,50M,4.2G`
- **hp_e4418b** -- an HP E4418B power meter with an 8480 series sensor
  (`--resource RESOURCE`, by default the settings'): `identify`, `version`
  (the firmware's, the DSP's, the gate array's and the boot ROM's revisions, the
  firmware's date, the options, and the processor board's and the system's
  versions), `errors`,
  `status` (what the meter flags, its settings and what it corrects its
  readings by), `read` (dBm; `--count N`; `--how triggered|settled|latest`:
  a new measurement, the second of two within 0.01 dB, or the one the
  meter has), `zero`, `calibrate` (on POWER REF, by the reference cal
  factor), `reference on|off` (POWER REF), `reference-cal-factor PERCENT`
  (the label's REF CF, set before calibrating), `cal-factor PERCENT`,
  `frequency HZ`, `averaging COUNT|auto`, `resolution 1|2|3|4` and
  `preset`.  A reading the meter queues an error with is not printed and
  exits 1.  Closing returns the meter to its front panel, in free run.
  The meter's sensor calibration tables: `tables` lists them (and the offset
  tables), `table-print NAME`, `table-save NAME FILE`, `table-load SENSOR
  [NAME]` (a sensor file's label, REF CF and points), `table-restore FILE
  [--name NAME]`, `table-rename NAME NEW` (up to 12 letters, digits and
  underscores), `table-select NAME` and `table-use on|off` (off sets the
  reference cal factor to 100% and leaves the cal factor as it was: set both
  again, and calibrate). `table-load` and `table-restore` save what the
  table held first, in cal_backups/ (or `--out-dir DIR`), and write nothing
  if they cannot, or if it holds the same; so does `table-clear NAME`, which empties a table.
  `dump-cal [DIR]` saves every table that holds factors and the serial
  number, options and versions the meter's battery keeps, in cal_backups/
  unless told; `dump-ram FILE` writes the whole 512 KiB of battery-backed
  RAM to a file, in half an hour, which cannot be written back; `restore-tables FILE...` writes such tables back, leaves
  alone those that are the same, and gives one the meter no longer has an
  empty table, renamed:
  `uv run hp_e4418b restore-tables cal_backups/E4418B_SN<serial>_<yyyymmdd>_table_*.json`.
  With a
  table on, the meter corrects readings by it at `frequency`'s, linear
  between its points as measure_power is, but holding the end point's
  outside them, where measure_power refuses; and it calibrates by the
  table's reference cal factor. measure_power, cal_rf_sensor and the
  flatness measurement read at 100% with one on, and correct by the file.
  CUSTOM_0 to CUSTOM_9 are shipped empty:
  `uv run hp_e4418b table-load rf_sensors/sensors/8482A_SN2652A12432.toml`,
  which without a NAME writes the sensor's own table, `8482A_12432`, an empty
  custom one renamed if the meter has none; if none is empty it is refused.
  Offsets, for what is before the sensor: `offset-table-load FILE NAME`
  writes a CSV file (`frequency_hz,percent`: what the pad or the cable
  passes, 1 to 150%, not dB, so 10 for a 10 dB pad) to a frequency dependent
  offset table (CUSTOM_A to CUSTOM_J), saving what it held;
  `offset-table-select NAME` and `offset-table-use on|off`; `table-print`,
  `table-save`, `table-restore` and `table-rename` take it too.
  `channel-gain DB` adds one number to each reading at every frequency, -100
  to 100 dB, 10 for a 10 dB pad, and turns itself on; `channel-gain-use
  on|off`. `duty-cycle PERCENT`, 0.001 to 99.999, divides each reading by
  it, for the power of a rectangular pulse, and turns itself on;
  `duty-cycle-use on|off`. measure_power, cal_rf_sensor and the flatness
  measurement refuse a meter with any of these on.
  Limits: `limits channel|window LOWER UPPER`, the channel's in dBm, the
  window's in the unit it shows; `limits-use channel|window on|off`, one set
  at a time; `status` prints the count of readings outside, which each
  measurement started clears unless `limits-auto-clear channel|window off`;
  `limits-clear channel|window` clears it.
  To calibrate:
  `uv run hp_e4418b reference-cal-factor 98`, then `uv run hp_e4418b zero`
  and `uv run hp_e4418b calibrate`
- **measure_power** -- measures a signal with a power meter
  (`--meter-model`, as for cal_rf_sensor) and a sensor, corrected by the
  sensor's cal factor at the signal's frequency.  Set CAL ADJ, or
  calibrate the E4418B, first.  The meter reads at a cal factor of 100%: a
  436A is set to before each reading, wherever its dial is, and an E4418B
  meanwhile, a sensor table on or not, its own put back after, on an error
  or Ctrl-C too.  A crash or a lost bus can leave it at 100%, which
  `hp_e4418b table-use on` puts right with a table on.  An E4418B with
  an offset or a duty cycle on is refused.  It warns of a cal factor that
  is suspect, not fully legible or without a verdict in the sensor's check
  file (`--strict` refuses it) and of a reading outside the sensor's range, and once,
  without `--zero`, of one 10 dB or less above its minimum; it exits 1
  if the meter marks a reading not valid:
  `uv run measure_power --sensor rf_sensors/sensors/<file>.toml --mhz 50`
- **check_sensors** -- checks each sensor's factory cal factors against
  the calibration runs, marks each point trusted, consistent, suspect or
  unchecked, writes `rf_sensors/sensors/checks/<sensor>.toml` (generated;
  do not edit) and prints the suspect points: `uv run check_sensors`
- **report_sensors** -- a PDF report of one calibration run, or up to four
  side by side: a sensor on two generators, two meters or two days.  The
  error is the reading, corrected by the sensor file, less the level set:
  positive, the sensor reads above it.  It has the mean and the spread
  over the levels by frequency, the error at each level, each later run
  less the first, all in charts and tables, and the generator's level error
  and mismatch where the files have them.  One run's is written beside it;
  `--out FILE` names another, and a report of several.  It is not written
  over.  Needs the `plot` extra:
  `uv run report_sensors rf_sensors/runs/<run>.toml rf_sensors/runs/<other>.toml --out report.pdf`
- **rf_sensors/sensors/** -- a TOML file a sensor: its range, the levels a
  run measures at and its label's data, with a photo of the label in
  `labels/`
- **rf_sensors/generators/** -- each generator's level error by frequency
  and output VSWR, from its data sheet in `third_party/`
- **rf_sensors/runs/** -- calibration runs, and report_sensors' reports of
  each sensor on the SMB100A, read by a 436A on 2025-05-13 (A) and by an
  E4418B on 2026-12-24 (B):
  - [8481H SN2703A09730](rf_sensors/runs/sensor_8481H_SN2703A09730_rssmb100a_20261224T173421_report.pdf)
  - [8481H SN2703A13236](rf_sensors/runs/sensor_8481H_SN2703A13236_rssmb100a_20261224T183420_report.pdf)
  - [8482A SN2652A12432](rf_sensors/runs/sensor_8482A_SN2652A12432_rssmb100a_20261224T192348_report.pdf)
  - [8484A SN2237A11252](rf_sensors/runs/sensor_8484A_SN2237A11252_rssmb100a_20261224T194513_report.pdf)
- **rf_sensors/comparison/** -- the sensors' runs compared across generators
  and meters:
  [the page](https://htmlpreview.github.io/?https://github.com/charlieh0tel/ee-instruments/blob/main/rf_sensors/comparison/index.html).
  `uv run python rf_sensors/comparison/compare_runs.py` writes it again; the
  runs it takes are named in the script, the prose is in `template.html`.

## License

MIT
