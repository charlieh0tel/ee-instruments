import struct

import pytest
from fake_peak_dca75 import TRANSISTOR

from ee_instruments import peak_dca75_results as results
from ee_instruments.peak_dca75_results import (
    Bjt,
    BjtFlag,
    Config,
    DeviceClass,
    DigitalBjt,
    Diodes,
    DiodeType,
    FetFlag,
    Igbt,
    Jfet,
    JfetFlag,
    Leads,
    Mosfet,
    NoPart,
    Regulator,
    Scr,
    Shorted,
    ShortedLead,
    Triac,
    ValidFlag,
    decode,
)


def frame(found: int, body: bytes = b"") -> bytes:
    """A frame of a class and its structure, as Peak's has it."""
    return (bytes([0x85, 2, found]) + body).ljust(64, b"\0")[:64]


def part(config: int, flags: int, count: int) -> bytes:
    """A config, flags, and the floats 1, 2, ... `count`."""
    return struct.pack(f"<BB{count}f", config, flags, *range(1, count + 1))


def values(result: results.Result) -> list[float | None]:
    return [quantity.value for quantity in result.quantities()]


def test_a_pnp_transistor_measured() -> None:
    found = decode(TRANSISTOR)
    assert isinstance(found, Bjt)
    assert found.config is Config.P_21G
    assert found.flags == BjtFlag.VALID | BjtFlag.SILICON
    assert found.hfe == pytest.approx(59.0032, abs=1e-4)
    assert found.vbe_5_v == pytest.approx(0.67266, abs=1e-5)
    assert found.vce_sat_v == pytest.approx(0.036507, abs=1e-6)
    assert found.ib_sat_ma == pytest.approx(0.99588, abs=1e-5)
    assert found.input_ohm == pytest.approx(9.5781, abs=1e-4)
    assert found.rb_range == 3
    first, *rest = found.report()
    assert first == "PNP silicon transistor: red C, green E, blue B"
    assert "  hFE 59" in rest
    assert "  VCE(sat) 0.03651 V" in rest


@pytest.mark.parametrize(
    "found, kind, flags, count, text",
    [
        (
            DeviceClass.MOSFET,
            Mosfet,
            FetFlag.VALID | FetFlag.N_CHANNEL | FetFlag.BODY_DIODE,
            12,
            (
                "N-channel enhancement mode MOSFET, with body diode:"
                " red G, green S, blue D"
            ),
        ),
        (
            DeviceClass.IGBT,
            Igbt,
            FetFlag.DEPLETION | FetFlag.BODY_DIODE | FetFlag.GATE_PROTECTION,
            12,
            (
                "N-channel depletion mode IGBT, with body diode and gate protection:"
                " red G, green E, blue C"
            ),
        ),
        (
            DeviceClass.JFET,
            Jfet,
            JfetFlag.VALID,
            13,
            "N-channel JFET: red G, green S, blue D",
        ),
        (DeviceClass.SCR, Scr, ValidFlag.VALID, 10, "SCR: red G, green K, blue A"),
        (
            DeviceClass.TRIAC,
            Triac,
            ValidFlag.VALID,
            4,
            "triac: red G, green MT1, blue MT2",
        ),
        (
            DeviceClass.REGULATOR,
            Regulator,
            ValidFlag.VALID,
            5,
            "negative voltage regulator: red out, green in, blue ground",
        ),
        (
            DeviceClass.BJT,
            DigitalBjt,
            BjtFlag.DIGITAL | BjtFlag.PROTECTION_DIODE,
            12,
            "NPN digital transistor, with protection diode: red B, green E, blue C",
        ),
        (
            DeviceClass.BJT,
            Bjt,
            BjtFlag.DARLINGTON,
            12,
            "NPN Darlington transistor: red B, green E, blue C",
        ),
    ],
)
def test_a_class_and_its_floats_in_order(
    found: int, kind: type[results.Result], flags: int, count: int, text: str
) -> None:
    result = decode(frame(found, part(Config.N_G12, flags, count)))
    assert type(result) is kind
    assert result.description() == text
    assert values(result) == list(range(1, count + 1))


def test_a_p_channel_jfet_with_source_and_drain_alike() -> None:
    flags = JfetFlag.SYMMETRICAL | JfetFlag.NORMALLY_OFF
    result = decode(frame(DeviceClass.JFET, part(Config.P_12G, flags, 13)))
    assert result.description() == (
        "P-channel normally off JFET, source and drain alike:"
        " red S/D, green S/D, blue G"
    )


@pytest.mark.parametrize(
    "config, leads",
    [
        (1, "KOA"),
        (2, "KAO"),
        (3, "OKA"),
        (4, "AKO"),
        (5, "OAK"),
        (6, "AOK"),
    ],
)
def test_a_diodes_leads_are_as_peak_names_them(config: int, leads: str) -> None:
    assert Config(config).leads(one="K", two="O", gate="A") == Leads(*leads)


def junction(type: DiodeType, config: int, first: float) -> bytes:
    floats = [first + index for index in range(7)]
    return struct.pack("<BB7f", type, config, *floats)


def test_a_zener_diode() -> None:
    body = bytes([1, 1 << 3]) + junction(DiodeType.ZENER, 4, 1.0)
    result = decode(frame(DeviceClass.DIODE, body))
    assert isinstance(result, Diodes)
    assert result.report()[:3] == [
        "Zener diode: red A, green K, blue open",
        "  VF 1 V",
        "  IF 2 mA",
    ]
    assert values(result) == list(range(1, 8))


@pytest.mark.parametrize(
    "type, pattern, text",
    [
        (DiodeType.JUNCTION, 3, "2 diode junctions, common cathode"),
        (DiodeType.LED, 18, "bicolor LED, 3 leads, common anode"),
        (DiodeType.DUAL_LED, 33, "bicolor LED, 2 leads, antiparallel"),
        (DiodeType.JUNCTION, 36, "2 diode junctions, in series"),
        (DiodeType.JUNCTION, 7, "2 diode junctions, pattern 7"),
    ],
)
def test_two_diodes_the_last_float_of_the_second_cut_off(
    type: DiodeType, pattern: int, text: str
) -> None:
    body = bytes([2, pattern]) + junction(type, 1, 1.0) + junction(type, 2, 11.0)
    result = decode(frame(DeviceClass.DIODE, body))
    assert isinstance(result, Diodes)
    assert result.description() == text
    first, second = result.diodes
    assert first.it == 7.0
    assert (second.vf_v, second.vrp, second.it) == (11.0, 16.0, None)
    assert result.quantities() == ()
    assert result.report()[-1] == "    It not in the frame"


@pytest.mark.parametrize("number", [0, 3])
def test_a_diode_detection_error(number: int) -> None:
    body = bytes([number, 7]) + junction(DiodeType.JUNCTION, 1, 1.0) * 2
    result = decode(frame(DeviceClass.DIODE, body))
    assert result.description() == f"diode detection error: {number} found"
    assert result.report()


@pytest.mark.parametrize(
    "leads, text",
    [
        (ShortedLead.RED | ShortedLead.BLUE, "red and blue leads shorted"),
        (ShortedLead(7), "red and green and blue leads shorted"),
        (ShortedLead(0), "leads shorted"),
    ],
)
def test_shorted_leads(leads: ShortedLead, text: str) -> None:
    result = decode(frame(DeviceClass.SHORT, bytes([leads])))
    assert result == Shorted(leads=leads)
    assert result.report() == [text]


@pytest.mark.parametrize(
    "found, text",
    [
        (DeviceClass.NONE, "no component detected"),
        (DeviceClass.LOW_BATTERY, "no test: the battery is low"),
        (DeviceClass.USB_VOLTAGE_FAIL, "no test: the USB voltage failed"),
    ],
)
def test_no_part(found: DeviceClass, text: str) -> None:
    result = decode(frame(found))
    assert result == NoPart(device_class=found)
    assert result.report() == [text]


@pytest.mark.parametrize(
    "bad",
    [
        TRANSISTOR[:63],
        frame(12),
        frame(DeviceClass.BJT, part(0, 1, 12)),
        frame(DeviceClass.BJT, part(13, 1, 12)),
        frame(DeviceClass.DIODE, bytes([1, 1]) + junction(DiodeType.LED, 0, 1.0)),
    ],
)
def test_a_frame_not_of_the_structures_is_refused(bad: bytes) -> None:
    with pytest.raises(ValueError):
        decode(bad)


def test_a_configs_polarity() -> None:
    assert Config.P_21G.is_p and not Config.N_G21.is_p
    assert Config.P_21G.as_n is Config.N_21G
    assert Config.N_21G.as_n is Config.N_21G
