import argparse
import random
from pathlib import Path

import pytest
from fake_scope import FakeScope
from fake_scpi import FakeManager

from ee_instruments import canfd_eye_test, csv_comments
from ee_instruments.canfd import (
    Window,
    brs_window,
    parse_rate,
    parse_window,
    poll,
    rate_label,
    save_run,
)
from ee_instruments.canfd_eye_test import (
    _build_mask,
    _crc_delimiter,
    _region_lines,
    _tokens,
    _window_conflict,
    same,
    upload,
    us,
    verify,
)
from ee_instruments.canfd_frame_gen import _durations_ps, _frame_bits
from ee_instruments.keysight_mso import KeysightMSO
from ee_instruments.units import PS_PER_S

# Random frames tried against a window.
FRAMES = 400


@pytest.mark.parametrize(
    ("text", "bps"),
    [
        ("500k", 500_000),
        ("1M", 1_000_000),
        ("2.5m", 2_500_000),
        ("2000000", 2_000_000),
        (" 5Mbps ", 5_000_000),
        (".5M", 500_000),
        ("5.k", 5_000),
    ],
)
def test_parse_rate(text: str, bps: int) -> None:
    assert parse_rate(text) == bps


@pytest.mark.parametrize("text", ["", "fast", "1G", "-1M", "1.2.3", "."])
def test_parse_rate_rejects(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        parse_rate(text)


def test_parse_window() -> None:
    assert parse_window("820-900ns") == pytest.approx((820e-9, 900e-9))


@pytest.mark.parametrize("text", ["900-820", "0-10", "820", "a-b", "1.2.3-5", ".-5"])
def test_parse_window_rejects(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        parse_window(text)


@pytest.mark.parametrize(
    ("bps", "label"),
    [(500_000, "500k"), (1_000_000, "1M"), (2_500_000, "2.5M")],
)
def test_rate_label(bps: int, label: str) -> None:
    assert rate_label(bps) == label


def other_pulses(nominal: float, data: float, sp: float, dsp: float) -> set[int]:
    """The widths, ps, of the recessive pulses other than BRS in FRAMES
    random frames from a sender with these sample points."""
    rng = random.Random(1)
    durations = _durations_ps(nominal, data, sp, dsp)
    widths = set()
    for _ in range(FRAMES):
        payload = bytes(rng.randrange(256) for _ in range(8))
        levels, tags = _frame_bits(rng.randrange(0x800), payload)
        start = None
        for i, level in enumerate(levels):
            if level and start is None:
                start = i
            elif not level and start is not None:
                # Idle before the start of frame is no pulse.
                if start and tags[start:i] != ["brs"]:
                    widths.add(sum(durations[tag] for tag in tags[start:i]))
                start = None
    return widths


def caught(window: Window, widths: set[int]) -> set[int]:
    """The widths, ps, the window holds, its edges included."""
    low, high = (round(edge * PS_PER_S) for edge in window)
    return {width for width in widths if low <= width <= high}


# (nominal, data, sp_min, sp_max, dsp), the sample points as fractions.
REFUSED = [
    # (sender's sample point, the pulse caught, ps, what window_conflict says)
    ((500e3, 2e6, 0.75, 0.875, 0.75), 0.8, 1_775_000, "CRC delimiter after 2"),
    ((250e3, 1e6, 0.75, 0.875, 0.75), 0.8, 3_550_000, "CRC delimiter after 2"),
    ((1e6, 4e6, 0.7, 0.8, 0.8), 0.75, 750_000, "run of 3 recessive data-phase"),
    ((1e6, 5e6, 0.75, 0.85, 0.75), 0.8, 800_000, "run of 4 recessive data-phase"),
    ((1e6, 5e6, 0.7, 0.8, 0.75), 0.75, 800_000, "run of 4 recessive data-phase"),
    ((500e3, 2.5e6, 0.75, 0.875, 0.75), 0.8, 1_600_000, "run of 4 recessive"),
]
ACCEPTED = [
    ((1e6, 2e6, 0.7, 0.8, 0.75), (0.7, 0.75, 0.8)),
    ((500e3, 4e6, 0.75, 0.875, 0.75), (0.75, 0.8, 0.875)),
    ((500e3, 5e6, 0.75, 0.875, 0.75), (0.75, 0.8, 0.875)),
    ((1e6, 8e6, 0.75, 0.85, 0.75), (0.75, 0.8, 0.85)),
]


@pytest.mark.parametrize(("bus", "sender_sp", "pulse_ps", "why"), REFUSED)
def test_a_window_that_holds_another_pulse_is_refused(
    bus: tuple[float, float, float, float, float],
    sender_sp: float,
    pulse_ps: int,
    why: str,
) -> None:
    nominal, data, _, _, dsp = bus
    window = brs_window(*bus)
    assert pulse_ps in caught(window, other_pulses(nominal, data, sender_sp, dsp))
    conflict = _window_conflict(*bus, window)
    assert conflict is not None
    assert why in conflict


@pytest.mark.parametrize(("bus", "sender_sps"), ACCEPTED)
def test_a_window_clear_of_every_other_pulse_is_accepted(
    bus: tuple[float, float, float, float, float], sender_sps: tuple[float, ...]
) -> None:
    nominal, data, _, _, dsp = bus
    window = brs_window(*bus)
    for sender_sp in sender_sps:
        assert not caught(window, other_pulses(nominal, data, sender_sp, dsp))
    assert _window_conflict(*bus, window) is None


@pytest.mark.parametrize(
    ("window", "why"),
    [
        ((875e-9, 1000e-9), "reaches a whole nominal bit, 1000 ns"),
        ((600e-9, 900e-9), "holds the CRC delimiter, 575-675 ns"),
        ((900e-9, 990e-9), None),
        ((480e-9, 560e-9), "holds a run of 1 recessive data-phase bits, 500 ns"),
        ((700e-9, 897e-9), None),
    ],
)
def test_window_conflict_names_the_pulse(window: Window, why: str | None) -> None:
    conflict = _window_conflict(1e6, 2e6, 0.7, 0.8, 0.75, window)
    if why is None:
        assert conflict is None
    else:
        assert conflict is not None
        assert why in conflict
        assert conflict.startswith(f"BRS window {window[0] * 1e9:.0f}-")


def run_main(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> int:
    monkeypatch.setattr("sys.argv", ["canfd_eye_test", *arguments])
    return canfd_eye_test.main()


def test_main_refuses_a_computed_window(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        run_main(
            monkeypatch,
            *("500k", "2M", "--sp-min", "75", "--sp-max", "87.5"),
            *("-o", str(tmp_path)),
        )
    error = capsys.readouterr().err
    assert "BRS window 1625-1875 ns holds the CRC delimiter after 2" in error
    assert "Change --sp-min" in error
    assert not list(tmp_path.iterdir())


def test_main_refuses_a_given_window(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        run_main(
            monkeypatch,
            *("1M", "2M", "--sp-min", "70", "--sp-max", "80"),
            *("--window", "600-900", "-o", str(tmp_path)),
        )
    error = capsys.readouterr().err
    assert "holds the CRC delimiter, 575-675 ns" in error
    assert "Give another --window" in error


def test_main_writes_the_masks_for_a_clear_window(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    arguments = ("1M", "2M", "--sp-min", "70", "--sp-max", "80", "-o", str(tmp_path))
    assert run_main(monkeypatch, *arguments) == 0
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "CAN-FD(H-L) 1M-2Mbps.msk",
        "CAN-FD(L-H) 1M-2Mbps.msk",
    ]


def test_main_loads_one_mask_on_the_scope_given(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    loaded: list[str] = []
    monkeypatch.setattr(
        canfd_eye_test, "upload", lambda resource, *args: loaded.append(resource)
    )
    arguments = ("1M", "2M", "-o", str(tmp_path))
    assert (
        run_main(monkeypatch, *arguments, "--resource", "TCPIP::s::5025::SOCKET") == 0
    )
    assert loaded == ["TCPIP::s::5025::SOCKET"]
    assert [path.name for path in tmp_path.iterdir()] == ["CAN-FD(L-H) 1M-2Mbps.msk"]


@pytest.mark.parametrize("option", ["--start", "--collect"])
def test_main_refuses_a_scope_option_without_the_scope(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    option: str,
) -> None:
    with pytest.raises(SystemExit):
        run_main(monkeypatch, "1M", "2M", option, "-o", str(tmp_path))
    assert f"{option} needs --resource" in capsys.readouterr().err


def test_save_run_writes_the_rows_before_the_screenshot(tmp_path: Path) -> None:
    def unanswered() -> bytes:
        raise TimeoutError(":DISP:DATA?")

    stem = tmp_path / "CAN-FD(L-H) 1M-2.5Mbps-run"
    with pytest.raises(TimeoutError):
        save_run(stem, ["a", "b"], [(1, 2)], unanswered)
    assert [path.name for path in tmp_path.iterdir()] == [f"{stem.name}.csv"]
    assert (
        tmp_path / f"{stem.name}.csv"
    ).read_text() == csv_comments.revision() + "a,b\n1,2\n"


def test_save_run_does_not_overwrite(tmp_path: Path) -> None:
    stem = tmp_path / "run"
    save_run(stem, ["a"], [(1,)], lambda: b"png")
    assert (tmp_path / "run.png").read_bytes() == b"png"
    with pytest.raises(FileExistsError):
        save_run(stem, ["a"], [(2,)], lambda: b"other")


def test_brs_window_is_the_brs_bit_over_the_sample_points() -> None:
    # 70 to 80 % of a 1 us bit, and 25 % of a 500 ns one.
    assert brs_window(1e6, 2e6, 0.7, 0.8, 0.75) == pytest.approx((825e-9, 925e-9))
    # Keysight's 500k windows: 75 to 87.5 %, the data-phase tail left out.
    assert brs_window(500e3, 5e6, 0.75, 0.875, 1.0) == pytest.approx((1.5e-6, 1.75e-6))


def test_crc_delimiter_is_longest_at_the_lowest_sample_point() -> None:
    # 75 % of a 500 ns bit, and the rest of a 1 us one.
    assert _crc_delimiter(1e6, 2e6, 0.75, 0.75) == pytest.approx(625e-9)
    assert _crc_delimiter(1e6, 2e6, 0.7, 0.75) == pytest.approx(675e-9)
    assert _crc_delimiter(1e6, 2e6, 0.8, 0.75) == pytest.approx(575e-9)


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (1.5e-6, "1.50E-06"),
        (1.75e-6, "1.75E-06"),
        (0.875e-6, "0.875E-06"),
        (10e-6, "10.00E-06"),
        (0.8125e-6, "0.8125E-06"),
    ],
)
def test_us_writes_microseconds_as_keysights_files_do(
    seconds: float, text: str
) -> None:
    assert us(seconds) == text


def setup_lines(mask: str) -> list[str]:
    """The setup section's commands."""
    lines = mask.split("\r\n")
    return lines[lines.index("setup") + 1 : lines.index("end_setup")]


def test_build_mask_for_dominant_low() -> None:
    name, mask = _build_mask(1_000_000, 2_000_000, "L-H", 0.7, 0.8, 0.75)
    assert name == "CAN-FD(L-H) 1M-2Mbps.msk"
    lines = mask.split("\r\n")
    assert lines[:3] == ["MASK_FILE_548XX", "", '"CAN-FD(L-H) 1M-2Mbps"']
    assert "\n" not in mask.replace("\r\n", "")
    setup = setup_lines(mask)
    assert ":MTES:SCAL:XDEL 5E-6" in setup  # ten 500 ns bits
    assert ":MTES:SCAL:Y1 -9.0E-01" in setup
    assert ":MTES:SCAL:Y2 -5.0E-01" in setup
    assert ":CHAN%d:OFFS -1.6E-0" in setup
    # The longest pulse first, as the scope's query answers.
    assert ":TRIGger:GLITch:RANGe 0.925E-06,0.825E-06" in setup
    assert ":TRIGger:GLITch:POLarity POSitive" in setup
    assert ":TRIGger:GLITch:LEVel -0.7,CHAN%d" in setup
    # The sequence starts last, the scope running.
    assert setup[-2:] == [":RUN", ":MTES:TSEQ:CAN:FD 2000000"]


def test_build_mask_for_dominant_high_with_a_window_and_level() -> None:
    name, mask = _build_mask(
        500_000, 5_000_000, "H-L", 0.75, 0.875, 0.75, (700e-9, 897e-9), 1.4
    )
    assert name == "CAN-FD(H-L) 500k-5Mbps.msk"
    setup = setup_lines(mask)
    assert ":MTES:SCAL:XDEL 2E-6" in setup
    assert ":MTES:SCAL:Y1 5.0E-01" in setup
    assert ":MTES:SCAL:Y2 9.0E-01" in setup
    assert ":CHAN%d:OFFS 600E-03" in setup
    assert ":TRIGger:GLITch:RANGe 0.897E-06,0.70E-06" in setup
    assert ":TRIGger:GLITch:POLarity NEGative" in setup
    assert ":TRIGger:GLITch:LEVel 1.4,CHAN%d" in setup


def test_the_mask_has_a_region_for_each_pair_of_bits() -> None:
    _, mask = _build_mask(1_000_000, 2_000_000, "L-H", 0.7, 0.8, 0.75)
    numbers = _tokens(mask.split("setup")[0])
    # File type, then per region: its number, 16 vertices, 16 (x, y) pairs.
    assert len(numbers) == 1 + 5 * (2 + 32)
    assert [numbers[1 + 34 * pair] for pair in range(5)] == [1.0, 2.0, 3.0, 4.0, 5.0]


def test_a_region_keeps_out_30_to_80_percent_of_each_bit() -> None:
    lines = _region_lines(1)  # bits 3 and 4: 0.2 to 0.4 of the mask's span
    assert lines[:3] == [
        "/* Bit3,4 */",
        "/* Region Number         */  2",
        "/* Number of vertices    */  16",
    ]
    vertices = [tuple(line.replace(",", " ").split()) for line in lines[3:19]]
    xs = sorted({float(x) for x, _ in vertices})
    assert xs == pytest.approx([0.230, 0.235, 0.275, 0.280, 0.330, 0.335, 0.375, 0.380])
    assert {y for _, y in vertices} == {"0.000", "0.500", "1.000", "MIN"}
    assert vertices[0] == ("0.2300", "0.500")
    assert vertices[1] == ("0.2350", "1.000")


def test_tokens_drop_comments_and_titles_and_same_compares_numbers() -> None:
    a = _tokens('"title" /* note */ :MTES:SCAL:XDEL 2.50E-06\r\n 0.0300, .500')
    assert a == [":MTES:SCAL:XDEL", 2.5e-6, 0.03, 0.5]
    assert same(a, _tokens(":MTES:SCAL:XDEL 2.5E-6 0.03 0.5000"))
    assert not same(a, _tokens(":MTES:SCAL:XDEL 2.6E-6 0.03 0.5"))
    assert not same(a, _tokens(":MTES:SCAL:XDEL 2.5E-6 0.03"))


def test_verify_compares_with_the_files_of_a_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert verify(str(tmp_path)) == 1  # none found
    # Keysight's own arguments: 500k, 75 to 87.5 %, no data-phase tail.
    name, mask = _build_mask(500_000, 4_000_000, "L-H", 0.75, 0.875, 1.0)
    assert name == "CAN-FD(L-H) 500k-4Mbps.msk"
    (tmp_path / name).write_bytes(mask.encode("ascii"))
    capsys.readouterr()
    assert verify(str(tmp_path)) == 0
    assert capsys.readouterr().out == f"OK    {name}\n"
    other = mask.replace("1.75E-06", "1.80E-06")
    assert other != mask
    (tmp_path / name).write_bytes(other.encode("ascii"))
    assert verify(str(tmp_path)) == 1
    assert capsys.readouterr().out == f"DIFF  {name}\n"


@pytest.mark.parametrize(
    "name", ["CAN-FD(X) 500k-2Mbps.msk", "CAN-FD(L-H) 500k-2.5Mbps.msk"]
)
def test_verify_fails_when_no_file_of_the_pattern_is_compared(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    (tmp_path / name).write_text("anything")
    assert verify(str(tmp_path)) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert f"SKIP  {name}: not a name --verify knows" in captured.err
    assert "no Keysight mask files found" in captured.err


def test_verify_skips_an_unknown_name_beside_one_compared(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    name, mask = _build_mask(500_000, 4_000_000, "L-H", 0.75, 0.875, 1.0)
    (tmp_path / name).write_bytes(mask.encode("ascii"))
    (tmp_path / "CAN-FD(X) 500k-2Mbps.msk").write_text("anything")
    assert verify(str(tmp_path)) == 0
    captured = capsys.readouterr()
    assert captured.out == f"OK    {name}\n"
    assert "SKIP  CAN-FD(X) 500k-2Mbps.msk" in captured.err


def test_poll_samples_each_interval_until_the_time_is_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 0.0

    def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    monkeypatch.setattr("time.monotonic", lambda: now)
    monkeypatch.setattr("time.sleep", sleep)
    rows = poll(2.5, 1.0, lambda wall_s: (wall_s, "line"))
    # The last interval is cut short at the end.
    assert rows == [1.0, 2.0, 2.5]


class Blocks:
    """pyvisa's binary-block write, recording each (message, values)."""

    def __init__(self) -> None:
        self.written: list[tuple[str, bytes]] = []

    def write_binary_values(self, message: str, values: bytes, datatype: str) -> None:
        self.written.append((message, values))


def loaded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, start: bool
) -> tuple[FakeScope, str]:
    """upload() a 1M/2M mask to channel 2 of a fake scope with no probe
    identified: the scope, and the mask block it was sent."""
    resource = FakeScope()
    resource.answers |= {
        ":MTESt:ENABle?": "0",
        ":CHANnel2:PROBe:ID?": "NONE",
        ":CHANnel2:PROBe?": "+1.00E+00",
        ":CHANnel2:IMPedance?": "ONEM",
    }
    blocks = Blocks()
    manager = FakeManager(resource)
    monkeypatch.setattr("pyvisa.ResourceManager", lambda _: manager)
    monkeypatch.setattr(KeysightMSO, "message_based", lambda self: blocks)
    _, mask = _build_mask(1_000_000, 2_000_000, "L-H", 0.7, 0.8, 0.75)
    upload(
        "TCPIP::scope::5025::SOCKET",
        mask,
        channel=2,
        impedance="50",
        attenuation=10.0,
        data=2_000_000,
        start=start,
        reset=True,
        collect_s=None,
        stem=tmp_path / "run",
        interval=1.0,
    )
    ((message, block),) = blocks.written
    assert message == ":MTESt:DATA "
    return resource, block.decode("ascii")


def test_upload_holds_the_sequence_line_back_from_the_mask(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource, block = loaded(monkeypatch, tmp_path, start=False)
    # Sent inside the mask, the line wedged the scope.
    assert "TSEQ" not in block
    assert ":RUN\nend_setup" in block
    assert "\r" not in block
    # The channel filled in for the file's placeholder.
    assert "%d" not in block
    assert ":TRIGger:GLITch:SOURce CHAN2" in block
    assert not any("TSEQ" in command for command in resource.written)
    assert "*RST" in resource.written


def test_upload_starts_the_sequence_on_its_own(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    resource, block = loaded(monkeypatch, tmp_path, start=True)
    assert "TSEQ" not in block
    commands = [c for c in resource.written if not c.endswith("?")]
    assert commands[-2:] == [":MTESt:ENABle ON", ":MTES:TSEQ:CAN:FD 2000000"]


def test_main_takes_1m_2m_with_no_sample_points_given(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert run_main(monkeypatch, "1M", "2M", "-o", str(tmp_path)) == 0
    assert list(tmp_path.iterdir())
