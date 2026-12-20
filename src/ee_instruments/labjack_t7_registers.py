"""The LabJack T7's Modbus registers that the driver uses, their values'
codec, and the device's error codes.

Source of the registers: https://support.labjack.com/docs/3-1-modbus-map-t-series-datasheet
(the map is rendered by script; each address here was also read from a
T7-Pro, docs/testing/labjack_t7.md).  A name with `#` is a family:
register `n`, its name with `n` for `#`, is at the family's address plus
`n` times its size in words, for `n` from 0 to `FAMILY_LAST`.

A value of more than one word is big-endian, its most significant word
first.
"""

import enum
import math
import re
import struct
from dataclasses import dataclass

from ee_instruments.scpi import InstrumentError

# The bytes in a register, the bits in a byte, and the bits a hex digit
# shows.
WORD_BYTES = 2
BITS_PER_BYTE = 8
BITS_PER_HEX_DIGIT = 4
# A family's last register number.
FAMILY_LAST = 254
# What stands for the number in a family's name.
FAMILY_MARK = "#"


class DataType(enum.Enum):
    """A register's type; its value is the type's struct format."""

    UINT16 = "H"
    UINT32 = "I"
    INT32 = "i"
    FLOAT32 = "f"

    @property
    def words(self) -> int:
        return struct.calcsize(f">{self.value}") // WORD_BYTES


@dataclass(frozen=True)
class Register:
    """A register, or a family of them by its name with `#`: its name, its
    first word's address, its type, and whether it may be written."""

    name: str
    address: int
    type: DataType
    writable: bool

    @property
    def words(self) -> int:
        return self.type.words


# Every register used, by name.
REGISTERS = {
    register.name: register
    for register in (
        Register("AIN#", 0, DataType.FLOAT32, False),
        Register("DAC#", 1000, DataType.FLOAT32, True),
        Register("FIO#", 2000, DataType.UINT16, True),
        Register("STREAM_SCANRATE_HZ", 4002, DataType.FLOAT32, True),
        Register("STREAM_NUM_ADDRESSES", 4004, DataType.UINT32, True),
        Register("STREAM_SAMPLES_PER_PACKET", 4006, DataType.UINT32, True),
        Register("STREAM_SETTLING_US", 4008, DataType.FLOAT32, True),
        Register("STREAM_RESOLUTION_INDEX", 4010, DataType.UINT32, True),
        Register("STREAM_BUFFER_SIZE_BYTES", 4012, DataType.UINT32, True),
        Register("STREAM_CLOCK_SOURCE", 4014, DataType.UINT32, True),
        Register("STREAM_AUTO_TARGET", 4016, DataType.UINT32, True),
        # Not in LabJack's register list; the low-level stream page has it.
        Register("STREAM_DATATYPE", 4018, DataType.UINT32, True),
        Register("STREAM_NUM_SCANS", 4020, DataType.UINT32, True),
        Register("STREAM_EXTERNAL_CLOCK_DIVISOR", 4022, DataType.UINT32, True),
        Register("STREAM_AUTORECOVER_DISABLE", 4028, DataType.UINT32, True),
        Register("STREAM_SCANLIST_ADDRESS#", 4100, DataType.UINT32, True),
        Register("STREAM_ENABLE", 4990, DataType.UINT32, True),
        Register("AIN#_RANGE", 40000, DataType.FLOAT32, True),
        Register("AIN#_NEGATIVE_CH", 41000, DataType.UINT16, True),
        Register("AIN#_RESOLUTION_INDEX", 41500, DataType.UINT16, True),
        Register("AIN#_SETTLING_US", 42000, DataType.FLOAT32, True),
        Register("LAST_ERR_DETAIL", 55000, DataType.UINT16, False),
        Register("TEST", 55100, DataType.UINT32, False),
        Register("PRODUCT_ID", 60000, DataType.FLOAT32, False),
        Register("HARDWARE_VERSION", 60002, DataType.FLOAT32, False),
        Register("FIRMWARE_VERSION", 60004, DataType.FLOAT32, False),
        Register("HARDWARE_INSTALLED", 60010, DataType.UINT32, False),
        Register("SERIAL_NUMBER", 60028, DataType.UINT32, False),
        # The device temperature, K (datasheet, "Device Temperature").
        Register("TEMPERATURE_DEVICE_K", 60052, DataType.FLOAT32, False),
        Register("INTERNAL_FLASH_READ_POINTER", 61810, DataType.UINT32, True),
        Register("INTERNAL_FLASH_READ", 61812, DataType.UINT32, False),
    )
}

# A family member's name: the family's name split at the mark, with the
# number between.
_MEMBER = re.compile(r"(?P<head>\D*?)(?P<number>\d+)(?P<tail>.*)")


def register(name: str) -> Register:
    """The register called `name`, a family's member included.  Raises
    ValueError for a name not in the table."""
    found = REGISTERS.get(name)
    if found is not None and FAMILY_MARK not in name:
        return found
    member = _MEMBER.fullmatch(name)
    if member is not None:
        family = REGISTERS.get(member["head"] + FAMILY_MARK + member["tail"])
        number = int(member["number"])
        if family is not None and str(number) == member["number"]:
            if number > FAMILY_LAST:
                raise ValueError(f"{name}: {family.name} is from 0 to {FAMILY_LAST}")
            return Register(
                name,
                family.address + number * family.words,
                family.type,
                family.writable,
            )
    raise ValueError(f"{name}: no such register here")


def member(family: str, number: int) -> Register:
    """Register `number` of `family`, as `member("AIN#_RANGE", 3)`."""
    if number < 0:
        raise ValueError(f"{family}: {number}, not from 0 to {FAMILY_LAST}")
    return register(family.replace(FAMILY_MARK, str(number)))


def encode(type_: DataType, value: float) -> tuple[int, ...]:
    """`value` as `type_`'s words.  Raises ValueError for a value that
    type does not hold."""
    if type_ is DataType.FLOAT32:
        data = struct.pack(">f", value)
    else:
        if isinstance(value, float) and not value.is_integer():
            raise ValueError(f"{value}: not an integer, for a {type_.name}")
        try:
            data = struct.pack(f">{type_.value}", int(value))
        except struct.error:
            raise ValueError(f"{value}: out of range for a {type_.name}") from None
    return struct.unpack(f">{type_.words}H", data)


def decode(type_: DataType, words: tuple[int, ...]) -> float:
    """`type_`'s words as its value: an int, or a float for FLOAT32."""
    if len(words) != type_.words:
        raise ValueError(f"{len(words)} words, not the {type_.words} of {type_.name}")
    (value,) = struct.unpack(f">{type_.value}", struct.pack(f">{len(words)}H", *words))
    return float(value) if type_ is DataType.FLOAT32 else int(value)


def formatted(type_: DataType, value: float) -> str:
    """`value` as printed: a float to 7 significant digits, what a FLOAT32
    holds; an integer whole, then in hex as its register holds it, padded
    to the register's width (`1122867 (0x00112233)`, `-2 (0xfffffffe)`)."""
    if type_ is DataType.FLOAT32:
        return str(value) if math.isnan(value) else f"{value:.7g}"
    bits = type_.words * WORD_BYTES * BITS_PER_BYTE
    held = int(value) & ((1 << bits) - 1)
    return f"{int(value)} (0x{held:0{bits // BITS_PER_HEX_DIGIT}x})"


# The device's error codes that the driver may meet, and their names.
# Source: the error list of LabJack's ljm_constants
# (https://github.com/labjack/ljm_constants), which the datasheet's
# error-code page renders.
ERROR_NAMES = {
    2300: "MODBUS_RSP_OVERFLOW",
    2301: "MODBUS_CMD_OVERFLOW",
    2313: "MODBUS_INVALID_NUM_REGISTERS",
    2314: "MODBUS_READ_TOO_LARGE",
    2315: "MODBUS_NUM_REGS_MUST_BE_EVEN",
    2350: "INTFLASH_ADD_INVALID",
    2352: "INTFLASH_OP_PROHIBITED",
    2358: "INTFLASH_UNAVAILABLE",
    2370: "AIN_RANGE_INVALID",
    2371: "AIN_SETTLING_INVALID",
    2372: "AIN_SET_TO_BINARY",
    2373: "AIN_NEGATIVE_CHANNEL_INVALID",
    2375: "AIN_RESOLUTION_INVALID",
    2377: "AIN_CHN_DISABLED",
    2605: "STREAM_IS_ACTIVE",
    2606: "STREAM_CONFIG_INVALID",
    2607: "STREAM_CHN_LIST_INVALID",
    2608: "STREAM_SCAN_RATE_INVALID",
    2618: "STREAM_SAMPLES_PER_PKT_INVALID",
    2620: "STREAM_NOT_RUNNING",
    2621: "STREAM_SETTLING_INVALID",
    2625: "STREAM_CHN_CAN_NOT_BE_STREAMED",
    2940: "STREAM_AUTO_RECOVER_ACTIVE",
    2941: "STREAM_AUTO_RECOVER_END",
    2942: "STREAM_SCAN_OVERLAP",
    2943: "STREAM_AUTO_RECOVER_END_OVERFLOW",
    2944: "STREAM_BURST_COMPLETE",
    2945: "STREAM_BUFFER_FULL",
}


class DeviceError(InstrumentError):
    """The device refused a request; its error code, 0 if unknown."""

    def __init__(self, context: str, reason: str, *, code: int) -> None:
        name = ERROR_NAMES.get(code, "not named here")
        super().__init__(context, [f"{reason}, device error {code} ({name})"])
        self.code = code
