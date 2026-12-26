"""Write an HP/Agilent E4418B's firmware from a `.dload` file, over GPIB
behind a LAN gateway.

The sequence is that of Keysight's updater for this meter, Dload 2.1, and
what the meter does with it is read from the code of its boot ROM, A.02.00:

1. `DIAG:DOWN:FW:HPIB` hands the GPIB to the boot ROM; then nothing for
   `HANDOVER_S`.
2. The file, as it is.  After the first record's header the boot ROM erases
   the flash (0x020000 to 0x0FFFFF), holding the bus meanwhile, by the flash
   chips' data 7 to 56 s; then it programs each byte as it comes.  It waits
   for a byte for as long as it takes, looks at no END and answers nothing.
3. At the record that ends the file it restarts the meter.

Nothing else may be sent to the meter meanwhile: no device clear, no serial
poll, no query.  No other instrument on its GPIB can be used either while it
holds the bus.  Keysight's updater ends with a newline, which is left out
here: the meter is restarting by then.

A download that stops part way cannot be resumed.  The boot ROM is not in
what is erased: turned on with the top softkey held, the meter takes a
download at address 13, and `recover` sends it one.

The new firmware's first start empties the sensor calibration and offset
tables, the saved states and the settings.  So `flash` first saves the
tables, the service data (`hp_e4418b dump-cal`) and the RAM (`hp_e4418b
dump-ram`); `hp_e4418b restore-tables` writes the tables back.  The serial
number, the options and the board versions are kept, by that code.

A `.dload` file is records, big-endian: `WL`, the first and the last address,
4 bytes each, and the bytes from one to the other; at the end `H0`.  No
record has a checksum, and the boot ROM does not read back what it wrote.
The image, the records' bytes joined, holds its length and the sum of the
bytes of each of the two flash chips, even addresses and odd, which
`parse_dload()` checks before anything is sent.  The meter's self test
(`*TST?`) checks the same sums in the flash after.

The boot ROM of revision A.01.00 takes a download at GPIB address 13 only,
as recovery does with any, so any other address is refused.

# Testing

.. include:: ../../docs/testing/hp_e4418b_flash.md
   :start-line: 2
"""

import argparse
import hashlib
import logging
import re
import struct
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pyvisa

from ee_instruments import cli
from ee_instruments.cli import add_resource_argument
from ee_instruments.hp_e4418b import CONFIG_SECTION, HPE4418B, dump_cal, dump_ram
from ee_instruments.idn import parse_idn
from ee_instruments.scpi import (
    Resource,
    ResourceOpener,
    host_resolved,
    lan_instrument,
    resource_manager,
)

logger = logging.getLogger(__name__)

MODEL = "E4418B"
GPIB_ADDRESS = 13
# A gateway's GPIB device at that address.
_DEVICE = re.compile(rf"gpib\d*,{GPIB_ADDRESS}", re.IGNORECASE)

# A record: its tag, then its first and its last address.
RECORD_TAG = b"WL"
RECORD_ADDRESSES = struct.Struct(">II")
END_TAG = b"H0"
# What the boot ROM erases, and so what an image may write.
FLASH_START = 0x020000
FLASH_STOP = 0x100000
# Each chip holds every other byte of the image, and in it, big-endian, how
# many it holds and their sum.  The offsets are the image's.
CHIPS = 2
LENGTH_OFFSET = 0x44
LENGTH_BYTES = 4
SUMS_OFFSET = 0x54
SUM_BYTES = 2
SUM_MASK = 0xFFFF

START_DOWNLOAD = b"DIAG:DOWN:FW:HPIB\n"
# From the command to the first byte, as Keysight's updater waits.
HANDOVER_S = 3.0
# The longest the gateway may take over a block: the erase is in the first.
BLOCK_TIMEOUT_S = 180.0

RECOVERY = (
    "the meter's firmware is not whole.  Turn it off, turn it on holding the"
    " top softkey, and send the file with `hp_e4418b_flash recover`"
)


class DownloadError(RuntimeError):
    """The download stopped part way."""


@dataclass(frozen=True, kw_only=True)
class Firmware:
    """A .dload file's contents."""

    # The file, as it is sent.
    data: bytes
    # Each record's first and last address.
    records: tuple[tuple[int, int], ...]
    # The records' bytes joined, from FLASH_START.
    image: bytes


def _records(data: bytes) -> Iterator[tuple[int, int, bytes]]:
    """Each record's first and last address and bytes, up to the end's."""
    offset = 0
    while (tag := data[offset : offset + len(RECORD_TAG)]) != END_TAG:
        if tag != RECORD_TAG:
            raise ValueError(f"not a .dload file: {tag!r} at byte {offset}")
        offset += len(RECORD_TAG)
        if offset + RECORD_ADDRESSES.size > len(data):
            raise ValueError("not a whole .dload file: it ends in a record's addresses")
        first, last = RECORD_ADDRESSES.unpack_from(data, offset)
        offset += RECORD_ADDRESSES.size
        size = last - first + 1
        if size <= 0 or offset + size > len(data):
            raise ValueError(
                f"not a whole .dload file: record 0x{first:06X} to 0x{last:06X}"
            )
        yield first, last, data[offset : offset + size]
        offset += size
    if offset + len(END_TAG) != len(data):
        raise ValueError("not a .dload file: more after its end")


def _check_image(image: bytes) -> None:
    """Raise ValueError for an image whose length or sums are not those it
    holds."""
    if len(image) < SUMS_OFFSET + CHIPS * SUM_BYTES or len(image) % CHIPS:
        raise ValueError(f"not an image: {len(image)} bytes")
    for chip in range(CHIPS):
        lane = image[chip::CHIPS]
        start = LENGTH_OFFSET // CHIPS
        length = int.from_bytes(lane[start : start + LENGTH_BYTES], "big")
        if length != len(lane):
            raise ValueError(
                f"chip {chip}: the image holds {len(lane)} bytes, its header says"
                f" {length}"
            )
        start = SUMS_OFFSET // CHIPS
        expected = int.from_bytes(lane[start : start + SUM_BYTES], "big")
        if (found := sum(lane) & SUM_MASK) != expected:
            raise ValueError(
                f"chip {chip}: the image's sum is 0x{found:04X}, its header says"
                f" 0x{expected:04X}"
            )


def parse_dload(data: bytes) -> Firmware:
    """A .dload file's contents.  Raises ValueError for what is not one, for
    records that are not one run of bytes from FLASH_START within the flash,
    and for an image whose length or sums are wrong."""
    addresses = []
    image = bytearray()
    for first, last, content in _records(data):
        if first != FLASH_START + len(image) or last >= FLASH_STOP:
            raise ValueError(
                f"record 0x{first:06X} to 0x{last:06X}: not next in the flash,"
                f" 0x{FLASH_START:06X} to 0x{FLASH_STOP - 1:06X}"
            )
        addresses.append((first, last))
        image += content
    _check_image(bytes(image))
    return Firmware(data=data, records=tuple(addresses), image=bytes(image))


def check_address(resource_name: str) -> None:
    """Raise ValueError for a resource that is not a gateway's GPIB device at
    GPIB_ADDRESS."""
    parsed = lan_instrument(resource_name)
    if parsed is None or not _DEVICE.fullmatch(parsed.lan_device_name):
        raise ValueError(
            f"{resource_name}: not at GPIB address {GPIB_ADDRESS} behind a LAN"
            " gateway, where the meter takes a download"
        )


@contextmanager
def _link(manager: ResourceOpener, resource_name: str) -> Iterator[Resource]:
    """The resource open, with nothing sent on opening or closing it, as
    the drivers' open() and close() do."""
    parsed = lan_instrument(resource_name)
    assert parsed is not None
    with host_resolved(parsed.host_address):
        resource = manager.open_resource(resource_name)
    assert isinstance(resource, Resource)
    try:
        resource.timeout = BLOCK_TIMEOUT_S * 1000
        yield resource
    finally:
        resource.close()


def send_firmware(
    manager: ResourceOpener, resource_name: str, firmware: Firmware
) -> None:
    """The file to a meter whose boot ROM waits for it.  Raises
    DownloadError if it is not all taken; whatever ends it early, an
    interrupt included, is logged with what to do."""
    check_address(resource_name)
    with _link(manager, resource_name) as resource:
        try:
            # One message: pyvisa-py sends it in blocks, END with the last.
            resource.write_raw(firmware.data)
        except (pyvisa.errors.Error, OSError) as error:
            raise DownloadError(
                f"{resource_name}: the download stopped ({error}); {RECOVERY}"
            ) from error
        except BaseException:
            logger.error("%s: the download was cut off; %s", resource_name, RECOVERY)
            raise


def start_download(manager: ResourceOpener, resource_name: str) -> None:
    """Have the meter hand its GPIB to the boot ROM, which then waits for a
    file until it has one or is turned off."""
    check_address(resource_name)
    with _link(manager, resource_name) as resource:
        resource.write_raw(START_DOWNLOAD)


def _describe(file: Path) -> Firmware:
    """The file read, checked and printed."""
    firmware = parse_dload(file.read_bytes())
    print(f"{file}: {len(firmware.data)} bytes, length and sums right")
    for first, last in firmware.records:
        print(f"  0x{first:06X} to 0x{last:06X}")
    print(f"SHA-256 {hashlib.sha256(firmware.data).hexdigest()}")
    return firmware


def _check(args: argparse.Namespace) -> None:
    _describe(args.file)


def _back_up(resource_name: str, directory: Path) -> None:
    """The meter's calibration and RAM to a new `directory`.  Raises
    ValueError for another model, before the directory is made."""
    with HPE4418B.at(resource_name) as meter:
        identity = meter.identity()
        if (model := parse_idn(identity).model) != MODEL:
            raise ValueError(f"{resource_name}: {model}, not an {MODEL}")
        print(f"was: {identity}")
        directory.mkdir()
        dump_cal(meter, directory)
        dump_ram(meter, directory / "ram.bin")
        meter.check_errors("the backup")


def _send(resource_name: str, firmware: Firmware) -> None:
    print("sending; the meter's display shows how far it is")
    started = time.monotonic()
    send_firmware(resource_manager(resource_name), resource_name, firmware)
    print(f"sent in {time.monotonic() - started:.0f} s; the meter restarts")


def _flash(args: argparse.Namespace) -> None:
    firmware = _describe(args.file)
    resource_name = cli.resource(args.resource, args, section=CONFIG_SECTION)
    check_address(resource_name)
    _back_up(resource_name, args.backup)
    start_download(resource_manager(resource_name), resource_name)
    time.sleep(HANDOVER_S)
    _send(resource_name, firmware)
    print(
        "Turn the meter off and on.  Then:\n"
        "  hp_e4418b version\n"
        f"  hp_e4418b restore-tables {args.backup}/*_table_*.json"
    )


def _recover(args: argparse.Namespace) -> None:
    firmware = _describe(args.file)
    resource_name = cli.resource(args.resource, args, section=CONFIG_SECTION)
    _send(resource_name, firmware)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write an HP E4418B's firmware from Keysight's .dload file,"
        f" the meter at GPIB address {GPIB_ADDRESS} behind a LAN gateway.  Use"
        " nothing else on its GPIB meanwhile."
    )
    cli.add_config_argument(parser)
    add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("check", help="check a file; nothing is sent")
    verb.set_defaults(act=_check)
    verb.add_argument("file", type=Path, metavar="FILE")
    verb = verbs.add_parser(
        "flash",
        help="save the meter's calibration and RAM, then write the firmware; its"
        " tables, saved states and settings are lost",
    )
    verb.add_argument("file", type=Path, metavar="FILE")
    verb.add_argument(
        "--backup",
        type=Path,
        metavar="DIR",
        required=True,
        help="where the calibration and the RAM are saved first, made new",
    )
    verb.set_defaults(act=_flash)
    verb = verbs.add_parser(
        "recover",
        help="write the firmware to a meter turned on with the top softkey held,"
        " after a download that stopped; nothing is saved",
    )
    verb.add_argument("file", type=Path, metavar="FILE")
    verb.set_defaults(act=_recover)
    args = parser.parse_args(argv)
    args.act(args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
