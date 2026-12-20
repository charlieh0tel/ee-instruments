"""Tests for labjack_t7_registers: the table, families and the codec."""

import math

import pytest

from ee_instruments.labjack_t7_registers import (
    FAMILY_LAST,
    REGISTERS,
    DataType,
    DeviceError,
    Register,
    decode,
    encode,
    formatted,
    member,
    register,
)


def test_a_plain_register_is_found_by_name() -> None:
    assert register("SERIAL_NUMBER") == Register(
        "SERIAL_NUMBER", 60028, DataType.UINT32, False
    )
    assert register("INTERNAL_FLASH_READ_POINTER").writable


def test_the_device_temperature_is_a_read_only_float() -> None:
    assert register("TEMPERATURE_DEVICE_K") == Register(
        "TEMPERATURE_DEVICE_K", 60052, DataType.FLOAT32, False
    )


@pytest.mark.parametrize(
    ("name", "address", "type_"),
    [
        ("AIN0", 0, DataType.FLOAT32),
        ("AIN3", 6, DataType.FLOAT32),
        ("AIN3_RANGE", 40006, DataType.FLOAT32),
        ("AIN3_NEGATIVE_CH", 41003, DataType.UINT16),
        ("AIN12_RESOLUTION_INDEX", 41512, DataType.UINT16),
        ("AIN3_SETTLING_US", 42006, DataType.FLOAT32),
        (f"AIN{FAMILY_LAST}", 2 * FAMILY_LAST, DataType.FLOAT32),
    ],
)
def test_a_family_member_is_at_the_base_plus_its_number_of_registers(
    name: str, address: int, type_: DataType
) -> None:
    found = register(name)
    assert (found.name, found.address, found.type) == (name, address, type_)


def test_member_names_the_register_of_a_family() -> None:
    assert member("AIN#_RANGE", 3) == register("AIN3_RANGE")
    with pytest.raises(ValueError, match="from 0"):
        member("AIN#", -1)


@pytest.mark.parametrize(
    "name", ["AIN#", "AIN03", f"AIN{FAMILY_LAST + 1}", "NOPE", "AIN3_NOPE", "TEST1"]
)
def test_a_name_not_in_the_table_is_refused(name: str) -> None:
    with pytest.raises(ValueError):
        register(name)


def test_family_members_do_not_overlap_the_next_family() -> None:
    families = sorted(
        (each for each in REGISTERS.values() if "#" in each.name),
        key=lambda each: each.address,
    )
    for lower, upper in zip(families, families[1:], strict=False):
        assert lower.address + (FAMILY_LAST + 1) * lower.words <= upper.address


@pytest.mark.parametrize(
    ("type_", "value", "words"),
    [
        (DataType.UINT16, 199, (199,)),
        (DataType.UINT32, 0x00112233, (0x0011, 0x2233)),
        (DataType.INT32, -2, (0xFFFF, 0xFFFE)),
        (DataType.FLOAT32, 10.0, (0x4120, 0x0000)),
        (DataType.FLOAT32, -1.5, (0xBFC0, 0x0000)),
    ],
)
def test_values_are_big_endian_most_significant_word_first(
    type_: DataType, value: float, words: tuple[int, ...]
) -> None:
    assert encode(type_, value) == words
    assert decode(type_, words) == value


def test_an_integer_decodes_as_an_int_and_a_float32_as_a_float() -> None:
    assert type(decode(DataType.UINT32, (0, 7))) is int
    assert type(decode(DataType.FLOAT32, (0x4120, 0))) is float


def test_nan_survives_the_codec() -> None:
    words = encode(DataType.FLOAT32, math.nan)
    assert math.isnan(decode(DataType.FLOAT32, words))
    assert formatted(DataType.FLOAT32, decode(DataType.FLOAT32, words)) == "nan"


@pytest.mark.parametrize(
    ("type_", "value"),
    [
        (DataType.UINT16, 0x10000),
        (DataType.UINT16, -1),
        (DataType.UINT32, 1 << 32),
        (DataType.INT32, 1 << 31),
        (DataType.UINT16, 1.5),
    ],
)
def test_a_value_the_type_does_not_hold_is_refused(
    type_: DataType, value: float
) -> None:
    with pytest.raises(ValueError):
        encode(type_, value)


def test_decode_refuses_the_wrong_number_of_words() -> None:
    with pytest.raises(ValueError, match="1 words"):
        decode(DataType.FLOAT32, (0,))


def test_a_float32_prints_to_its_precision() -> None:
    assert formatted(DataType.FLOAT32, 1.0298999547958374) == "1.0299"


@pytest.mark.parametrize(
    ("type_", "value", "printed"),
    [
        (DataType.UINT16, 199, "199 (0x00c7)"),
        (DataType.UINT16, 0xFFFF, "65535 (0xffff)"),
        (DataType.UINT32, 0x00112233, "1122867 (0x00112233)"),
        (DataType.UINT32, 0, "0 (0x00000000)"),
        (DataType.INT32, -2, "-2 (0xfffffffe)"),
        (DataType.INT32, 5, "5 (0x00000005)"),
    ],
)
def test_an_integer_prints_whole_and_in_hex_to_its_registers_width(
    type_: DataType, value: int, printed: str
) -> None:
    assert formatted(type_, value) == printed


def test_a_device_error_names_its_code() -> None:
    error = DeviceError("AIN0_RANGE", "Modbus exception 3", code=2370)
    assert str(error) == (
        "AIN0_RANGE: Modbus exception 3, device error 2370 (AIN_RANGE_INVALID)"
    )
    assert "not named here" in str(DeviceError("x", "y", code=1))
