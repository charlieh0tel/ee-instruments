"""Time-interval counters: a time interval from a start channel to a stop
channel, one reading per pulse pair, for a 1 PPS logger; and the counters'
other functions.

`configure()` sets every setting a time interval depends on, after a reset.
`select()` selects any Function the model has, its channels and its gate
time, and `change_channel()` changes the settings given of one input, both
without a reset: what is not given stays as the counter has it.
`set_channel()` and `set_reference()` set one input's settings or the timebase
and nothing else, leaving the rest as it is.  A setter sends its commands and
raises `ScpiError` if the counter queues an error; nothing is read back, so a
value the counter rounds (a level, to its step) is taken without complaint.
The getters read what the counter has: `channel_state()`, `impedance_ohm()`,
`arm()`, `function()`, `reference()`, `reference_auto()`.  The timebase is
the exception: it is set once and every reading depends on it, so it is read
back and a difference raises SettingsMismatch.

A measurement's timebase, when given, is set explicitly with automatic
selection off: an external reference that fails would otherwise go unnoticed.
Without one, the counter's timebase settings are left as they are.  The
53230A keeps them in non-volatile memory through `*RST`, so each is read
first and written only when it differs.  The 53132A's `*RST` turns automatic
selection on: `configure()` reads the timebase before the reset, and a source
selected with automatic selection off is set again after it, as a
measurement's own is.

`command()` is each model's command (`hp_53132a`, `keysight_53230a`):
`identify`, `errors`, `status`, which prints the function, its gate time,
each input's settings, the time interval's arming and the timebase as the
counter has them, `configure FUNCTION`, which is `select()` then
`change_channel()` of each input with an option given, and counter_cli's
`read`, `--count` readings by `reading()`, each waited for `--timeout`, by
default the model's TIMEOUT_S and the gate time.  tic_setup sets the
counter up for a time interval at levels a scope measures.
"""

import argparse
import logging
import time
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from typing import Any, ClassVar, Generic, TypeVar

from ee_instruments import cli, common_cli, counter_cli
from ee_instruments.scpi import (
    BOOL,
    FLOAT,
    INFINITY,
    INT,
    Codec,
    Parameter,
    PresetInstrument,
    ScpiError,
    ScpiInstrument,
    keyword,
    on_off,
)
from ee_instruments.units import MS_PER_S, SI_EPILOG, arguments, check_range, si_number

logger = logging.getLogger(__name__)

# A parameter's value.
T = TypeVar("T")

# Longer than a 1 PPS period, so one pulse pair is always caught.
MEASUREMENT_TIMEOUT_S = 5.0
# The measurement timeouts there are: the 53230A's SYST:TIM range.
MIN_TIMEOUT_S = 0.01
MAX_TIMEOUT_S = 2000.0
# What NoExternalReference says.
NO_REFERENCE = "no valid external reference"
# The inputs: start, then stop.
CHANNELS = (1, 2)
# How far a level the counter has rounded to its 5 mV step is from the one
# sent, at most, at x1 attenuation.
LEVEL_TOLERANCE_V = 0.0025
# A level is sent to the millivolt.
LEVEL_DECIMALS = 3
# The function selected, as the counter names it.
FUNCTION_QUERY = ":FUNC?"
# The highest level magnitude, at x1 attenuation, on both models.
MAX_LEVEL_V = 5.125
# The input impedances the counters have.
FIFTY_OHM = 50.0
HIGH_IMPEDANCE_OHM = 1e6
IMPEDANCES_OHM = (FIFTY_OHM, HIGH_IMPEDANCE_OHM)


class Function(StrEnum):
    """What a counter measures, as `FUNC` names it.  Each model has some
    (its FUNCTIONS)."""

    FREQUENCY = "FREQ"
    # The first channel's frequency over the second's.
    FREQUENCY_RATIO = "FREQ:RAT"
    # The average over the gate.
    PERIOD = "PER"
    SINGLE_PERIOD = "SPER"
    TIME_INTERVAL = "TINT"
    PHASE = "PHAS"
    POSITIVE_WIDTH = "PWID"
    NEGATIVE_WIDTH = "NWID"
    POSITIVE_DUTY_CYCLE = "PDUT"
    NEGATIVE_DUTY_CYCLE = "NDUT"
    RISE_TIME = "RTIM"
    FALL_TIME = "FTIM"
    TOTALIZE = "TOT"


# The functions that have a gate time, and the subsystem that holds it.
GATED: Mapping[str, str] = {
    Function.FREQUENCY: "FREQ",
    Function.FREQUENCY_RATIO: "FREQ",
    Function.PERIOD: "FREQ",
    Function.TOTALIZE: "TOT",
}


class Slope(StrEnum):
    """The edge a channel triggers on, as SCPI spells it."""

    POSITIVE = "POS"
    NEGATIVE = "NEG"


class Reference(StrEnum):
    """The timebase: the internal oscillator or the external reference input."""

    INTERNAL = "INT"
    EXTERNAL = "EXT"


class Coupling(StrEnum):
    AC = "AC"
    DC = "DC"


class Attenuation(IntEnum):
    """An input's attenuation, which scales its level range and step: the
    53132A's INP:ATT, the 53230A's 5 V and 50 V ranges."""

    X1 = 1
    X10 = 10


@dataclass(frozen=True)
class Channel:
    """One input: trigger level in volts, input impedance in ohms,
    attenuation, the 100 kHz low-pass filter, and noise rejection (the most
    hysteresis, the least sensitivity).  Raises ValueError for an impedance
    or level neither model takes."""

    level_v: float
    slope: Slope
    coupling: Coupling
    impedance_ohm: float
    attenuation: Attenuation = Attenuation.X1
    low_pass: bool = False
    noise_rejection: bool = False

    def __post_init__(self) -> None:
        self.change()

    def change(self) -> "ChannelChange":
        """Every setting given, the level the one set."""
        return ChannelChange(
            level_v=self.level_v,
            auto_level=False,
            slope=self.slope,
            coupling=self.coupling,
            impedance_ohm=self.impedance_ohm,
            attenuation=self.attenuation,
            low_pass=self.low_pass,
            noise_rejection=self.noise_rejection,
        )


@dataclass(frozen=True, kw_only=True)
class ChannelChange:
    """The settings of one input to change, in Channel's terms, each None
    to leave it as the counter has it; `auto_level` has the counter pick the
    level itself, which a level given turns off.  Raises ValueError for an
    impedance neither model takes, a level beyond the attenuation given (or
    the most there is), or a level with `auto_level` on."""

    level_v: float | None = None
    auto_level: bool | None = None
    slope: Slope | None = None
    coupling: Coupling | None = None
    impedance_ohm: float | None = None
    attenuation: Attenuation | None = None
    low_pass: bool | None = None
    noise_rejection: bool | None = None

    def __post_init__(self) -> None:
        if self.impedance_ohm is not None and self.impedance_ohm not in IMPEDANCES_OHM:
            raise ValueError(
                f"impedance {self.impedance_ohm:g} ohm: not one of"
                f" {', '.join(f'{z:g}' for z in IMPEDANCES_OHM)}"
            )
        if self.level_v is None:
            return
        if self.auto_level:
            raise ValueError(f"level {self.level_v} V: not with auto level on")
        attenuation = max(Attenuation) if self.attenuation is None else self.attenuation
        if abs(self.level_v) > (limit := MAX_LEVEL_V * attenuation):
            raise ValueError(
                f"level {self.level_v} V: beyond +/-{limit} V"
                f" at x{attenuation} attenuation"
            )


@dataclass(frozen=True, kw_only=True)
class ChannelState:
    """One input as the counter has it, in Channel's terms; `auto_level` is
    on when the counter picks the level itself."""

    level_v: float
    auto_level: bool
    slope: Slope
    coupling: Coupling
    impedance_ohm: float
    attenuation: Attenuation
    low_pass: bool
    noise_rejection: bool


def describe(c: int, channel: ChannelState) -> str:
    """Input `c`'s settings on a line."""
    return (
        f"CH{c} {channel.level_v:.3f} V, {channel.impedance_ohm:g} ohm,"
        f" {channel.slope.name.lower()} edge, {channel.coupling} coupled,"
        f" x{channel.attenuation} attenuation,"
        f" low-pass {on_off(channel.low_pass).lower()},"
        f" noise rejection {on_off(channel.noise_rejection).lower()}"
    )


class ArmSource(StrEnum):
    """What starts a measurement: the counter at once, or an edge at its
    external arm input (the 53230A's Gate In/Out)."""

    IMMEDIATE = "IMM"
    EXTERNAL = "EXT"


@dataclass(frozen=True)
class Arm:
    """When a measurement starts; `slope` is the external arm edge."""

    source: ArmSource = ArmSource.IMMEDIATE
    slope: Slope = Slope.POSITIVE


@dataclass(frozen=True, kw_only=True)
class ArmState:
    """When a measurement starts, as the counter has it."""

    source: ArmSource
    slope: Slope


@dataclass(frozen=True)
class Measurement:
    """A time interval from `start` on channel 1 to `stop` on channel 2, on
    the `reference` timebase (None: as the counter has it), armed by `arm`;
    a reading not done within `timeout_s` is no measurement.  Raises
    ValueError for a timeout out of range."""

    start: Channel
    stop: Channel
    reference: Reference | None = None
    arm: Arm = Arm()
    timeout_s: float = MEASUREMENT_TIMEOUT_S

    def __post_init__(self) -> None:
        if not MIN_TIMEOUT_S <= self.timeout_s <= MAX_TIMEOUT_S:
            raise ValueError(
                f"timeout {self.timeout_s} s: not {MIN_TIMEOUT_S}-{MAX_TIMEOUT_S} s"
            )

    def channels(self) -> dict[int, Channel]:
        """Each input's settings, by channel number."""
        return dict(zip(CHANNELS, (self.start, self.stop), strict=True))


@dataclass(frozen=True)
class Target(Generic[T]):
    """A parameter and the value to give it."""

    parameter: Parameter[T]
    value: T

    def command(self) -> str:
        return self.parameter.command(self.value)


def attenuation_codec(per_x1: int) -> Codec[Attenuation]:
    """An attenuation as the number `per_x1` times it: the factor itself at
    1, the 53230A's range in volts at 5."""

    def format_(attenuation: Attenuation) -> str:
        return str(per_x1 * attenuation)

    def parse(answer: str) -> Attenuation:
        factor, rest = divmod(INT.parse(answer), per_x1)
        if rest:
            raise ValueError(f"not an attenuation: {answer!r}")
        return Attenuation(factor)

    return Codec(format_, parse)


REFERENCE = Parameter(header="ROSC:SOUR", codec=keyword(Reference))
# Automatic selection of the timebase: external when a signal is there.
REFERENCE_AUTO = Parameter(header="ROSC:SOUR:AUTO", codec=BOOL)


def input_parameter(c: int, node: str, codec: Codec[T]) -> Parameter[T]:
    """A setting of input `c`: `INP<c>:<node>`."""
    return Parameter(header=f"INP{c}:{node}", codec=codec)


def _impedance(c: int) -> Parameter[float]:
    return input_parameter(c, "IMP", FLOAT)


def _coupling(c: int) -> Parameter[Coupling]:
    return input_parameter(c, "COUP", keyword(Coupling))


def _low_pass(c: int) -> Parameter[bool]:
    return input_parameter(c, "FILT", BOOL)


# An input's options' values -> its settings.
SLOPE_CHOICES = cli.choices(Slope)
COUPLING_CHOICES = cli.choices(Coupling)
ATTENUATION_CHOICES = {str(int(member)): member for member in Attenuation}


def add_channel_options(
    verb: argparse.ArgumentParser, suffix: str, *, name: str
) -> None:
    """The options of the input called `name`, `--level-SUFFIX` and so on,
    each None when left out, which `channel_settings()` reads."""
    verb.add_argument(
        f"--level-{suffix}", type=si_number, metavar="V", help=f"{name}'s trigger level"
    )
    verb.add_argument(f"--slope-{suffix}", choices=list(SLOPE_CHOICES))
    verb.add_argument(f"--coupling-{suffix}", choices=list(COUPLING_CHOICES))
    verb.add_argument(
        f"--impedance-{suffix}", type=si_number, metavar="OHM", help="50 or 1M"
    )
    verb.add_argument(f"--attenuation-{suffix}", choices=list(ATTENUATION_CHOICES))


def channel_settings(args: argparse.Namespace, suffix: str) -> dict[str, Any]:
    """The settings `add_channel_options()`'s options give, by Channel's
    fields; one left out is not there."""
    options: dict[str, Mapping[str, Any] | None] = {
        "level_v": None,
        "slope": SLOPE_CHOICES,
        "coupling": COUPLING_CHOICES,
        "impedance_ohm": None,
        "attenuation": ATTENUATION_CHOICES,
    }
    settings = {}
    for field, choices in options.items():
        # The option has no unit in its name.
        name = field.removesuffix("_v").removesuffix("_ohm")
        value = getattr(args, f"{name}_{suffix}")
        if value is not None:
            settings[field] = value if choices is None else choices[value]
    return settings


def _listed(channels: tuple[int, ...]) -> str:
    """Channels as `FUNC` and the command line have them."""
    return ",".join(map(str, channels))


class NoExternalReference(ScpiError):
    """The counter found no valid signal at its external reference input."""


class WrongModel(ScpiError):
    """The instrument is not the model its driver is for."""


class TimeIntervalCounter(ScpiInstrument, ABC):
    """A counter measuring the time interval from channel 1 to channel 2."""

    # The resource's timeout until configure(): one default measurement.
    TIMEOUT_S: ClassVar[float] = MEASUREMENT_TIMEOUT_S
    # The model number, as *IDN? gives it.
    MODEL: ClassVar[str]
    # The functions select() takes, each with the channels it can measure,
    # the default first.
    FUNCTIONS: ClassVar[Mapping[Function, tuple[tuple[int, ...], ...]]]
    # A gate ended by the gate time, and that time: str.format with node, a
    # value of GATED; the times there are.
    GATE_BY_TIME: ClassVar[str]
    GATE_TIME: ClassVar[str]
    GATE_TIMES_S: ClassVar[tuple[float, float]]
    # The subsystem holding input c's level, slope and auto level, for
    # str.format with c.
    EVENT_HEADER: ClassVar[str]
    # What starts a measurement, and the external arm edge.
    ARM_SOURCE: ClassVar[Parameter[ArmSource]]
    ARM_SLOPE: ClassVar[Parameter[Slope]]
    # The timebase settings are kept in non-volatile memory, so each is
    # written only when it differs.
    NONVOLATILE_REFERENCE: ClassVar[bool] = False

    def prepare(self) -> list[str]:
        """Commands that stop the counter and reset it."""
        return ["ABOR", "*RST", "*CLS"]

    @abstractmethod
    def function_commands(self, measurement: Measurement) -> list[str]:
        """The measurement function, first: setting it may reset the inputs."""

    @abstractmethod
    def prepare_commands(self) -> list[str]:
        """What stops the counter, makes READ? take one reading, and undoes
        what a function selected before left in the inputs."""

    def _gate_time(self, node: str) -> Parameter[float]:
        return Parameter(header=self.GATE_TIME.format(node=node), codec=FLOAT)

    def select_commands(
        self,
        function: Function,
        *,
        channels: tuple[int, ...] | None = None,
        gate_time_s: float | None = None,
    ) -> list[str]:
        """The function on `channels` (None for the first it can measure),
        then its gate time, None to leave it and what ends the gate.  Raises
        ValueError for a function, channels or gate time the model lacks."""
        if function not in self.FUNCTIONS:
            raise ValueError(f"{self.MODEL}: no function {function.name}")
        possible = self.FUNCTIONS[function]
        if channels is None:
            channels = possible[0]
        elif channels not in possible:
            raise ValueError(
                f"{function.name}: channels {_listed(channels)}: not one of"
                f" {' '.join(map(_listed, possible))}"
            )
        commands = [f':FUNC "{function} {_listed(channels)}"']
        if gate_time_s is not None:
            if function not in GATED:
                raise ValueError(f"{function.name}: no gate time")
            check_range("gate time", gate_time_s, self.GATE_TIMES_S, unit="s")
            node = GATED[function]
            commands += [
                self.GATE_BY_TIME.format(node=node),
                self._gate_time(node).command(gate_time_s),
            ]
        return commands

    def select(
        self,
        function: Function,
        *,
        channels: tuple[int, ...] | None = None,
        gate_time_s: float | None = None,
    ) -> None:
        """Stop the counter and send `select_commands()`, with no reset; one
        READ? then takes one reading.  A function's own effect on the
        inputs is the counter's."""
        commands = self.select_commands(
            function, channels=channels, gate_time_s=gate_time_s
        )
        self._check_model()
        self.set(*self.prepare_commands(), *commands)

    def gate_time_s(self) -> float | None:
        """The gate time of the function selected, None if it has none;
        INFINITY or more for a totalize without end."""
        node = GATED.get(self.function().split(" ")[0])
        return None if node is None else self.get(self._gate_time(node))

    def resource_timeout_s(self, timeout_s: float) -> float:
        """How long the resource waits for a reading, given the measurement
        timeout."""
        return timeout_s

    def reference_targets(self, reference: Reference) -> list[Target[Any]]:
        """The timebase source, with automatic selection off.  The source
        first: selecting one turns automatic selection off, while turning it
        off first goes to the source last selected, which a 53132A without
        an external reference answers with an error."""
        return [Target(REFERENCE, reference), Target(REFERENCE_AUTO, False)]

    @abstractmethod
    def attenuation_parameter(self, c: int) -> Parameter[Attenuation]:
        """Input `c`'s attenuation or range."""

    @abstractmethod
    def noise_rejection_parameter(self, c: int) -> Parameter[bool]:
        """Input `c`'s noise rejection or hysteresis."""

    def _event(self, c: int, node: str, codec: Codec[T]) -> Parameter[T]:
        """A setting of input `c`'s trigger event."""
        return Parameter(header=f"{self.EVENT_HEADER.format(c=c)}:{node}", codec=codec)

    def _level(self, c: int) -> Parameter[float]:
        return self._event(c, "LEV", FLOAT)

    def _auto_level(self, c: int) -> Parameter[bool]:
        return self._event(c, "LEV:AUTO", BOOL)

    def _slope(self, c: int) -> Parameter[Slope]:
        return self._event(c, "SLOP", keyword(Slope))

    def input_commands(self, c: int) -> list[str]:
        """Input `c`'s settings of this model alone, before its attenuation."""
        return []

    def channel_commands(self, c: int, channel: Channel) -> list[str]:
        """Every setting of input `c`."""
        return self.change_commands(c, channel.change())

    def change_commands(self, c: int, change: ChannelChange) -> list[str]:
        """The settings of input `c` that `change` gives: the level last,
        once nothing else that bounds it can change."""
        commands = []
        if change.impedance_ohm is not None:
            commands.append(_impedance(c).command(change.impedance_ohm))
        if change.coupling is not None:
            commands.append(_coupling(c).command(change.coupling))
        if change.attenuation is not None:
            commands += self.input_commands(c)
            attenuation = self.attenuation_parameter(c)
            commands.append(attenuation.command(change.attenuation))
        if change.low_pass is not None:
            commands.append(_low_pass(c).command(change.low_pass))
        if change.noise_rejection is not None:
            noise_rejection = self.noise_rejection_parameter(c)
            commands.append(noise_rejection.command(change.noise_rejection))
        auto_level = False if change.level_v is not None else change.auto_level
        if auto_level is not None:
            commands.append(self._auto_level(c).command(auto_level))
        if change.slope is not None:
            commands.append(self._slope(c).command(change.slope))
        if change.level_v is not None:
            level_v = round(change.level_v, LEVEL_DECIMALS)
            commands.append(self._level(c).command(level_v))
        return commands

    @abstractmethod
    def trigger_commands(self, arm: Arm) -> list[str]:
        """Arming and counts, after the inputs."""

    def commands(self, measurement: Measurement) -> list[str]:
        """Every setting of the measurement but its timebase."""
        return [
            *self.function_commands(measurement),
            *(
                command
                for c, channel in measurement.channels().items()
                for command in self.channel_commands(c, channel)
            ),
            *self.trigger_commands(measurement.arm),
        ]

    def configure(self, measurement: Measurement) -> None:
        """Reset and set, then set the timebase: the measurement's if
        given, else the one a reset would change (`_kept_reference()`).
        Raises WrongModel for another model, ScpiError on a refusal,
        NoExternalReference if the external reference is not valid.  The
        resource then waits as long as a measurement can take."""
        self._check_model()
        reference = measurement.reference
        if reference is None:
            reference = self._kept_reference()
        commands = self.commands(measurement)
        for command in self.prepare():
            self.write(command)
        self.wait()
        self.set(*commands)
        self._resource().timeout = (
            self.resource_timeout_s(measurement.timeout_s) * MS_PER_S
        )
        if reference is not None:
            self._set_reference(reference)

    def _kept_reference(self) -> Reference | None:
        """The timebase source a reset would take from the counter, to set
        again after it: the source selected with automatic selection off,
        where the settings are not kept through `*RST`, which turns the
        selection on.  None where the reset changes nothing."""
        if self.NONVOLATILE_REFERENCE or self.reference_auto():
            return None
        return self.reference()

    def set_reference(self, reference: Reference) -> None:
        """Set the timebase alone, with no abort or reset, read it back
        (SettingsMismatch if it is otherwise), then check an external
        reference; raises as configure() does.  After
        NoExternalReference the counter is still on the external timebase,
        and measures nothing until a signal is there."""
        self._check_model()
        self._set_reference(reference)

    def _set_reference(self, reference: Reference) -> None:
        targets = self.reference_targets(reference)
        if self.NONVOLATILE_REFERENCE:
            # Read to spare the non-volatile memory a write, not to verify
            # one.
            for target in targets:
                # Under automatic selection the source read is the counter's
                # choice, and turning the selection off goes back to the
                # source last set: so the source is then written whatever it
                # reads.
                source = target.parameter is REFERENCE
                chosen = source and self.reference_auto()
                if chosen or self.get(target.parameter) != target.value:
                    self._set_timebase(reference, source, target.command())
        else:
            self._set_timebase(
                reference, True, *(target.command() for target in targets)
            )
        # Set once, and every reading after depends on it: so read back.
        for target in targets:
            self.expect(target.parameter, target.value)
        if reference is Reference.EXTERNAL:
            self.check_reference()

    def _set_timebase(self, reference: Reference, source: bool, *commands: str) -> None:
        """Set timebase settings.  A refusal is NoExternalReference when
        the commands select the external `source`: a 53132A refuses it
        when no signal is there (+2009), and stays on it.  Any other
        refusal is the ScpiError it is."""
        try:
            self.set(*commands)
        except ScpiError as error:
            if source and reference is Reference.EXTERNAL:
                raise NoExternalReference(
                    f"{self.resource_name}: {NO_REFERENCE}", error.errors
                ) from error
            raise

    def reference(self) -> Reference:
        """The timebase in use."""
        return self.get(REFERENCE)

    def reference_auto(self) -> bool:
        """Whether the counter selects its timebase itself."""
        return self.get(REFERENCE_AUTO)

    def check_reference(self) -> None:
        """Check, once, for a valid signal at the external reference input,
        which must be selected; raises NoExternalReference if there is none."""
        self.write("ROSC:EXT:CHEC ONCE")
        self.wait()
        self.check_errors(NO_REFERENCE, raises=NoExternalReference)

    def set_channel(self, c: int, channel: Channel) -> None:
        """Set input `c` alone: no abort or reset, so the rest of a running
        measurement stays as it is.  Raises as configure() does."""
        self._check_channel(c)
        self._check_model()
        self.set(*self.channel_commands(c, channel))

    def change_channel(self, c: int, change: ChannelChange) -> None:
        """Set what `change` gives of input `c`, and nothing else, as
        `set_channel()`."""
        self._check_channel(c)
        self._check_model()
        self.set(*self.change_commands(c, change))

    def impedance_ohm(self, c: int) -> float:
        """Input `c`'s impedance as the counter has it.  Raises WrongModel
        for another model."""
        self._check_channel(c)
        self._check_model()
        return self.get(_impedance(c))

    def channel_state(self, c: int) -> ChannelState:
        """Input `c` as the counter has it.  Raises WrongModel for another
        model, ValueError for an answer Channel has no value for (an
        attenuation of neither x1 nor x10, a 53132A's medium sensitivity)."""
        self._check_channel(c)
        self._check_model()
        return ChannelState(
            impedance_ohm=self.get(_impedance(c)),
            coupling=self.get(_coupling(c)),
            attenuation=self.get(self.attenuation_parameter(c)),
            low_pass=self.get(_low_pass(c)),
            noise_rejection=self.get(self.noise_rejection_parameter(c)),
            auto_level=self.get(self._auto_level(c)),
            slope=self.get(self._slope(c)),
            level_v=self.get(self._level(c)),
        )

    def arm(self) -> ArmState:
        """What starts a measurement, as the counter has it."""
        return ArmState(
            source=self.get(self.ARM_SOURCE), slope=self.get(self.ARM_SLOPE)
        )

    def function(self) -> str:
        """The measurement function as the counter names it, unquoted; it
        starts with a Function's value for one of them."""
        return self.query(FUNCTION_QUERY).strip('"')

    def _check_channel(self, c: int) -> None:
        if c not in CHANNELS:
            raise ValueError(f"channel {c}: not one of {CHANNELS}")

    def _check_model(self) -> None:
        if self.MODEL not in (identity := self.identity()):
            raise WrongModel(f"{self.resource_name}: not a {self.MODEL}", [identity])
        self._identified(identity)

    def _identified(self, identity: str) -> None:
        """What the model takes from its *IDN? answer, before any command
        is built or answer parsed."""

    def read_ti(self, *, timeout_s: float | None = None) -> float | None:
        """One time interval in seconds, as `reading()`."""
        return self.reading(timeout_s=timeout_s)

    def read_query(self) -> str:
        """The query that takes one reading of the function selected."""
        return "READ?"

    def reading(self, *, timeout_s: float | None = None) -> float | None:
        """One reading, in the function's units, by read_query(); None for no
        measurement in time.  `timeout_s` is the resource's for it, None as
        it is (TIMEOUT_S, or the one configure() set).

        It does not check for a lost external reference."""
        query = self.read_query()
        started = time.monotonic()
        try:
            with self._timeout(timeout_s):
                value = float(self.query(query))
        except TimeoutError:
            self.recover()
            # A gateway can stay busy well past the timeout; the time
            # explains the gap in a log.
            logger.warning(
                "%s: no measurement in time; recovered after %.1f s",
                self.resource_name,
                time.monotonic() - started,
            )
            return None
        if value >= INFINITY:
            logger.warning("%s: no measurement", self.resource_name)
            # The counter queues an error for it (53230A: +321 measurement
            # timeout), which a later set() would take for a refusal.
            self.clear_errors()
            return None
        return value

    def stop(self) -> None:
        """Abort a measurement in progress."""
        self.write("ABOR")

    def recover(self) -> None:
        """After a query timed out: abort, and drop any late reply."""
        self.settle()
        self.flush()
        self.stop()
        # A timed-out query leaves an error (e.g. -410 query interrupted).
        self.clear_errors()


def _status(counter: TimeIntervalCounter, args: argparse.Namespace) -> None:
    print(f"function: {counter.function()}")
    if (gate_time_s := counter.gate_time_s()) is not None:
        print(f"gate time: {gate_time_s:g} s")
    for c in CHANNELS:
        state = counter.channel_state(c)
        print(f"{describe(c, state)}, auto level {on_off(state.auto_level).lower()}")
    arm = counter.arm()
    print(
        f"time interval arm: {arm.source.name.lower()}, {arm.slope.name.lower()} edge"
    )
    auto = on_off(counter.reference_auto()).lower()
    print(f"timebase: {counter.reference().name.lower()}, automatic selection {auto}")


# The on or off options of an input, `--auto-level-1` and so on, by
# ChannelChange's fields, and what each is.
ON_OFF_OPTIONS = {
    "auto_level": "the counter picks the level",
    "low_pass": "the 100 kHz low-pass filter",
    "noise_rejection": "the most hysteresis",
}


def _configure(counter: TimeIntervalCounter, args: argparse.Namespace) -> None:
    changes = {}
    for c in CHANNELS:
        settings = channel_settings(args, str(c))
        for field in ON_OFF_OPTIONS:
            if (state := getattr(args, f"{field}_{c}")) is not None:
                settings[field] = cli.ON_OFF[state]
        if settings:
            changes[c] = ChannelChange(**settings)
    counter.select(
        function_choices(type(counter))[args.function],
        channels=args.channels,
        gate_time_s=args.gate_time,
    )
    # After the function, which may set the inputs.
    for c, change in changes.items():
        counter.change_channel(c, change)


def _read(counter: TimeIntervalCounter, args: argparse.Namespace) -> None:
    timeout_s = args.timeout
    if timeout_s is None:
        gate_time_s = counter.gate_time_s()
        if gate_time_s is not None and gate_time_s < INFINITY:
            timeout_s = counter.TIMEOUT_S + gate_time_s
    for _ in range(args.count):
        counter_cli.print_reading(counter.reading(timeout_s=timeout_s))


def function_choices(model: type[TimeIntervalCounter]) -> dict[str, Function]:
    """The model's functions by their names on the command line."""
    return {
        function.name.lower().replace("_", "-"): function
        for function in model.FUNCTIONS
    }


def _channels(text: str) -> tuple[int, ...]:
    """An argparse type: `1`, or `1,2`."""
    return tuple(int(c) for c in text.split(","))


def _add_configure(
    verbs: "argparse._SubParsersAction[argparse.ArgumentParser]",
    model: type[TimeIntervalCounter],
) -> None:
    verb = verbs.add_parser(
        "configure",
        help="select a function, and set its channels, its gate time and the"
        " inputs; an option left out leaves its setting as it is",
        epilog=SI_EPILOG,
    )
    verb.add_argument("function", choices=function_choices(model))
    verb.add_argument(
        "--channels",
        type=_channels,
        metavar="C[,C]",
        help="what it measures, for two from the first to the second, or the"
        " first over the second (default 1, or 1,2)",
    )
    verb.add_argument(
        "--gate-time",
        type=si_number,
        metavar="S",
        help="of frequency, frequency-ratio, period and totalize",
    )
    for c in CHANNELS:
        add_channel_options(verb, str(c), name=f"channel {c}")
        for field, what in ON_OFF_OPTIONS.items():
            option = f"--{field.replace('_', '-')}-{c}"
            verb.add_argument(option, choices=cli.ON_OFF, help=what)
    verb.set_defaults(act=_configure)


def command(
    model: type[TimeIntervalCounter], *, section: str, argv: list[str] | None
) -> int:
    """A time-interval counter's command, for its model's `main`: the
    counter at `--resource`, by default the settings' table `section`."""
    parser = argparse.ArgumentParser(
        description=f"A {model.MODEL} counter, by SCPI.  tic_setup sets it up"
        " for a time interval at levels a scope measures.",
        epilog=SI_EPILOG,
    )
    cli.add_config_argument(parser)
    cli.add_resource_argument(parser, "--resource", section=section)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    common_cli.add_verbs(
        verbs,
        preset_help=(
            common_cli.PRESET_HELP if issubclass(model, PresetInstrument) else None
        ),
    )
    verb = verbs.add_parser(
        "status",
        help="print the function, its gate time, each input's settings, the time"
        " interval's arming and the timebase, read back",
    )
    verb.set_defaults(act=_status)
    _add_configure(verbs, model)
    verb = counter_cli.add_read(
        verbs,
        summary="take readings by READ?, one a line; none for no measurement",
        timeout_help=f"for each reading (default {model.TIMEOUT_S:g} and the gate"
        " time)",
    )
    verb.set_defaults(act=_read)
    args = parser.parse_args(arguments(argv))
    resource = cli.resource(args.resource, args, section=section)
    with model.at(resource) as counter:
        args.act(counter, args)
    return 0
