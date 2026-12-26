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
dump-ram`), and after it, the meter turned off and on by the operator,
writes back what differs; `restore` does that part alone, as after `recover`
or a restore that stopped.  By that code the serial number, the options and
the board versions are kept; `restore` compares them too, and writes back,
as the meter answered them, any that are not.

A `.dload` file is records, big-endian: `WL`, the first and the last address,
4 bytes each, and the bytes from one to the other; at the end `H0`.  No
record has a checksum, and the boot ROM does not read back what it wrote.
The image, the records' bytes joined, holds its length and the sum of the
bytes of each of the two flash chips, even addresses and odd, which
`parse_dload()` checks before anything is sent.  The meter's self test
(`*TST?`) checks the same sums in the flash after.

By its code, boot ROM A.02.00 takes a download at the meter's own GPIB
address.  A.01.00 takes one at address 13 only, as recovery does with any.
`flash` refuses a boot ROM other than A.02.00 unless told to go on, and then
an address other than 13.

# Testing

.. include:: ../../docs/testing/hp_e4418b_flash.md
   :start-line: 2
"""

import argparse
import hashlib
import json
import logging
import re
import struct
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pyvisa

from ee_instruments import cli, json_fields
from ee_instruments.cli import add_resource_argument
from ee_instruments.correction_table import CorrectionTable
from ee_instruments.hp_e4418b import (
    CONFIG_SECTION,
    HPE4418B,
    SERVICE_QUERIES,
    dump_cal,
    dump_ram,
    load_table,
    restore_tables,
)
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
# A gateway's GPIB device, and its address.
_DEVICE = re.compile(r"gpib\d*,(\d+)", re.IGNORECASE)
# The boot ROM whose code was read.
BOOT_ROM = "A.02.00"
OLD_BOOT_ROM_OPTION = "--force-run-on-old-bootloader"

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


# In the backup's directory: service_answers(), and the directory for what
# the tables written over held.
SERVICE_FILE = "service_data.json"
SERVICE_FORMAT = "hp_e4418b service data"
SERVICE_VERSION = 1
REPLACED_DIR = "replaced"
SERIAL_ITEM = "serial number"


@dataclass(frozen=True, kw_only=True)
class Release:
    """What a meter answers with a file's firmware in it."""

    # In *IDN?.
    firmware: str
    # To BUILD_QUERY.
    built: str


# The files known, by their SHA-256.
RELEASES = {
    "52e9b201a5056aa09f7e0f26870a783f69245d1cdba735acdd54f16b8b8325d5": Release(
        firmware="A1.09.01", built="May 12 2009 10:15:34"
    ),
}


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

    @property
    def sha256(self) -> str:
        """The file's."""
        return hashlib.sha256(self.data).hexdigest()


@dataclass(frozen=True, kw_only=True)
class Backup:
    """What `restore` writes back, from a backup's directory."""

    directory: Path
    # The meter's answers to SERVICE_QUERIES, by their names, as they came.
    service: dict[str, str]
    # The tables that held factors.
    tables: list[CorrectionTable]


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


def gpib_address(resource_name: str) -> int:
    """The GPIB address of a gateway's device.  Raises ValueError for any
    other resource."""
    parsed = lan_instrument(resource_name)
    if parsed is None or not (match := _DEVICE.fullmatch(parsed.lan_device_name)):
        raise ValueError(f"{resource_name}: not a GPIB device behind a LAN gateway")
    return int(match[1])


def _check_address(resource_name: str) -> None:
    """Raise ValueError for an address other than GPIB_ADDRESS."""
    if gpib_address(resource_name) != GPIB_ADDRESS:
        raise ValueError(
            f"{resource_name}: not at GPIB address {GPIB_ADDRESS}, where the boot"
            " ROM takes the download"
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
    gpib_address(resource_name)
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
    gpib_address(resource_name)
    with _link(manager, resource_name) as resource:
        resource.write_raw(START_DOWNLOAD)


def _describe(file: Path) -> Firmware:
    """The file read, checked and printed."""
    firmware = parse_dload(file.read_bytes())
    print(f"{file}: {len(firmware.data)} bytes, length and sums right")
    for first, last in firmware.records:
        print(f"  0x{first:06X} to 0x{last:06X}")
    release = RELEASES.get(firmware.sha256)
    print(f"SHA-256 {firmware.sha256}")
    print(f"firmware {release.firmware if release else 'not one known here'}")
    return firmware


def _check(args: argparse.Namespace) -> None:
    _describe(args.file)


def _check_boot_rom(meter: HPE4418B, resource_name: str, *, any_boot_rom: bool) -> None:
    """Raise ValueError unless the boot ROM is BOOT_ROM, or any is allowed
    and the meter is at GPIB_ADDRESS."""
    found = meter.boot_rom_version()
    print(f"boot ROM: {found or 'the firmware does not tell'}")
    if found == BOOT_ROM:
        return
    if not any_boot_rom:
        raise ValueError(
            f"{resource_name}: boot ROM {found or 'unknown'}, not {BOOT_ROM}; nothing"
            f" sent.  {OLD_BOOT_ROM_OPTION} goes on, at GPIB address"
            f" {GPIB_ADDRESS} only"
        )
    _check_address(resource_name)


def _back_up(resource_name: str, directory: Path, *, any_boot_rom: bool) -> None:
    """The meter's calibration, service data and RAM to a new `directory`.
    Raises ValueError for another model or boot ROM, before the directory is
    made."""
    with HPE4418B.at(resource_name) as meter:
        identity = meter.identity()
        if (model := parse_idn(identity).model) != MODEL:
            raise ValueError(f"{resource_name}: {model}, not an {MODEL}")
        print(f"was: {identity}")
        _check_boot_rom(meter, resource_name, any_boot_rom=any_boot_rom)
        directory.mkdir()
        service = json_fields.header(format=SERVICE_FORMAT, version=SERVICE_VERSION)
        service["answers"] = meter.service_answers()
        with (directory / SERVICE_FILE).open("x", encoding="ascii") as text:
            text.write(json.dumps(service, indent=2) + "\n")
        dump_cal(meter, directory)
        dump_ram(meter, directory / "ram.bin")
        meter.check_errors("the backup")


def load_backup(directory: Path) -> Backup:
    """What `flash` saved to `directory`.  Raises OSError or ValueError for
    one that is not whole."""
    file = directory / SERVICE_FILE
    try:
        document = json_fields.document(
            file.read_text(encoding="ascii"),
            format=SERVICE_FORMAT,
            version=SERVICE_VERSION,
        )
        answers = json_fields.table(
            document.get("answers"), "answers", tuple(SERVICE_QUERIES)
        )
        service = {name: json_fields.string(answers, name) for name in answers}
    except ValueError as error:
        raise ValueError(f"{file}: {error}") from error
    tables = [load_table(path) for path in sorted(directory.glob("*_table_*.json"))]
    if not tables:
        raise ValueError(f"{directory}: no table's file")
    return Backup(directory=directory, service=service, tables=tables)


def _check_release(meter: HPE4418B, firmware: Firmware) -> None:
    """Raise ValueError if the meter's firmware is not the file's; of a file
    not known, only print it."""
    idn = parse_idn(meter.identity())
    built = meter.versions().firmware_built
    print(f"firmware: {idn.firmware}, built {built or 'the firmware does not tell'}")
    release = RELEASES.get(firmware.sha256)
    if release is None:
        print("the file is not one known here: its version is not checked")
        return
    if (idn.model, idn.firmware) != (MODEL, release.firmware):
        raise ValueError(
            f"the meter is an {idn.model} with {idn.firmware}, not an {MODEL} with"
            f" {release.firmware}"
        )
    if built != release.built:
        logger.warning("built %s, not %s", built, release.built)


def _restore_service_data(meter: HPE4418B, backup: Backup) -> None:
    """Write back the service data that is not as the backup has it, and
    read it again.  A serial number that differs is asked about first: the
    backup may be another meter's."""
    held = meter.service_answers()
    changed = [name for name in SERVICE_QUERIES if held[name] != backup.service[name]]
    if not changed:
        print("service data: as in the backup; nothing written")
        return
    if SERIAL_ITEM in changed:
        cli.ask(
            f"The meter's serial number is {held[SERIAL_ITEM]}, the backup's"
            f" {backup.service[SERIAL_ITEM]}.  Only if the backup is this meter's"
        )
    for name in changed:
        command = SERVICE_QUERIES[name].removesuffix("?")
        meter.set(f"{command} {backup.service[name]}")
        print(f"{name}: was {held[name]}, {backup.service[name]} written")
    held = meter.service_answers()
    if wrong := [name for name in changed if held[name] != backup.service[name]]:
        raise ValueError(f"written, but not as in the backup: {', '.join(wrong)}")


def _restore_tables(meter: HPE4418B, backup: Backup) -> None:
    replaced = backup.directory / REPLACED_DIR
    replaced.mkdir(exist_ok=True)
    restore_tables(meter, backup.tables, replaced)


def _compare_tables(meter: HPE4418B, backup: Backup) -> None:
    """Compare every table in the meter with the backup's, those empty there
    included, and print any that differs."""
    wanted = {table.name: table for table in backup.tables}
    held = {entry.name: meter.read_table(entry.name) for entry in meter.tables()}
    names = [*held, *(name for name in wanted if name not in held)]
    differ = [name for name in names if held.get(name) != wanted.get(name)]
    print(f"tables: {len(names) - len(differ)} of {len(names)} as in the backup")
    for name in differ:
        what = (
            "holds factors, and was empty" if name not in wanted else "not the backup's"
        )
        logger.warning("table %s: %s", name, what)


def _restore(resource_name: str, firmware: Firmware, backup: Backup) -> None:
    """Check the firmware, then write back what is not as in the backup.
    What ends it early, an interrupt included, is logged with what was done
    and what not."""
    steps: dict[str, Callable[[HPE4418B], None]] = {
        "firmware checked": lambda meter: _check_release(meter, firmware),
        "service data restored": lambda meter: _restore_service_data(meter, backup),
        "tables restored": lambda meter: _restore_tables(meter, backup),
        "tables compared": lambda meter: _compare_tables(meter, backup),
    }
    done: list[str] = []
    try:
        with HPE4418B.at(resource_name) as meter:
            for name, step in steps.items():
                step(meter)
                done.append(name)
    except BaseException:
        logger.error(
            "done: %s; not done: %s.  `hp_e4418b_flash restore` with the same file"
            " and --backup %s does it again",
            ", ".join(done) or "nothing",
            ", ".join(name for name in steps if name not in done),
            backup.directory,
        )
        raise
    print(
        "Turn the meter off and on once more.  Then run its self test (*TST?),"
        " zero and calibrate."
    )


def _send(resource_name: str, firmware: Firmware) -> None:
    print("sending; the meter's display shows how far it is")
    started = time.monotonic()
    send_firmware(resource_manager(resource_name), resource_name, firmware)
    print(f"sent in {time.monotonic() - started:.0f} s; the meter restarts")


def _flash(args: argparse.Namespace) -> None:
    firmware = _describe(args.file)
    resource_name = cli.resource(args.resource, args, section=CONFIG_SECTION)
    gpib_address(resource_name)
    _back_up(resource_name, args.backup, any_boot_rom=args.any_boot_rom)
    backup = load_backup(args.backup)
    start_download(resource_manager(resource_name), resource_name)
    time.sleep(HANDOVER_S)
    _send(resource_name, firmware)
    try:
        cli.ask("Turn the meter off and on, and wait until it measures")
    except BaseException:
        logger.error(
            "nothing restored yet.  Turn the meter off and on, then run"
            " `hp_e4418b_flash restore` with the same file and --backup %s",
            args.backup,
        )
        raise
    _restore(resource_name, firmware, backup)


def _recover(args: argparse.Namespace) -> None:
    firmware = _describe(args.file)
    resource_name = cli.resource(args.resource, args, section=CONFIG_SECTION)
    _check_address(resource_name)
    _send(resource_name, firmware)
    print("Turn the meter off and on, then run `hp_e4418b_flash restore`.")


def _restore_backup(args: argparse.Namespace) -> None:
    firmware = _describe(args.file)
    backup = load_backup(args.backup)
    resource_name = cli.resource(args.resource, args, section=CONFIG_SECTION)
    _restore(resource_name, firmware, backup)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Write an HP E4418B's firmware from Keysight's .dload file,"
        " the meter's GPIB behind a LAN gateway.  Use nothing else on its GPIB"
        " meanwhile."
    )
    cli.add_config_argument(parser)
    add_resource_argument(parser, "--resource", section=CONFIG_SECTION)
    verbs = parser.add_subparsers(metavar="VERB", required=True)
    verb = verbs.add_parser("check", help="check a file; nothing is sent")
    verb.set_defaults(act=_check)
    verb.add_argument("file", type=Path, metavar="FILE")
    verb = verbs.add_parser(
        "flash",
        help="save the meter's calibration and RAM, write the firmware, and once"
        " the meter is turned off and on write the tables back; its saved states"
        " and settings are lost",
    )
    verb.add_argument("file", type=Path, metavar="FILE")
    verb.add_argument(
        "--backup",
        type=Path,
        metavar="DIR",
        required=True,
        help="where the calibration and the RAM are saved first, made new",
    )
    verb.add_argument(
        OLD_BOOT_ROM_OPTION,
        dest="any_boot_rom",
        action="store_true",
        help=f"go on with a boot ROM other than {BOOT_ROM}: what it does with a"
        " download is not verified, and A.01.00 takes one only at GPIB address"
        f" {GPIB_ADDRESS}, which this requires",
    )
    verb.set_defaults(act=_flash)
    verb = verbs.add_parser(
        "recover",
        help="write the firmware to a meter turned on with the top softkey held,"
        " after a download that stopped; nothing is saved or restored",
    )
    verb.add_argument("file", type=Path, metavar="FILE")
    verb.set_defaults(act=_recover)
    verb = verbs.add_parser(
        "restore",
        help="write the tables back from `flash`'s backup, and the service data if"
        " it was lost, the firmware checked first",
    )
    verb.add_argument(
        "file", type=Path, metavar="FILE", help="the firmware the meter now has"
    )
    verb.add_argument(
        "--backup",
        type=Path,
        metavar="DIR",
        required=True,
        help="the directory `flash` saved to",
    )
    verb.set_defaults(act=_restore_backup)
    args = parser.parse_args(argv)
    args.act(args)
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
