"""The DCA75's test results, decoded from its frames: a class of part, how
its leads lie, and what was measured.

`decode()` takes the frame that answers a read of the result, of 64 bytes:
the device class is byte 2 and its structure follows, packed, with 32-bit
little-endian floats.  The layout is firmware 0029's, by the structures of
Peak's PC software V1.1.25.147 (`unResultDevice`); firmware 0014's differs,
and peak_dca75 refuses it.

Each class of part is a dataclass: `config`, the red, green and blue leads'
terminals and the polarity; `flags`; and a field for each quantity, in the
unit its name ends in.  Peak's software leaves out most quantities that are
0, for not measured; they are kept here.  `description()` names the part,
`quantities()` gives each quantity's label, value and unit, and `report()`
is both as lines of text.

A frame ends before the last float of a second diode, `it`, does, so that
one is None.

# Testing

.. include:: ../../docs/testing/peak_dca75_results.md
   :start-line: 2
"""

import dataclasses
import struct
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from enum import IntEnum, IntFlag
from typing import Any, NamedTuple, TypeVar

FRAME_BYTES = 64
# Offsets in a frame: the device class, then its structure.
_CLASS = 2
_BODY = 3


class DeviceClass(IntEnum):
    """Peak's CLASS: what the test found."""

    NONE = 0
    BJT = 1
    MOSFET = 2
    IGBT = 3
    SCR = 4
    TRIAC = 5
    DIODE = 6
    SHORT = 7
    JFET = 8
    REGULATOR = 9
    LOW_BATTERY = 10
    USB_VOLTAGE_FAIL = 11


class Leads(NamedTuple):
    """The terminal each lead is on."""

    red: str
    green: str
    blue: str

    def __str__(self) -> str:
        return f"red {self.red}, green {self.green}, blue {self.blue}"


class Config(IntEnum):
    """Peak's CONFIG: which terminal the red, green and blue leads are on,
    in that order, and the polarity.  1 is main terminal 1 (emitter, source,
    cathode), 2 main terminal 2 (collector, drain, anode), G the base or
    gate.  The P ones are PNP and P-channel parts."""

    N_12G = 1
    N_1G2 = 2
    N_21G = 3
    N_G12 = 4
    N_2G1 = 5
    N_G21 = 6
    P_12G = 7
    P_1G2 = 8
    P_21G = 9
    P_G12 = 10
    P_2G1 = 11
    P_G21 = 12

    @property
    def is_p(self) -> bool:
        return self >= Config.P_12G

    @property
    def as_n(self) -> "Config":
        """The same leads, of the N polarity."""
        return Config(self - Config.P_12G + Config.N_12G) if self.is_p else self

    def leads(self, *, one: str, two: str, gate: str) -> Leads:
        """Each lead's terminal, by what the part calls the three."""
        names = {"1": one, "2": two, "G": gate}
        return Leads(*(names[terminal] for terminal in self.name[2:]))


class BjtFlag(IntFlag):
    VALID = 1
    DIGITAL = 2
    PROTECTION_DIODE = 4
    DARLINGTON = 8
    NPN = 16
    GERMANIUM = 32
    SILICON = 64


class FetFlag(IntFlag):
    """A MOSFET's or an IGBT's."""

    VALID = 1
    N_CHANNEL = 2
    DEPLETION = 4
    BODY_DIODE = 8
    GATE_PROTECTION = 16


class JfetFlag(IntFlag):
    VALID = 1
    # Drain and source told apart by nothing.
    SYMMETRICAL = 2
    N_CHANNEL = 4
    NORMALLY_OFF = 8


class ValidFlag(IntFlag):
    """An SCR's, a triac's or a regulator's."""

    VALID = 1


class ShortedLead(IntFlag):
    RED = 1
    GREEN = 2
    BLUE = 4


class DiodeType(IntEnum):
    NONE = 0
    JUNCTION = 1
    LED = 2
    # One of a two-lead bicolor LED.
    DUAL_LED = 3
    ZENER = 4
    OTHER = 5


# A diode pattern's bits are the junctions found, from bit 0: the configs
# N_12G to N_G21 of a diode, its cathode terminal 1 and its anode the gate.
# The patterns of two, by how the two share their leads.
COMMON_CATHODE = frozenset({3, 12, 48})
COMMON_ANODE = frozenset({5, 18, 40})
SERIES = frozenset({6, 9, 17, 24, 34, 36})
ANTIPARALLEL = frozenset({10, 20, 33})


class Quantity(NamedTuple):
    """One measured value.  `value` is None for one the frame cuts off."""

    label: str
    value: float | None
    unit: str

    def __str__(self) -> str:
        if self.value is None:
            return f"{self.label} not in the frame"
        return f"{self.label} {self.value:.4g} {self.unit}".rstrip()


def _float(label: str, unit: str = "") -> Any:
    """A field read from the frame: 32-bit floats, in the order of the
    dataclass's fields."""
    return dataclasses.field(metadata={"label": label, "unit": unit})


def _labeled(part: Any) -> Iterator[dataclasses.Field[Any]]:
    """A result dataclass's `_float()` fields, in order."""
    return (field for field in dataclasses.fields(part) if "label" in field.metadata)


class _Result:
    """What every result has."""

    def description(self) -> str:
        """The part in a line."""
        raise NotImplementedError

    def quantities(self) -> tuple[Quantity, ...]:
        """What was measured, in the frame's order."""
        return tuple(
            Quantity(
                field.metadata["label"],
                getattr(self, field.name),
                field.metadata["unit"],
            )
            for field in _labeled(self)
        )

    def report(self) -> list[str]:
        """The description and each quantity, a line each."""
        return [
            self.description(),
            *(f"  {quantity}" for quantity in self.quantities()),
        ]


@dataclass(frozen=True, kw_only=True)
class NoPart(_Result):
    """No part found, or no test made."""

    # NONE, LOW_BATTERY or USB_VOLTAGE_FAIL.
    device_class: DeviceClass

    def description(self) -> str:
        return {
            DeviceClass.NONE: "no component detected",
            DeviceClass.LOW_BATTERY: "no test: the battery is low",
            DeviceClass.USB_VOLTAGE_FAIL: "no test: the USB voltage failed",
        }[self.device_class]


@dataclass(frozen=True, kw_only=True)
class Shorted(_Result):
    leads: ShortedLead

    def description(self) -> str:
        names = [
            lead.name.lower()
            for lead in ShortedLead
            if lead in self.leads and lead.name
        ]
        return f"{' and '.join(names)} leads shorted" if names else "leads shorted"


def _with(extras: list[str]) -> str:
    return f", with {' and '.join(extras)}" if extras else ""


@dataclass(frozen=True, kw_only=True)
class _BaseDriven(_Result):
    """What a transistor and a digital transistor share."""

    config: Config
    flags: BjtFlag

    def _kind(self) -> str:
        raise NotImplementedError

    def description(self) -> str:
        extras = ["protection diode"] if BjtFlag.PROTECTION_DIODE in self.flags else []
        polarity = "PNP" if self.config.is_p else "NPN"
        leads = self.config.leads(one="E", two="C", gate="B")
        return f"{polarity} {self._kind()}{_with(extras)}: {leads}"


@dataclass(frozen=True, kw_only=True)
class Bjt(_BaseDriven):
    """A bipolar transistor or a Darlington."""

    leak_ma: float = _float("IC leakage", "mA")
    # VBE at the base currents ib_5_ma and ib_1_ma, near 5 and 1 mA.
    vbe_5_v: float = _float("VBE at the higher IB", "V")
    vbe_1_v: float = _float("VBE at the lower IB", "V")
    ib_5_ma: float = _float("IB, higher", "mA")
    ib_1_ma: float = _float("IB, lower", "mA")
    hfe: float = _float("hFE")
    ic_ma: float = _float("IC of hFE", "mA")
    vce_sat_v: float = _float("VCE(sat)", "V")
    ic_sat_ma: float = _float("IC of VCE(sat)", "mA")
    ib_sat_ma: float = _float("IB of VCE(sat)", "mA")
    # Across base and emitter; 0 for none found.
    shunt_ohm: float = _float("base-emitter shunt", "ohm")
    input_ohm: float = _float("base input resistance", "ohm")
    # Peak's RBRange, the index of a gate resistor (peak_dca75.GateResistor).
    rb_range: int

    def _kind(self) -> str:
        if BjtFlag.DARLINGTON in self.flags:
            return "Darlington transistor"
        if BjtFlag.GERMANIUM in self.flags:
            return "germanium transistor"
        if BjtFlag.SILICON in self.flags:
            return "silicon transistor"
        return "transistor"


@dataclass(frozen=True, kw_only=True)
class DigitalBjt(_BaseDriven):
    """A transistor with its bias resistors built in."""

    leak_ma: float = _float("IC leakage", "mA")
    vi_on_v: float = _float("VI(on)", "V")
    vi_off_v: float = _float("VI(off)", "V")
    ic_on_ma: float = _float("IC of VI(on)", "mA")
    ic_off_ma: float = _float("IC of VI(off)", "mA")
    hfe: float = _float("hFE")
    ic_ma: float = _float("IC of hFE", "mA")
    vce_sat_v: float = _float("VCE(sat)", "V")
    ic_sat_ma: float = _float("IC of VCE(sat)", "mA")
    ib_sat_ma: float = _float("IB of VCE(sat)", "mA")
    shunt_ohm: float = _float("base-emitter shunt", "ohm")
    input_ohm: float = _float("base input resistance", "ohm")
    # As Bjt's.
    rb_range: int

    def _kind(self) -> str:
        return "digital transistor"


@dataclass(frozen=True, kw_only=True)
class _GateDriven(_Result):
    """What a MOSFET and an IGBT share."""

    config: Config
    flags: FetFlag

    def _named(self, kind: str, *, one: str, two: str) -> str:
        channel = "P" if self.config.is_p else "N"
        mode = "depletion" if FetFlag.DEPLETION in self.flags else "enhancement"
        extras = [
            name
            for flag, name in (
                (FetFlag.BODY_DIODE, "body diode"),
                (FetFlag.GATE_PROTECTION, "gate protection"),
            )
            if flag in self.flags
        ]
        leads = self.config.leads(one=one, two=two, gate="G")
        return f"{channel}-channel {mode} mode {kind}{_with(extras)}: {leads}"


@dataclass(frozen=True, kw_only=True)
class Mosfet(_GateDriven):
    vgs_on_v: float = _float("VGS(on)", "V")
    id_on_ma: float = _float("ID of VGS(on)", "mA")
    ig_on_ma: float = _float("IG of VGS(on)", "mA")
    # gm is from id_on_2_ma to id_on_ma.
    id_on_2_ma: float = _float("ID, other end of gm", "mA")
    vgs_off_v: float = _float("VGS(off)", "V")
    id_off_ma: float = _float("ID of VGS(off)", "mA")
    gm_ms: float = _float("gm", "mA/V")
    vds_sat_v: float = _float("VDS(sat)", "V")
    id_sat_ma: float = _float("ID of VDS(sat)", "mA")
    vgs_sat_v: float = _float("VGS of VDS(sat)", "V")
    rds_on_ohm: float = _float("RDS(on)", "ohm")
    vsd_v: float = _float("body diode VF", "V")

    def description(self) -> str:
        return self._named("MOSFET", one="S", two="D")


@dataclass(frozen=True, kw_only=True)
class Igbt(_GateDriven):
    vge_on_v: float = _float("VGE(on)", "V")
    ic_on_ma: float = _float("IC of VGE(on)", "mA")
    ig_on_ma: float = _float("IG of VGE(on)", "mA")
    # gfe is from ic_on_2_ma to ic_on_ma.
    ic_on_2_ma: float = _float("IC, other end of gfe", "mA")
    vge_off_v: float = _float("VGE(off)", "V")
    ic_off_ma: float = _float("IC of VGE(off)", "mA")
    gfe_ms: float = _float("gfe", "mA/V")
    vce_sat_v: float = _float("VCE(sat)", "V")
    ic_sat_ma: float = _float("IC of VCE(sat)", "mA")
    vge_sat_v: float = _float("VGE of VCE(sat)", "V")
    rce_on_ohm: float = _float("RCE(on)", "ohm")
    vec_v: float = _float("body diode VF", "V")

    def description(self) -> str:
        return self._named("IGBT", one="E", two="C")


@dataclass(frozen=True, kw_only=True)
class Jfet(_Result):
    config: Config
    flags: JfetFlag
    vgs_off_v: float = _float("VGS(off)", "V")
    id_off_ma: float = _float("ID of VGS(off)", "mA")
    vgs_on_v: float = _float("VGS(on)", "V")
    id_on_ma: float = _float("ID of VGS(on)", "mA")
    # gfs is from id_on_2_ma to id_on_ma.
    id_on_2_ma: float = _float("ID, other end of gfs", "mA")
    gfs_ms: float = _float("gfs", "mA/V")
    # IDSS where vgs_zero_v is 0.
    id_zero_ma: float = _float("ID near VGS 0", "mA")
    vgs_zero_v: float = _float("VGS of that ID", "V")
    vds_zero_v: float = _float("VDS of that ID", "V")
    vgs_sat_v: float = _float("VGS(sat)", "V")
    ig_sat_ma: float = _float("IG of VGS(sat)", "mA")
    rds_on_ohm: float = _float("RDS(on)", "ohm")
    id_rds_ma: float = _float("ID of RDS(on)", "mA")

    def description(self) -> str:
        channel = "P" if self.config.is_p else "N"
        off = " normally off" if JfetFlag.NORMALLY_OFF in self.flags else ""
        if JfetFlag.SYMMETRICAL in self.flags:
            leads = self.config.leads(one="S/D", two="S/D", gate="G")
            alike = ", source and drain alike"
        else:
            leads = self.config.leads(one="S", two="D", gate="G")
            alike = ""
        return f"{channel}-channel{off} JFET{alike}: {leads}"


@dataclass(frozen=True, kw_only=True)
class Scr(_Result):
    config: Config
    flags: ValidFlag
    leak_ma: float = _float("IA leakage", "mA")
    leak_v: float = _float("VAK of the leakage", "V")
    igt_ma: float = _float("IGT", "mA")
    vgt_v: float = _float("VGT", "V")
    latch_ma: float = _float("IA to latch", "mA")
    latch_gate_ma: float = _float("IG to latch", "mA")
    hold_ma: float = _float("IA to hold", "mA")
    on_ma: float = _float("IA of VAK(on)", "mA")
    vak_on_v: float = _float("VAK(on)", "V")
    vgk_on_v: float = _float("VGK(on)", "V")

    def description(self) -> str:
        return f"SCR: {self.config.leads(one='K', two='A', gate='G')}"


@dataclass(frozen=True, kw_only=True)
class Triac(_Result):
    config: Config
    flags: ValidFlag
    leak_ma: float = _float("leakage", "mA")
    v12_hold_v: float = _float("MT1-MT2 voltage holding", "V")
    v1g_hold_v: float = _float("MT1-gate voltage holding", "V")
    v2g_hold_v: float = _float("MT2-gate voltage holding", "V")

    def description(self) -> str:
        return f"triac: {self.config.leads(one='MT1', two='MT2', gate='G')}"


@dataclass(frozen=True, kw_only=True)
class Regulator(_Result):
    """A three-terminal voltage regulator: a positive one has a P config."""

    config: Config
    flags: ValidFlag
    vout_v: float = _float("VOUT", "V")
    out_ma: float = _float("IOUT", "mA")
    quiescent_ma: float = _float("IQ", "mA")
    dropout_v: float = _float("dropout", "V")
    vout_change_v: float = _float("VOUT change", "V")

    def description(self) -> str:
        leads = self.config.leads(one="in", two="ground", gate="out")
        polarity = "positive" if self.config.is_p else "negative"
        return f"{polarity} voltage regulator: {leads}"


@dataclass(frozen=True, kw_only=True)
class Diode(_Result):
    """One junction of a Diodes.  Its config's leads are the cathode
    terminal 1, the anode the gate, and terminal 2 open."""

    type: DiodeType
    config: Config
    vf_v: float = _float("VF", "V")
    if_ma: float = _float("IF", "mA")
    # A Zener diode's voltage and current.
    vr_v: float = _float("VR", "V")
    ir_ma: float = _float("IR", "mA")
    # Peak's Rp, Vrp and It, which its software does not show.
    rp: float = _float("Rp")
    vrp: float = _float("Vrp")
    it: float | None = _float("It")

    def description(self) -> str:
        kind = {
            DiodeType.NONE: "no diode",
            DiodeType.JUNCTION: "diode junction",
            DiodeType.LED: "LED",
            DiodeType.DUAL_LED: "LED",
            DiodeType.ZENER: "Zener diode",
            DiodeType.OTHER: "diode",
        }[self.type]
        return f"{kind}: {self.config.leads(one='K', two='open', gate='A')}"


@dataclass(frozen=True, kw_only=True)
class Diodes(_Result):
    """One or two diodes."""

    # Junctions found: 0, and more than 2, are a detection error.
    number: int
    # Bits by junction: see COMMON_CATHODE.
    pattern: int
    # The first two found at most, those of a config.
    diodes: tuple[Diode, ...]

    def description(self) -> str:
        if len(self.diodes) != self.number or not self.diodes:
            return f"diode detection error: {self.number} found"
        if len(self.diodes) == 1:
            return self.diodes[0].description()
        types = {diode.type for diode in self.diodes}
        if types == {DiodeType.LED}:
            kind = "bicolor LED, 3 leads"
        elif types == {DiodeType.DUAL_LED}:
            kind = "bicolor LED, 2 leads"
        else:
            kind = "2 diode junctions"
        for patterns, name in (
            (COMMON_CATHODE, "common cathode"),
            (COMMON_ANODE, "common anode"),
            (SERIES, "in series"),
            (ANTIPARALLEL, "antiparallel"),
        ):
            if self.pattern in patterns:
                return f"{kind}, {name}"
        return f"{kind}, pattern {self.pattern}"

    def quantities(self) -> tuple[Quantity, ...]:
        """A single diode's; two have each their own."""
        return self.diodes[0].quantities() if len(self.diodes) == 1 else ()

    def report(self) -> list[str]:
        if len(self.diodes) == 1:
            return super().report()
        return [
            self.description(),
            *(f"  {line}" for diode in self.diodes for line in diode.report()),
        ]


Result = (
    NoPart
    | Shorted
    | Bjt
    | DigitalBjt
    | Mosfet
    | Igbt
    | Jfet
    | Scr
    | Triac
    | Regulator
    | Diodes
)

_R = TypeVar("_R", bound=_Result)
_FLOAT_BYTES = struct.calcsize("<f")
# A config and the flags, before a structure's floats.
_HEAD_BYTES = 2
# Diodes: the number, the pattern, then the junctions, each a type and a
# config before its floats.
_DIODES_HEAD_BYTES = 2
_DIODES_IN_FRAME = 2


def _floats(part: type[_Result], frame: bytes, offset: int) -> dict[str, float | None]:
    """The values of `part`'s `_float()` fields from `offset`, None for one
    the frame ends in."""
    values: dict[str, float | None] = {}
    for index, field in enumerate(_labeled(part)):
        start = offset + index * _FLOAT_BYTES
        whole = start + _FLOAT_BYTES <= len(frame)
        values[field.name] = (
            struct.unpack_from("<f", frame, start)[0] if whole else None
        )
    return values


def _part(part: type[_R], flag: type[IntFlag], frame: bytes, **more: Any) -> _R:
    """A `part` whose structure is a config, flags and floats."""
    make: Callable[..., _R] = part
    return make(
        config=Config(frame[_BODY]),
        flags=flag(frame[_BODY + 1]),
        **_floats(part, frame, _BODY + _HEAD_BYTES),
        **more,
    )


def _transistor(frame: bytes) -> Bjt | DigitalBjt:
    digital = BjtFlag.DIGITAL in BjtFlag(frame[_BODY + 1])
    part: type[Bjt] | type[DigitalBjt] = DigitalBjt if digital else Bjt
    after = _BODY + _HEAD_BYTES + _FLOAT_BYTES * len(list(_labeled(part)))
    return _part(part, BjtFlag, frame, rb_range=frame[after])


def _diodes(frame: bytes) -> Diodes:
    size = _HEAD_BYTES + _FLOAT_BYTES * len(list(_labeled(Diode)))
    first = _BODY + _DIODES_HEAD_BYTES
    number = frame[_BODY]
    return Diodes(
        number=number,
        pattern=frame[_BODY + 1],
        diodes=tuple(
            Diode(
                type=DiodeType(frame[start]),
                config=Config(frame[start + 1]),
                **_floats(Diode, frame, start + _HEAD_BYTES),  # type: ignore[arg-type]
            )
            for start in range(
                first, first + size * min(number, _DIODES_IN_FRAME), size
            )
        ),
    )


def decode(frame: bytes) -> Result:
    """The result in a frame of firmware 0029.  Raises ValueError for a
    frame of another length, or a class, config or diode type that Peak's
    structures do not have."""
    if len(frame) != FRAME_BYTES:
        raise ValueError(f"a result frame of {len(frame)} bytes, not {FRAME_BYTES}")
    match found := DeviceClass(frame[_CLASS]):
        case DeviceClass.BJT:
            return _transistor(frame)
        case DeviceClass.MOSFET:
            return _part(Mosfet, FetFlag, frame)
        case DeviceClass.IGBT:
            return _part(Igbt, FetFlag, frame)
        case DeviceClass.JFET:
            return _part(Jfet, JfetFlag, frame)
        case DeviceClass.SCR:
            return _part(Scr, ValidFlag, frame)
        case DeviceClass.TRIAC:
            return _part(Triac, ValidFlag, frame)
        case DeviceClass.REGULATOR:
            return _part(Regulator, ValidFlag, frame)
        case DeviceClass.DIODE:
            return _diodes(frame)
        case DeviceClass.SHORT:
            return Shorted(leads=ShortedLead(frame[_BODY]))
        case _:
            return NoPart(device_class=found)
