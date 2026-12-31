import base64
import gzip
import hashlib
from collections import deque
from pathlib import Path

import pytest
import pyvisa
from fake_scpi import FakeManager, FakeResource
from pyvisa.constants import StatusCode

from ee_instruments import firmware_update
from ee_instruments.firmware_update import (
    DESCRIPTION_LENGTH,
    UPDATE_LIMIT_S,
    UnpackedError,
    Updatable,
    UpdateError,
    parse_update,
    usb_folder,
    write_usb,
)
from ee_instruments.scpi import definite_block

RESOURCE = "TCPIP::instrument::5025::SOCKET"
IDENTITY = "Agilent Technologies,33512B,MY0,3.03"
DIRECTORY = "\\Agilent Flash\\User\\"
IMAGE = bytes(range(256)) * 8
SPACE_QUERY = f'DIAG:UPD:FSPace? "{DIRECTORY}"'
# The progress answers of an update that goes well.
STAGES = ["Started, 0", "Writing, 50", "Verifying, 90", "Done, 100"]


def description(image: bytes, models: tuple[str, ...] = ("33511B", "33512B")) -> bytes:
    md5 = base64.b64encode(hashlib.md5(image).digest()).decode()
    listed = "".join(f"<model>{m}</model>" for m in models)
    return (
        '<?xml version="1.0"?>\r\n<FwUpdateDefinition version="05.03B"'
        ' xmlns="http://www.keysight.com/Schemas/ScpiDL/2008">'
        f"{listed}<fwversion>05.03B</fwversion><md5hash>{md5}</md5hash>"
        "</FwUpdateDefinition>"
    ).encode()


def upd(image: bytes = IMAGE, text: bytes | None = None) -> bytes:
    text = description(image) if text is None else text
    return DESCRIPTION_LENGTH.pack(len(text)) + text + gzip.compress(image)


def ready(resource: FakeResource, *, stages: list[str] = STAGES) -> FakeResource:
    resource.idn = IDENTITY
    resource.answers.update(
        {
            "DIAG:UPD:START?": "+1",
            "DIAG:UPD:DIR?": DIRECTORY,
            SPACE_QUERY: "52101120",
            "DIAG:UPD:FIRM:ERR?": "No Error",
            "CAL:SEC:STAT?": "0",
        }
    )
    resource.sequences["DIAG:UPD:FIRM:PROG?"] = deque(stages)
    return resource


def opened(resource: FakeResource) -> Updatable:
    return Updatable(FakeManager(resource), RESOURCE).open()


def test_a_upd_file_is_its_description_then_its_image_gzipped() -> None:
    update = parse_update(upd())
    assert update.image == IMAGE
    assert update.version == "05.03B"
    assert update.models == ("33511B", "33512B")
    assert update.description == description(IMAGE)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"\x01", "too short"),
        (DESCRIPTION_LENGTH.pack(99) + b"<x/>", "description of 99"),
        (DESCRIPTION_LENGTH.pack(4) + b"<x/>" + gzip.compress(IMAGE), "root x"),
        (DESCRIPTION_LENGTH.pack(3) + b"<x>", "not a .upd file"),
        (upd()[:-40], "image"),
        (upd(text=description(b"other")), "MD5"),
    ],
)
def test_what_is_not_a_whole_upd_file_is_refused(data: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_update(data)


def test_an_update_copies_unpacks_polls_then_restarts() -> None:
    resource = ready(FakeResource())
    instrument = opened(resource)
    start = len(resource.written)
    told: list[str] = []
    instrument.update(parse_update(upd()), progress=told.append, sleep=lambda s: None)
    sent = [w for w in resource.written[start:] if w not in ("SYST:ERR?", "*IDN?")]
    assert sent == [
        "CAL:SEC:STAT?",
        "DIAG:UPD:START?",
        "DIAG:UPD:DIR?",
        SPACE_QUERY,
        'MMEM:DOWN:FNAM "INT:\\Build.xml"',
        'MMEM:DOWN:FNAM "INT:\\Nk.bin"',
        f'DIAG:UPD:NKBIN "{DIRECTORY}Nk.bin"',
        "DIAG:UPD:FIRM:ERR?",
        *["DIAG:UPD:FIRM:PROG?"] * len(STAGES),
        "DIAG:UPD:REB",
    ]
    assert resource.written_raw == [
        b"MMEM:DOWN:DATA " + definite_block(description(IMAGE)) + b"\n",
        b"MMEM:DOWN:DATA #42048" + IMAGE + b"\n",
    ]
    assert told == ["copying", "unpacking", "verified", *STAGES]


def test_another_model_is_refused_with_nothing_sent() -> None:
    resource = ready(FakeResource())
    resource.idn = "Agilent Technologies,33622A,MY0,1.0"
    instrument = opened(resource)
    start = len(resource.written)
    with pytest.raises(ValueError, match="33622A"):
        instrument.update(parse_update(upd()), progress=print)
    assert resource.written[start:] == ["*IDN?"]
    assert resource.written_raw == []


def test_a_locked_instrument_without_a_code_is_refused_with_nothing_sent() -> None:
    resource = ready(FakeResource())
    resource.answers["CAL:SEC:STAT?"] = "1"
    instrument = opened(resource)
    start = len(resource.written)
    with pytest.raises(ValueError, match="give its code"):
        instrument.update(parse_update(upd()), progress=print)
    assert resource.written[start:] == ["*IDN?", "CAL:SEC:STAT?"]
    assert resource.written_raw == []


def test_a_locked_instrument_is_unlocked_then_locked_before_the_restart() -> None:
    resource = ready(FakeResource())
    resource.answers["CAL:SEC:STAT?"] = "1"
    instrument = opened(resource)
    told: list[str] = []
    instrument.update(
        parse_update(upd()), progress=told.append, code="AT33", sleep=lambda s: None
    )
    sent = [w for w in resource.written if w.startswith(("CAL:SEC:STAT ", "DIAG:UPD:"))]
    assert sent[0] == "CAL:SEC:STAT OFF, AT33"
    assert sent[-2:] == ["CAL:SEC:STAT ON, AT33", "DIAG:UPD:REB"]
    assert told[0] == "unlocking"
    assert told[-1] == "locking"


def test_a_wrong_code_is_refused_before_the_update() -> None:
    resource = ready(FakeResource())
    resource.answers["CAL:SEC:STAT?"] = "1"
    resource.refused.add("CAL:SEC:STAT")
    instrument = opened(resource)
    with pytest.raises(UpdateError, match="security OFF refused"):
        instrument.update(parse_update(upd()), progress=print, code="wrong")
    assert "DIAG:UPD:START?" not in resource.written


def test_an_update_abandoned_before_the_unpack_locks_again() -> None:
    resource = ready(FakeResource())
    resource.answers.update({"CAL:SEC:STAT?": "1", "DIAG:UPD:START?": "+0"})
    instrument = opened(resource)
    with pytest.raises(UpdateError, match="cannot be updated"):
        instrument.update(parse_update(upd()), progress=print, code="AT33")
    assert resource.written[-2:] == ["CAL:SEC:STAT ON, AT33", "SYST:ERR?"]


class Interrupted(FakeResource):
    """Raises `error` when the image is sent."""

    error: BaseException = KeyboardInterrupt()

    def write_raw(self, message: bytes) -> int:
        super().write_raw(message)
        if len(self.written_raw) == 2:
            raise self.error
        return len(message)


@pytest.mark.parametrize(
    "error", [KeyboardInterrupt(), TimeoutError("link"), ValueError("bad")]
)
def test_anything_raised_before_the_unpack_stops_and_locks_again(
    error: BaseException,
) -> None:
    resource = Interrupted()
    resource.error = error
    ready(resource)
    resource.answers["CAL:SEC:STAT?"] = "1"
    instrument = opened(resource)
    with pytest.raises(type(error)):
        instrument.update(parse_update(upd()), progress=print, code="AT33")
    assert resource.written[-3:] == [
        "DIAG:UPD:STOP",
        "CAL:SEC:STAT ON, AT33",
        "SYST:ERR?",
    ]


def test_a_space_answer_that_is_no_number_stops_the_update() -> None:
    resource = ready(FakeResource())
    resource.answers[SPACE_QUERY] = "lots"
    instrument = opened(resource)
    with pytest.raises(ValueError, match="lots"):
        instrument.update(parse_update(upd()), progress=print)
    assert resource.written[-1] == "DIAG:UPD:STOP"


class Dead(Interrupted):
    """Takes nothing more once the image's send has failed."""

    def write(self, message: str) -> int:
        if len(self.written_raw) == 2:
            raise pyvisa.errors.VisaIOError(StatusCode.error_io)
        return super().write(message)


def test_a_stop_and_a_lock_that_cannot_be_sent_are_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resource = Dead()
    resource.error = TimeoutError("link")
    ready(resource)
    resource.answers["CAL:SEC:STAT?"] = "1"
    instrument = opened(resource)
    with pytest.raises(TimeoutError, match="link"):
        instrument.update(parse_update(upd()), progress=print, code="AT33")
    assert "DIAG:UPD:STOP not sent" in caplog.text
    assert "calibration security on not sent" in caplog.text


class Slow(FakeResource):
    """Does not answer the second progress query."""

    def _write(self, message: str) -> None:
        super()._write(message)
        if self.written.count("DIAG:UPD:FIRM:PROG?") == 2 and message.endswith("PROG?"):
            self.output.clear()


def test_a_progress_query_not_answered_is_asked_again() -> None:
    resource = ready(Slow())
    instrument = opened(resource)
    told: list[str] = []
    instrument.update(parse_update(upd()), progress=told.append, sleep=lambda s: None)
    assert told[-1] == "Done, 100"
    assert resource.written.count("DIAG:UPD:FIRM:PROG?") == len(STAGES)
    assert resource.written[-1] == "DIAG:UPD:REB"


def test_an_update_failed_once_unpacked_leaves_the_lock() -> None:
    resource = ready(FakeResource(), stages=["Write Error, -7"])
    resource.answers["CAL:SEC:STAT?"] = "1"
    instrument = opened(resource)
    with pytest.raises(UnpackedError):
        instrument.update(
            parse_update(upd()), progress=print, code="AT33", sleep=lambda s: None
        )
    assert "CAL:SEC:STAT ON, AT33" not in resource.written


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ({"DIAG:UPD:START?": "+0"}, "cannot be updated"),
        ({"DIAG:UPD:DIR?": '"\\Temp\\FW\\"'}, "FTP"),
        ({SPACE_QUERY: "100"}, "100 bytes free"),
    ],
)
def test_a_refusal_before_the_copy_stops_the_update(
    answers: dict[str, str], message: str
) -> None:
    resource = ready(FakeResource())
    resource.answers.update(answers)
    instrument = opened(resource)
    with pytest.raises(UpdateError, match=message):
        instrument.update(parse_update(upd()), progress=print)
    assert resource.written[-1] == "DIAG:UPD:STOP"
    assert resource.written_raw == []


def test_a_file_refused_stops_the_update() -> None:
    resource = ready(FakeResource())
    instrument = opened(resource)
    resource.errors.append('-257,"File name error"')
    with pytest.raises(UpdateError, match="Build.xml refused: -257"):
        instrument.update(parse_update(upd()), progress=print)
    assert resource.written[-1] == "DIAG:UPD:STOP"
    assert len(resource.written_raw) == 1


@pytest.mark.parametrize("answer", ["+10", "+11", "-1,+1", "+0,+1", "1", ""])
def test_only_the_ready_answer_starts_an_update(answer: str) -> None:
    resource = ready(FakeResource())
    resource.answers["DIAG:UPD:START?"] = answer
    instrument = opened(resource)
    with pytest.raises(UpdateError, match="cannot be updated") as raised:
        instrument.update(parse_update(upd()), progress=print)
    assert repr(answer) in str(raised.value)
    assert resource.written[-1] == "DIAG:UPD:STOP"
    assert resource.written_raw == []


@pytest.mark.parametrize(
    "answer",
    [
        "No Error in header, -3",
        "Error: No Error expected",
        "Error",
        "",
        '-3,"No Error"',
        '+1,"No Error"',
        '10,"No Error"',
        '0,"Checksum Error"',
        '0,"No Error in header"',
        '0,"No Error",-3',
        ',"No Error"',
        "0",
        "0,",
    ],
)
def test_only_the_whole_no_error_answer_verifies_the_image(answer: str) -> None:
    resource = ready(FakeResource())
    resource.answers["DIAG:UPD:FIRM:ERR?"] = answer
    instrument = opened(resource)
    with pytest.raises(UnpackedError, match="image refused") as raised:
        instrument.update(parse_update(upd()), progress=print, sleep=lambda s: None)
    assert repr(answer) in str(raised.value)
    assert "DIAG:UPD:FIRM:PROG?" not in resource.written
    assert "DIAG:UPD:REB" not in resource.written


def test_the_ready_answers_quotes_and_blanks_are_ignored() -> None:
    resource = ready(FakeResource())
    resource.answers["DIAG:UPD:START?"] = ' "+1" '
    instrument = opened(resource)
    instrument.update(parse_update(upd()), progress=print, sleep=lambda s: None)
    assert resource.written[-1] == "DIAG:UPD:REB"


@pytest.mark.parametrize(
    "answer",
    [
        "No Error",
        '"No error"',
        '0,"No Error"',
        '+0,"No Error"',
        ' +0, "No error" ',
        "0,No Error",
    ],
)
def test_no_error_alone_or_in_scpis_form_verifies_the_image(answer: str) -> None:
    resource = ready(FakeResource())
    resource.answers["DIAG:UPD:FIRM:ERR?"] = answer
    instrument = opened(resource)
    instrument.update(parse_update(upd()), progress=print, sleep=lambda s: None)
    assert resource.written[-1] == "DIAG:UPD:REB"


def test_an_image_refused_raises_before_any_progress() -> None:
    resource = ready(FakeResource())
    resource.answers["DIAG:UPD:FIRM:ERR?"] = "Checksum Error"
    instrument = opened(resource)
    with pytest.raises(UpdateError, match="image refused: 'Checksum Error'"):
        instrument.update(parse_update(upd()), progress=print, sleep=lambda s: None)
    assert "DIAG:UPD:FIRM:PROG?" not in resource.written


def test_a_failed_update_stops_and_says_to_power_cycle() -> None:
    resource = ready(FakeResource(), stages=["Started, 0", "Write Error, -7"])
    instrument = opened(resource)
    with pytest.raises(UpdateError, match="Write Error, -7; power cycle"):
        instrument.update(parse_update(upd()), progress=print, sleep=lambda s: None)
    assert resource.written[-1] == "DIAG:UPD:STOP"
    assert "DIAG:UPD:REB" not in resource.written


def test_an_update_not_done_in_time_raises_without_a_restart() -> None:
    resource = ready(FakeResource(), stages=["Writing, 10"])
    instrument = opened(resource)
    now = iter([0.0, 0.0, UPDATE_LIMIT_S + 1])
    with pytest.raises(UpdateError, match="not done"):
        instrument.update(
            parse_update(upd()),
            progress=print,
            sleep=lambda s: None,
            clock=lambda: next(now),
        )
    assert "DIAG:UPD:REB" not in resource.written


def test_main_prints_the_file_the_identity_and_each_stage(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    resource = ready(FakeResource())
    monkeypatch.setattr(
        Updatable, "at", classmethod(lambda cls, name: cls(FakeManager(resource), name))
    )
    monkeypatch.setattr(firmware_update, "UNPACK_WAIT_S", 0.0)
    monkeypatch.setattr(firmware_update, "POLL_S", 0.0)
    path = tmp_path / "fw.upd"
    path.write_bytes(upd())
    assert firmware_update.main(["--resource", RESOURCE, str(path)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{path}: 05.03B for 33511B, 33512B",
        f"was: {IDENTITY}",
        "copying",
        "unpacking",
        "verified",
        *STAGES,
        "restarting",
    ]


def test_a_usb_drive_gets_the_family_folder_with_the_image_then_the_description(
    tmp_path: Path,
) -> None:
    update = parse_update(upd())
    (tmp_path / "335xx").mkdir()
    (tmp_path / "335xx" / "Nk.bin").write_bytes(b"old")
    assert write_usb(update, tmp_path) == [
        tmp_path / "335xx" / "Nk.bin",
        tmp_path / "335xx" / "build.xml",
    ]
    assert (tmp_path / "335xx" / "Nk.bin").read_bytes() == IMAGE
    assert (tmp_path / "335xx" / "build.xml").read_bytes() == description(IMAGE)
    assert sorted(p.name for p in tmp_path.rglob("*")) == [
        "335xx",
        "Nk.bin",
        "build.xml",
    ]


@pytest.mark.parametrize(
    ("models", "folder"),
    [
        (("33521A", "33522A"), "335xx"),
        (("33622A",), "336xxA"),
        (("DAQ973A",), "DAQ970A"),
        (("34470A",), "34461A"),
        (("X", "34465A"), "34461A"),
        (("53220A", "53230A"), "53220A"),
        (("X", "53230A"), "X"),
    ],
)
def test_the_usb_folder_is_the_familys_or_a_counters_first_model(
    models: tuple[str, ...], folder: str
) -> None:
    assert usb_folder(parse_update(upd(text=description(IMAGE, models)))) == folder


def test_a_model_without_a_front_panel_update_is_refused(tmp_path: Path) -> None:
    update = parse_update(upd(text=description(IMAGE, ("N6705C",))))
    with pytest.raises(ValueError, match="no front-panel update for N6705C"):
        write_usb(update, tmp_path)
    assert not any(tmp_path.iterdir())


def test_main_with_usb_writes_the_drive_and_sends_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def refuse(cls: type[Updatable], name: str) -> Updatable:
        raise AssertionError(f"opened {name}")

    monkeypatch.setattr(Updatable, "at", classmethod(refuse))
    path = tmp_path / "fw.upd"
    path.write_bytes(upd())
    drive = tmp_path / "drive"
    drive.mkdir()
    assert firmware_update.main(["--usb", str(drive), str(path)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        f"{path}: 05.03B for 33511B, 33512B",
        f"wrote {drive / '335xx' / 'Nk.bin'}",
        f"wrote {drive / '335xx' / 'build.xml'}",
    ]


@pytest.mark.parametrize(
    "argv",
    [
        ["fw.upd"],
        ["--resource", RESOURCE, "--usb", "drive", "fw.upd"],
        ["--usb", "drive", "--code", "1234", "fw.upd"],
    ],
)
def test_main_takes_one_of_a_resource_and_usb_and_no_code_with_usb(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as raised:
        firmware_update.main(argv)
    assert raised.value.code == 2
    assert "error:" in capsys.readouterr().err
