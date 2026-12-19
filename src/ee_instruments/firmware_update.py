"""Update a Keysight instrument's firmware from its `.upd` file, over SCPI.

The sequence is the Keysight Firmware Update Utility's (`Direct
Connect`, Keysight.FirmwareUpdate.dll 1.0.31), read from its code:

1. `DIAG:UPD:START?`, which answers `+1` if the instrument can be
   updated.
2. `DIAG:UPD:DIR?`, where the files go, and `DIAG:UPD:FSPace? "DIR"`,
   the bytes free there.
3. `MMEM:DOWN:FNAM "INT:\\Build.xml"`, then `MMEM:DOWN:DATA` and the
   file's description; `MMEM:DOWN:FNAM "INT:\\Nk.bin"`, then
   `MMEM:DOWN:DATA` and the image.  The error queue is read after each.
4. `DIAG:UPD:NKBIN "DIRNk.bin"`, which unpacks it, then
   `DIAG:UPD:FIRM:ERR?`, which answers `No Error` if the image is whole.
5. `DIAG:UPD:FIRM:PROG?`, polled until it answers `Done, 100`: a stage
   and a percentage, or an error and its code.
6. `DIAG:UPD:REB`, which restarts the instrument on the new firmware.

A failure before step 4 sends `DIAG:UPD:STOP`.  An instrument whose
`DIAG:UPD:DIR?` names a temporary directory takes the files by FTP, which
is not done here.

A `.upd` file is the length of its description, 8 bytes little-endian,
the description (XML: the version, the models and the MD5 of the image),
then the image, gzipped.

An instrument whose calibration security is on (`CAL:SEC:STAT?` answers
1) is unlocked first with its code (`CAL:SEC:STAT OFF, CODE`) and locked
again (`CAL:SEC:STAT ON, CODE`) once the update is done, before the
restart, or once it is abandoned before the image is unpacked.

# Testing

.. include:: ../../docs/testing/firmware_update.md
   :start-line: 2
"""

import argparse
import base64
import gzip
import hashlib
import struct
import sys
import time
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ee_instruments import cli
from ee_instruments.scpi import BOOL, ScpiInstrument, definite_block

# The length of a .upd file's description.
DESCRIPTION_LENGTH = struct.Struct("<Q")
# The description's namespace and root element.
NAMESPACE = "{http://www.keysight.com/Schemas/ScpiDL/2008}"
ROOT = f"{NAMESPACE}FwUpdateDefinition"
# Calibration security: on (locked) or off, and the command that sets it
# with the code.
SECURITY_QUERY = "CAL:SEC:STAT?"
SECURITY_COMMAND = "CAL:SEC:STAT {state}, {code}"
# What DIAG:UPD:START? answers when an update may start.
READY = "+1"
# In the DIAG:UPD:DIR? answer of an instrument that takes the files by FTP.
FTP_DIRECTORY = "temp"
# The files' names on the instrument.
DESCRIPTION_FILE = "Build.xml"
IMAGE_FILE = "Nk.bin"
# What DIAG:UPD:FIRM:ERR? answers for a whole image.
NO_ERROR = "No Error"
# What DIAG:UPD:FIRM:PROG? answers when the update is done.
DONE = "Done, 100"
# In a DIAG:UPD:FIRM:PROG? answer's stage when the update failed.
FAILED = "error"
# How long to wait before DIAG:UPD:FIRM:ERR?, and for its answer, seconds.
UNPACK_WAIT_S = 1.0
UNPACK_TIMEOUT_S = 60.0
# How long sending the image may take, seconds.
SEND_TIMEOUT_S = 600.0
# How often DIAG:UPD:FIRM:PROG? is asked, and how long the update may take,
# seconds.
POLL_S = 0.5
UPDATE_LIMIT_S = 1800.0


@dataclass(frozen=True, kw_only=True)
class Update:
    """A .upd file's contents."""

    # The XML, as the file has it.
    description: bytes
    version: str
    models: tuple[str, ...]
    # Decompressed.
    image: bytes


def parse_update(data: bytes) -> Update:
    """A .upd file's contents.  Raises ValueError for what is not one, and
    for an image whose MD5 is not the description's."""
    if len(data) < DESCRIPTION_LENGTH.size:
        raise ValueError("not a .upd file: too short")
    (length,) = DESCRIPTION_LENGTH.unpack_from(data)
    end = DESCRIPTION_LENGTH.size + length
    if end > len(data):
        raise ValueError(f"not a .upd file: description of {length} bytes")
    description = data[DESCRIPTION_LENGTH.size : end]
    try:
        root = ElementTree.fromstring(description)
    except ElementTree.ParseError as error:
        raise ValueError(f"not a .upd file: {error}") from error
    if root.tag != ROOT:
        raise ValueError(f"not a .upd file: root {root.tag}")
    try:
        image = gzip.decompress(data[end:])
    except (OSError, EOFError) as error:
        raise ValueError(f"not a .upd file's image: {error}") from error
    expected = root.findtext(f"{NAMESPACE}md5hash")
    if expected is None:
        raise ValueError("no md5hash in the description")
    if base64.b64encode(hashlib.md5(image).digest()).decode() != expected:
        raise ValueError("the image's MD5 is not the description's")
    return Update(
        description=description,
        version=root.findtext(f"{NAMESPACE}fwversion") or "",
        models=tuple(m.text or "" for m in root.iter(f"{NAMESPACE}model")),
        image=image,
    )


def model(identity: str) -> str:
    """The model in an *IDN? answer."""
    fields = identity.split(",")
    if len(fields) < 2:
        raise ValueError(f"not an identity: {identity!r}")
    return fields[1].strip()


class UpdateError(RuntimeError):
    """The instrument refused or failed the update."""


class UnpackedError(UpdateError):
    """The update failed once the image was unpacked: the instrument is
    left as it is."""


class Updatable(ScpiInstrument):
    """A Keysight instrument, to update."""

    def _stop(self, reason: str) -> UpdateError:
        """Abandon the update, before the image is unpacked."""
        self.write("DIAG:UPD:STOP")
        return UpdateError(f"{self.resource_name}: {reason}")

    def _download(self, name: str, data: bytes) -> None:
        """A file to INT:\\, checked by the error queue."""
        self.write(f'MMEM:DOWN:FNAM "INT:\\{name}"')
        with self._timeout(SEND_TIMEOUT_S):
            self.write_bytes(b"MMEM:DOWN:DATA " + definite_block(data) + b"\n")
            errors = self.errors()
        if errors:
            raise self._stop(f"{name} refused: {'; '.join(errors)}")

    def _secure(self, *, on: bool, code: str) -> None:
        """Calibration security on or off, with its code.  Raises
        UpdateError if the instrument refuses."""
        state = "ON" if on else "OFF"
        self.write(SECURITY_COMMAND.format(state=state, code=code))
        if errors := self.errors():
            raise UpdateError(
                f"{self.resource_name}: calibration security {state} refused:"
                f" {'; '.join(errors)}"
            )

    def update(
        self,
        update: Update,
        *,
        progress: Callable[[str], None],
        code: str | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Update the instrument from `update`, telling `progress` each
        stage, and restart it; one whose calibration security is on is
        unlocked with `code` and locked again.  Raises ValueError, with
        nothing sent, for a model the update is not for and for a locked
        instrument without a code, and UpdateError for one that refuses or
        fails it."""
        instrument = model(self.identity())
        if instrument not in update.models:
            raise ValueError(f"{instrument}: not one of {', '.join(update.models)}")
        locked = BOOL.parse(self.query(SECURITY_QUERY))
        if locked and code is None:
            raise ValueError(f"{instrument}: calibration security on; give its code")
        if locked and code is not None:
            progress("unlocking")
            self._secure(on=False, code=code)
            try:
                self._update(update, progress=progress, sleep=sleep, clock=clock)
            except UnpackedError:
                raise
            except UpdateError:
                self._secure(on=True, code=code)
                raise
            progress("locking")
            self._secure(on=True, code=code)
        else:
            self._update(update, progress=progress, sleep=sleep, clock=clock)
        self.write("DIAG:UPD:REB")

    def _update(
        self,
        update: Update,
        *,
        progress: Callable[[str], None],
        sleep: Callable[[float], None],
        clock: Callable[[], float],
    ) -> None:
        """Everything but the restart."""
        if READY not in self.query("DIAG:UPD:START?"):
            raise self._stop("cannot be updated now; power cycle it")
        directory = self.query("DIAG:UPD:DIR?").strip().strip('"')
        if FTP_DIRECTORY in directory.lower():
            raise self._stop(f"takes the files by FTP, to {directory}")
        needed = len(update.description) + len(update.image)
        free = int(self.query(f'DIAG:UPD:FSPace? "{directory}"'))
        if free < needed:
            raise self._stop(f"{free} bytes free in {directory}; {needed} needed")
        progress("copying")
        self._download(DESCRIPTION_FILE, update.description)
        self._download(IMAGE_FILE, update.image)
        progress("unpacking")
        self.write(f'DIAG:UPD:NKBIN "{directory}{IMAGE_FILE}"')
        sleep(UNPACK_WAIT_S)
        with self._timeout(UNPACK_TIMEOUT_S):
            verdict = self.query("DIAG:UPD:FIRM:ERR?")
        if NO_ERROR not in verdict:
            raise UnpackedError(f"{self.resource_name}: image refused: {verdict}")
        progress("verified")
        deadline = clock() + UPDATE_LIMIT_S
        last = ""
        while (answer := self.query("DIAG:UPD:FIRM:PROG?").strip()) != DONE:
            stage = answer.split(",", 1)[0]
            if FAILED in stage.lower():
                self.write("DIAG:UPD:STOP")
                raise UnpackedError(
                    f"{self.resource_name}: update failed: {answer};"
                    " power cycle the instrument"
                )
            if answer != last:
                progress(answer)
                last = answer
            if clock() > deadline:
                raise UnpackedError(
                    f"{self.resource_name}: not done after {UPDATE_LIMIT_S:g} s:"
                    f" {answer}"
                )
            sleep(POLL_S)
        progress(answer)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Update a Keysight instrument's firmware from its .upd"
        " file, over SCPI, as Keysight's utility does."
    )
    parser.add_argument("resource", metavar="RESOURCE", help="VISA resource")
    parser.add_argument("file", type=Path, help="the firmware, a .upd file")
    parser.add_argument(
        "--code",
        help="the calibration security code, to unlock a locked instrument"
        " and lock it again",
    )
    args = parser.parse_args(argv)
    update = parse_update(args.file.read_bytes())
    print(f"{args.file}: {update.version} for {', '.join(update.models)}")
    with Updatable.at(args.resource) as instrument:
        print(f"was: {instrument.identity()}")
        instrument.update(update, progress=print, code=args.code)
    print("restarting")
    return 0


if __name__ == "__main__":
    sys.exit(cli.run(main))
