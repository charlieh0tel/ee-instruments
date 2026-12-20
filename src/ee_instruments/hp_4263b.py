"""HP/Agilent 4263B LCR meter, by SCPI.

Commands, frequencies, levels, ranges and measurement times are from the
operation manual, 9018-01378 (third_party/agilent/), chapter 5, "GPIB
Reference", and chapter 4, "Remote Operation".

`set_settings()` checks a `Settings` against the meter's limits, then sends
each setting; it raises `ScpiError` if the meter queues an error, and
nothing is read back.  `settings()` reads what the meter has.  The order
is one in which each setting is valid with those before it:

- auto range first, as the 100 kohm and 1 Mohm ranges are not available
  at 100 kHz, nor the 100 mohm range below 315 mV, and a level set below
  315 mV on the 100 mohm range moves the range to 1 ohm;
- the cable length before the frequency, as a cable length moves a
  frequency it does not have to one it has, and a frequency is refused at
  a cable length that lacks it;
- the sensor function before the two parameters' formats, which the meter
  refuses unless they suit the function (manual, `CALCulate1:FORMat`);
- the frequency, the level and the measurement time;
- a held range last: range hold, then the range.

`measure()` triggers one measurement and returns its status and both
parameters, by the bus trigger the manual's examples use: ASCII transfer,
`TRIG:SOUR BUS` and `INIT:CONT ON`, then `*TRG`, which triggers and
answers the reading.

A mode is one of the measurement parameter pairs of Table 5-2 without
Option 001 (Rdc, and the transformer's L2, N, M and R2).  On a meter with
Option 001, `SENS:FUNC:CONC ON` takes two sensor functions; set it off
before `set_settings()`.  20 kHz is Option 002's only: a meter without it
sets 10 kHz and queues no error.

Correction (manual, chapter 7, "Correction Functions of the 4263B"):
`set_correction_method()` picks OPEN/SHORT or OPEN/SHORT/LOAD, `collect()`
measures a standard on the fixture, which turns correction on, and
`set_correction()` turns it on or off.  The OPEN and SHORT standards are
measured at every frequency at the long measurement time and the present
level, so they hold for any frequency set after; the LOAD standard is
measured at the present settings, against the reference
`set_load_reference()` gives, and corrects at its frequency only.  `*RST`
turns correction off but keeps the data and the LOAD reference.  The meter
stores a reference part of magnitude below `LOAD_REFERENCE_MIN_OHM`, zero
included, as that minimum, and queues no error.

Correction data is taken at the cable length set; take it again after
changing the cable length.

Not here: the comparator, DC bias, the contact check, averaging, the
trigger delay, the level monitor and the data buffers.

# Testing

.. include:: ../../docs/testing/hp_4263b.md
   :start-line: 2
"""

import math
from dataclasses import dataclass
from enum import Enum, IntEnum, StrEnum
from typing import NamedTuple

from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INT,
    Codec,
    Parameter,
    ScpiInstrument,
    keyword,
)
from ee_instruments.units import check_range

# A meter ships at GPIB address 17 (manual, "Reading the GPIB Address").
# Its table in the site's settings (ee_instruments.config).
CONFIG_SECTION = "hp_4263b"
# The test signal frequencies, Hz; 20 kHz with Option 002 only.
FREQUENCIES_HZ = (100.0, 120.0, 1e3, 10e3, 20e3, 100e3)
# The test signal level, Vrms: (least, most), and its step.
LEVEL_RANGE_V = (0.02, 1.0)
LEVEL_STEP_V = 0.005
# How far from a step a level may be, as a fraction of a step.
LEVEL_STEP_TOLERANCE = 1e-6
# The cable lengths the phase is corrected for, m (`CALibration:CABLe`),
# and the highest frequency each has, Hz.
CABLE_LENGTHS_M = (0, 1, 2, 4)
MAX_FREQUENCY_HZ_BY_CABLE_M = {0: 100e3, 1: 100e3, 2: 20e3, 4: 1e3}
# The measurement ranges, ohms.
RANGES_OHM = (0.1, 1.0, 10.0, 100.0, 1e3, 10e3, 100e3, 1e6)
# The 100 mohm range needs a level of at least this, V.
LOWEST_RANGE_MIN_LEVEL_V = 0.315
# The 100 kohm and 1 Mohm ranges are not available at this frequency, Hz.
HIGH_RANGES_OHM = (100e3, 1e6)
HIGH_RANGES_EXCLUDED_HZ = 100e3
# How long measure() waits for its reading by default, s: the longest
# trigger delay, 9.999 s, then auto range's five measurements at the
# longest measurement time, 1.205 s (manual, Table 8-4), with averaging
# off.
MEASURE_TIMEOUT_S = 20.0
# What measure() sends before it triggers: ASCII transfer, the bus trigger,
# the trigger system initiated continuously.
TRIGGER_SETUP = ("FORM ASC", "TRIG:SOUR BUS", "INIT:CONT ON")
# Triggers a measurement and answers its reading.
TRIGGER_QUERY = "*TRG"
# How long collect() waits for a standard's data by default, s: the OPEN
# and SHORT standards are measured at every frequency at the long
# measurement time.
CORRECTION_TIMEOUT_S = 60.0
# The LOAD standard's reference: the magnitude of its resistance and of its
# reactance, ohms, least and most.  The meter stores a smaller magnitude as
# the least.
LOAD_REFERENCE_MIN_OHM = 1e-7
LOAD_REFERENCE_MAX_OHM = 1e9
# Measures a standard (no query).
COLLECT = "SENS:CORR:COLL"
# A standard's correction data: two numbers.
CORRECTION_DATA_QUERY = "SENS:CORR:DATA?"
# The fields of *TRG's answer: status and two parameters, and with the
# comparator on, its two results.
READING_FIELDS = (3, 5)


class SensorFunction(StrEnum):
    """What the meter measures, as `SENSe:FUNCtion` names it."""

    # Equivalent series circuit.
    IMPEDANCE = "FIMPedance"
    # Equivalent parallel circuit.
    ADMITTANCE = "FADMittance"


class Format(StrEnum):
    """A parameter computed from the measured vector, as
    `CALCulate{1|2}:FORMat` names it."""

    REAL = "REAL"
    IMAGINARY = "IMAGinary"
    MAGNITUDE = "MLINear"
    PHASE = "PHASe"
    CP = "CP"
    CS = "CS"
    LP = "LP"
    LS = "LS"
    D = "D"
    Q = "Q"
    RP = "RP"


class ModeCommands(NamedTuple):
    """The sensor function and the primary and secondary parameters'
    formats that select a mode (manual, Table 5-2)."""

    function: SensorFunction
    primary: Format
    secondary: Format


class Mode(Enum):
    """A measurement parameter pair: primary, then secondary."""

    Z_THETA = ModeCommands(SensorFunction.IMPEDANCE, Format.MAGNITUDE, Format.PHASE)
    R_X = ModeCommands(SensorFunction.IMPEDANCE, Format.REAL, Format.IMAGINARY)
    Y_THETA = ModeCommands(SensorFunction.ADMITTANCE, Format.MAGNITUDE, Format.PHASE)
    G_B = ModeCommands(SensorFunction.ADMITTANCE, Format.REAL, Format.IMAGINARY)
    CP_D = ModeCommands(SensorFunction.ADMITTANCE, Format.CP, Format.D)
    CP_Q = ModeCommands(SensorFunction.ADMITTANCE, Format.CP, Format.Q)
    CP_G = ModeCommands(SensorFunction.ADMITTANCE, Format.CP, Format.REAL)
    CP_RP = ModeCommands(SensorFunction.ADMITTANCE, Format.CP, Format.RP)
    CS_D = ModeCommands(SensorFunction.IMPEDANCE, Format.CS, Format.D)
    CS_Q = ModeCommands(SensorFunction.IMPEDANCE, Format.CS, Format.Q)
    CS_RS = ModeCommands(SensorFunction.IMPEDANCE, Format.CS, Format.REAL)
    LP_D = ModeCommands(SensorFunction.ADMITTANCE, Format.LP, Format.D)
    LP_Q = ModeCommands(SensorFunction.ADMITTANCE, Format.LP, Format.Q)
    LP_G = ModeCommands(SensorFunction.ADMITTANCE, Format.LP, Format.REAL)
    LP_RP = ModeCommands(SensorFunction.ADMITTANCE, Format.LP, Format.RP)
    LS_D = ModeCommands(SensorFunction.IMPEDANCE, Format.LS, Format.D)
    LS_Q = ModeCommands(SensorFunction.IMPEDANCE, Format.LS, Format.Q)
    LS_RS = ModeCommands(SensorFunction.IMPEDANCE, Format.LS, Format.REAL)


class MeasurementTime(Enum):
    """The measurement time mode, by the aperture, s, that
    `FIMPedance:APERture` sets it with."""

    SHORT = 0.025
    MEDIUM = 0.065
    LONG = 0.5


class Status(IntEnum):
    """A measurement's status, as the meter answers it."""

    NORMAL = 0
    OVERLOAD = 1
    NO_CONTACT = 2


class Standard(StrEnum):
    """A correction standard on the fixture, as `CORRection:COLLect`
    names it."""

    OPEN = "STAN1"
    SHORT = "STAN2"
    LOAD = "STAN3"


class CorrectionMethod(StrEnum):
    """The standards a correction uses, as `CORRection:COLLect:METHod`
    names them."""

    OPEN_SHORT = "REFL2"
    OPEN_SHORT_LOAD = "REFL3"


@dataclass(frozen=True, kw_only=True)
class Settings:
    """What a measurement is made with; the defaults are `*RST`'s."""

    mode: Mode = Mode.CP_D
    frequency_hz: float = 1e3
    # Test signal level, Vrms.
    level_v: float = 1.0
    # A held range, ohms; None for auto range.
    range_ohm: float | None = None
    measurement_time: MeasurementTime = MeasurementTime.MEDIUM
    # The test cable's length, m: one of CABLE_LENGTHS_M.
    cable_length_m: int = 0


@dataclass(frozen=True, kw_only=True)
class Reading:
    """One measurement: its status and the mode's two parameters, as the
    meter answers them."""

    status: Status
    primary: float
    secondary: float


def _quoted(function: SensorFunction) -> str:
    return f"'{keyword(SensorFunction).format(function)}'"


def _format_time(time: MeasurementTime) -> str:
    return FLOAT.format(time.value)


def _parse_time(answer: str) -> MeasurementTime:
    aperture_s = float(answer)
    for time in MeasurementTime:
        if aperture_s == time.value:
            return time
    raise ValueError(f"not a MeasurementTime: {answer!r}")


SENSOR_FUNCTION = Parameter(
    header="SENS:FUNC",
    codec=Codec(_quoted, keyword(SensorFunction).parse),
)
PRIMARY = Parameter(header="CALC1:FORM", codec=keyword(Format))
SECONDARY = Parameter(header="CALC2:FORM", codec=keyword(Format))
FREQUENCY_HZ = Parameter(header="SOUR:FREQ", codec=FLOAT)
LEVEL_V = Parameter(header="SOUR:VOLT", codec=FLOAT)
AUTO_RANGE = Parameter(header="SENS:FIMP:RANG:AUTO", codec=BOOL)
RANGE_OHM = Parameter(header="SENS:FIMP:RANG", codec=FLOAT)
CABLE_LENGTH_M = Parameter(header="CAL:CABL", codec=INT)
MEASUREMENT_TIME = Parameter(
    header="SENS:FIMP:APER", codec=Codec(_format_time, _parse_time)
)


def _format_impedance(impedance: complex) -> str:
    return f"{FLOAT.format(impedance.real)},{FLOAT.format(impedance.imag)}"


def parse_pair(answer: str) -> complex:
    """Two numbers, `<first>,<second>`, as first + j second.  Raises
    ValueError for anything else."""
    fields = answer.split(",")
    if len(fields) != 2:
        raise ValueError(f"not two numbers: {answer!r}")
    return complex(float(fields[0]), float(fields[1]))


CORRECTION = Parameter(header="SENS:CORR", codec=BOOL)
CORRECTION_METHOD = Parameter(
    header="SENS:CORR:COLL:METH", codec=keyword(CorrectionMethod)
)
# The LOAD standard's reference: R + jX, ohms.
LOAD_REFERENCE_OHM = Parameter(
    header="SENS:CORR:CKIT:STAN3", codec=Codec(_format_impedance, parse_pair)
)


def check_load_reference(impedance_ohm: complex) -> None:
    """Raises ValueError for a resistance or reactance of magnitude above
    LOAD_REFERENCE_MAX_OHM."""
    for name, part in (
        ("resistance", impedance_ohm.real),
        ("reactance", impedance_ohm.imag),
    ):
        if abs(part) > LOAD_REFERENCE_MAX_OHM:
            raise ValueError(
                f"LOAD reference {name} {part} ohm: magnitude at most"
                f" {LOAD_REFERENCE_MAX_OHM} ohm"
            )


def check_settings(settings: Settings) -> None:
    """Raises ValueError for a frequency, level, range or cable length the
    meter does not have, a frequency not available at the cable length, or
    a range not available at the frequency or level."""
    if settings.frequency_hz not in FREQUENCIES_HZ:
        raise ValueError(
            f"frequency {settings.frequency_hz} Hz: one of {FREQUENCIES_HZ}"
        )
    if settings.cable_length_m not in CABLE_LENGTHS_M:
        raise ValueError(
            f"cable length {settings.cable_length_m} m: one of {CABLE_LENGTHS_M}"
        )
    max_frequency_hz = MAX_FREQUENCY_HZ_BY_CABLE_M[settings.cable_length_m]
    if settings.frequency_hz > max_frequency_hz:
        raise ValueError(
            f"frequency {settings.frequency_hz} Hz: at most {max_frequency_hz} Hz"
            f" with a {settings.cable_length_m} m cable"
        )
    check_range("level", settings.level_v, LEVEL_RANGE_V, unit="V")
    steps = settings.level_v / LEVEL_STEP_V
    if not math.isclose(steps, round(steps), abs_tol=LEVEL_STEP_TOLERANCE):
        raise ValueError(f"level {settings.level_v} V: not in {LEVEL_STEP_V} V steps")
    range_ohm = settings.range_ohm
    if range_ohm is None:
        return
    if range_ohm not in RANGES_OHM:
        raise ValueError(f"range {range_ohm} ohm: one of {RANGES_OHM}")
    if range_ohm == RANGES_OHM[0] and settings.level_v < LOWEST_RANGE_MIN_LEVEL_V:
        raise ValueError(
            f"range {range_ohm} ohm: needs a level of at least"
            f" {LOWEST_RANGE_MIN_LEVEL_V} V"
        )
    if (
        range_ohm in HIGH_RANGES_OHM
        and settings.frequency_hz == HIGH_RANGES_EXCLUDED_HZ
    ):
        raise ValueError(
            f"range {range_ohm} ohm: not available at {HIGH_RANGES_EXCLUDED_HZ} Hz"
        )


def settings_commands(settings: Settings) -> list[str]:
    """What sets `settings`, in the order the module's docstring gives.
    Raises ValueError as check_settings() does."""
    check_settings(settings)
    mode = settings.mode.value
    commands = [
        AUTO_RANGE.command(True),
        CABLE_LENGTH_M.command(settings.cable_length_m),
        SENSOR_FUNCTION.command(mode.function),
        PRIMARY.command(mode.primary),
        SECONDARY.command(mode.secondary),
        FREQUENCY_HZ.command(settings.frequency_hz),
        LEVEL_V.command(settings.level_v),
        MEASUREMENT_TIME.command(settings.measurement_time),
    ]
    if settings.range_ohm is not None:
        commands += [AUTO_RANGE.command(False), RANGE_OHM.command(settings.range_ohm)]
    return commands


def parse_reading(answer: str) -> Reading:
    """What `*TRG` or `FETCh?` answers: `<status>,<primary>,<secondary>`,
    then the comparator's two results if it is on, which are dropped.
    Raises ValueError for anything else."""
    fields = answer.split(",")
    if len(fields) not in READING_FIELDS:
        raise ValueError(f"not a reading: {answer!r}")
    status, primary, secondary = fields[:3]
    return Reading(
        status=Status(INT.parse(status)),
        primary=float(primary),
        secondary=float(secondary),
    )


class HP4263B(ScpiInstrument):
    def set_settings(self, *, settings: Settings) -> None:
        """Set what a measurement is made with.  Raises ValueError, before
        anything is sent, for a setting check_settings() refuses, and
        ScpiError if the meter queues an error."""
        self.set(*settings_commands(settings))

    def settings(self) -> Settings:
        """What the meter has.  Raises ValueError for a sensor function and
        formats that are not one of `Mode`'s (an Option 001 mode)."""
        commands = ModeCommands(
            self.get(SENSOR_FUNCTION), self.get(PRIMARY), self.get(SECONDARY)
        )
        try:
            mode = Mode(commands)
        except ValueError as error:
            raise ValueError(f"{self.resource_name}: no mode {commands}") from error
        return Settings(
            mode=mode,
            frequency_hz=self.get(FREQUENCY_HZ),
            level_v=self.get(LEVEL_V),
            range_ohm=None if self.get(AUTO_RANGE) else self.get(RANGE_OHM),
            measurement_time=self.get(MEASUREMENT_TIME),
            cable_length_m=self.get(CABLE_LENGTH_M),
        )

    def measure(self, *, timeout_s: float = MEASURE_TIMEOUT_S) -> Reading:
        """Trigger one measurement and return it.  Raises ScpiError if the
        meter refuses the trigger's setup, TimeoutError if the reading
        does not come within `timeout_s`, after settle(), and ValueError
        for an answer that is not a reading."""
        self.set(*TRIGGER_SETUP)
        with self._timeout(timeout_s, settle=True):
            answer = self.query(TRIGGER_QUERY)
        try:
            return parse_reading(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {TRIGGER_QUERY} answered {answer!r}"
            ) from error

    def set_correction_method(self, *, method: CorrectionMethod) -> None:
        """Which standards the correction uses.  Raises ScpiError if the
        meter queues an error."""
        self.set(CORRECTION_METHOD.command(method))

    def correction_method(self) -> CorrectionMethod:
        return self.get(CORRECTION_METHOD)

    def set_load_reference(self, *, impedance_ohm: complex) -> None:
        """The LOAD standard's value, R + jX, ohms.  Raises ValueError,
        before anything is sent, for a part check_load_reference() refuses,
        and ScpiError if the meter queues an error."""
        check_load_reference(impedance_ohm)
        self.set(LOAD_REFERENCE_OHM.command(impedance_ohm))

    def load_reference(self) -> complex:
        """The LOAD standard's value, R + jX, ohms."""
        return self.get(LOAD_REFERENCE_OHM)

    def collect(
        self, *, standard: Standard, timeout_s: float = CORRECTION_TIMEOUT_S
    ) -> None:
        """Measure `standard`, on the fixture now, for the correction, and
        turn correction on.  Raises TimeoutError if it is not done within
        `timeout_s`, after settle(), and ScpiError if the meter queues an
        error."""
        self.write(f"{COLLECT} {standard}")
        with self._timeout(timeout_s, settle=True):
            self.wait()
        self.check_errors(f"{COLLECT} {standard} refused")

    def correction_data(self, *, standard: Standard) -> complex:
        """A standard's correction data, the meter's two numbers as first +
        j second.  Raises ValueError for an answer that is not two
        numbers."""
        query = f"{CORRECTION_DATA_QUERY} {standard}"
        answer = self.query(query)
        try:
            return parse_pair(answer)
        except ValueError as error:
            raise ValueError(
                f"{self.resource_name}: {query} answered {answer!r}"
            ) from error

    def set_correction(self, *, on: bool) -> None:
        """Correct the measurements with the data collected, or not.  Raises
        ScpiError if the meter queues an error."""
        self.set(CORRECTION.command(on))

    def correction(self) -> bool:
        return self.get(CORRECTION)
