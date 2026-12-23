"""canfd_frame_gen: the frame's bits against what the scope decoded and
against a receiver's rules, its timing, its waveform, and its command."""

import pytest
from fake_scope import FakeScope
from fake_scpi import FakeManager

from ee_instruments import canfd_frame_gen
from ee_instruments.canfd_frame_gen import (
    DLC_LEN,
    GRAY,
    IDLE_BITS,
    MAX_POINTS,
    Frame,
    _crc17,
    _durations_ps,
    _frame_bits,
    _frame_values,
    _sample_period,
    waveform,
)

# The command's default frame: ID 0x123, eight bytes.
DEFAULT_ID = 0x123
DEFAULT_PAYLOAD = bytes(range(1, 9))
# Its CRC as an MSO-X 4054A's decoder showed it (canfd_monitoring.md).
DEFAULT_CRC = 0x16F50
# The points of its waveform at 1M/2M, which the scope took
# (canfd_eye_testing.md).
DEFAULT_POINTS = 3940
# Bits from SOF through the reserved bit, before BRS.
ARBITRATION_BITS = 16
# Stuff count and parity, then the CRC.
STUFF_COUNT_BITS = 4
CRC_BITS = 17


def number(bits: list[int]) -> int:
    return int("".join(map(str, bits)), 2)


def receive(levels: list[int]) -> tuple[int, bytes, int]:
    """Read a frame as a receiver does: (ID, payload, CRC).  Asserts the
    stuff rule up to the end of the data field (no stuff bit after its last
    bit, where the fixed stuff bit stands), each fixed stuff bit, the
    stuff count and its parity, the CRC, and the bits after it."""
    position = 0
    raw: list[int] = []  # destuffed
    checked: list[int] = []  # what the CRC covers
    run_bit, run, stuffed = -1, 0, 0

    def take(count: int, *, last: bool = False) -> None:
        nonlocal position, run_bit, run, stuffed
        for left in reversed(range(count)):
            bit = levels[position]
            position += 1
            raw.append(bit)
            checked.append(bit)
            run = run + 1 if bit == run_bit else 1
            run_bit = bit
            if run == 5 and not (last and left == 0):
                stuff = levels[position]
                position += 1
                assert stuff == 1 - bit, "stuff bit of the same level"
                checked.append(stuff)
                stuffed += 1
                run_bit, run = stuff, 1

    take(ARBITRATION_BITS + 2 + 3)  # through BRS, ESI and three DLC bits
    assert raw[0] == 0, "SOF"
    assert raw[12:16] == [0, 0, 1, 0], "RRS, IDE, FDF, res"
    # The DLC's last bit ends the field before the CRC if there is no data.
    length = DLC_LEN[number([*raw[18:21], levels[position]])]
    take(1, last=length == 0)
    take(8 * length, last=True)
    tail: list[int] = []
    for i in range(STUFF_COUNT_BITS + CRC_BITS):
        if i % 4 == 0:
            assert levels[position] == 1 - levels[position - 1], "fixed stuff bit"
            position += 1
        tail.append(levels[position])
        position += 1
    count, parity = tail[:3], tail[3]
    assert number(count) == GRAY[stuffed % 8], "stuff count"
    assert (sum(count) + parity) % 2 == 0, "stuff count parity"
    crc = number(tail[STUFF_COUNT_BITS:])
    assert crc == _crc17(checked + tail[:STUFF_COUNT_BITS]), "CRC"
    assert levels[position:] == [1, 0, 1] + [1] * 7, "delimiters, ACK, EOF"
    payload = bytes(number(raw[22 + 8 * i : 30 + 8 * i]) for i in range(length))
    return number(raw[1:12]), payload, crc


def test_the_default_frame_has_the_crc_the_scope_decoded() -> None:
    levels, tags = _frame_bits(DEFAULT_ID, DEFAULT_PAYLOAD)
    assert receive(levels) == (DEFAULT_ID, DEFAULT_PAYLOAD, DEFAULT_CRC)
    assert len(levels) == len(tags) == 131


@pytest.mark.parametrize(
    ("can_id", "payload"),
    [
        (0x000, bytes(7) + b"\x55"),  # stuff bits from the arbitration field on
        (0x7FF, b"\xff" * 7 + b"\xaa"),
        (0x555, b"\xaa"),
        (0x0F0, b"\x00\xff\x00\xff\x0f\xf0\x00\x00\x00\x00\x00\x55"),
        (0x123, b""),
        (0x7C1, b"\xf8\x3e\x0f\x83\xe0\xf8\x3e\x0f" * 2),
        # A run of five ends the data field: the scope decoded each of
        # these, played by the wavegen, without an error.
        (0x123, b"\x55\x1f"),
        (0x123, b"\x55\x20"),
        (0x123, b"\x55\xf0"),
        (0x123, b"\x00\x00"),
    ],
)
def test_a_frame_reads_back_by_a_receivers_rules(can_id: int, payload: bytes) -> None:
    levels, _ = _frame_bits(can_id, payload)
    read_id, read_payload, _ = receive(levels)
    assert (read_id, read_payload) == (can_id, payload)


@pytest.mark.parametrize("length", [9, 17, 20, 64])
def test_a_payload_the_crc_17_does_not_cover_is_refused(length: int) -> None:
    with pytest.raises(ValueError, match="CRC-17"):
        _frame_bits(DEFAULT_ID, bytes(length))


def test_tags_time_each_bit() -> None:
    levels, tags = _frame_bits(DEFAULT_ID, DEFAULT_PAYLOAD)
    assert tags[:ARBITRATION_BITS] == ["n"] * ARBITRATION_BITS
    assert tags[ARBITRATION_BITS] == "brs"
    crc_delimiter = tags.index("crcdel")
    assert set(tags[ARBITRATION_BITS + 1 : crc_delimiter]) == {"d"}
    assert tags[crc_delimiter + 1 :] == ["n"] * 9
    assert levels[ARBITRATION_BITS] == 1  # BRS recessive: the rate switches
    assert levels[ARBITRATION_BITS + 1] == 0  # ESI dominant: error active


def test_esi_recessive_and_no_rate_switch() -> None:
    levels, _ = _frame_bits(DEFAULT_ID, DEFAULT_PAYLOAD, esi=1)
    assert levels[ARBITRATION_BITS + 1] == 1
    levels, tags = _frame_bits(DEFAULT_ID, DEFAULT_PAYLOAD, brs=0)
    assert levels[ARBITRATION_BITS] == 0
    assert tags == _frame_bits(DEFAULT_ID, DEFAULT_PAYLOAD)[1]


def test_without_a_rate_switch_every_bit_has_the_nominal_time() -> None:
    assert _durations_ps(1e6, 2e6, 0.75, 0.75, switch=False) == dict.fromkeys(
        ("n", "d", "brs", "crcdel"), 1_000_000
    )
    assert _durations_ps(1e6, 2e6, 0.75, 0.75, brs_ns=800, switch=False)["brs"] == (
        1_000_000
    )
    # A data rate that gives no whole picoseconds is not used.
    assert _durations_ps(1e6, 3e6, 0.75, 0.75, switch=False)["d"] == 1_000_000


def test_bit_times_switch_at_the_sample_points() -> None:
    assert _durations_ps(1e6, 2e6, 0.75, 0.75) == {
        "n": 1_000_000,
        "d": 500_000,
        "brs": 875_000,  # 75 % of a nominal bit and 25 % of a data bit
        "crcdel": 625_000,  # 75 % of a data bit and 25 % of a nominal bit
    }
    assert _durations_ps(500e3, 5e6, 0.8, 0.7)["brs"] == 1_660_000
    assert _durations_ps(1e6, 2e6, 0.75, 0.75, brs_ns=800)["brs"] == 800_000


def test_bit_times_of_a_fraction_of_a_picosecond_are_refused() -> None:
    with pytest.raises(ValueError, match="whole picoseconds"):
        _durations_ps(1e6, 3e6, 0.75, 0.75)


def frame(
    payload: bytes = DEFAULT_PAYLOAD,
    *,
    dominant_v: float = 2.0,
    edge_ps: int = 0,
    rise_ps: int = 0,
) -> Frame:
    """A frame at 1M/2M, sampled at 75 %."""
    levels, tags = _frame_bits(DEFAULT_ID, payload)
    return {
        "id": DEFAULT_ID,
        "fb": levels,
        "tags": tags,
        "dur": _durations_ps(1e6, 2e6, 0.75, 0.75),
        "edge_ps": edge_ps,
        "rise_ps": rise_ps,
        "dominant_v": dominant_v,
    }


def test_the_default_waveform_is_the_one_the_scope_took() -> None:
    values, period = waveform([frame()])
    assert (len(values), period) == (DEFAULT_POINTS, 25_000)
    assert set(values) == {-1.0, 1.0}
    one = frame()
    # Each bit for its time, then the idle, recessive.
    bits = sum(one["dur"][tag] for tag in one["tags"]) // period
    assert values[bits:] == [-1.0] * (IDLE_BITS * 1_000_000 // period)
    assert values[: 1_000_000 // period] == [1.0] * 40  # SOF, dominant


def test_a_weaker_sender_is_scaled_to_the_strongest() -> None:
    strong, weak = frame(b"\x01"), frame(b"\x01", dominant_v=1.5)
    values, _ = waveform([strong, weak], dip_at=(0, 100))
    half = len(values) // 2
    assert max(values[:half]) == 1.0
    assert max(values[half:]) == pytest.approx(0.5)  # 1.5 V of 2 V, on -1..1
    assert min(values) == -1.0


def test_a_dip_sits_in_its_data_phase_bit() -> None:
    one = frame()
    period = _sample_period([one], (40, 60))
    clean = _frame_values(one, period, (), (40, 60), 2.0)
    dipped = _frame_values(one, period, {1}, (40, 60), 2.0)
    changed = [i for i, (a, b) in enumerate(zip(clean, dipped, strict=True)) if a != b]
    # ESI, the first data-phase bit, follows 16 nominal bits and BRS.
    esi = (16 * 1_000_000 + 875_000) // period
    per_bit = 500_000 // period
    assert changed == list(range(esi + 2 * per_bit // 5, esi + 3 * per_bit // 5))
    # 0.6 V of 2 V, on -1..1.
    assert [dipped[i] for i in changed] == pytest.approx([-0.4] * len(changed))


def test_an_edge_ramps_from_dominant_to_recessive() -> None:
    one = frame(edge_ps=100_000)
    period = _sample_period([one], (40, 60))
    values = _frame_values(one, period, (), (40, 60), 2.0)
    recessive = one["fb"].index(1)  # the first recessive bit, after SOF
    start = recessive * 1_000_000 // period
    steps = 100_000 // period
    ramp = values[start : start + steps + 1]
    assert ramp[0] == 1.0
    assert ramp[-1] == -1.0
    assert ramp == sorted(ramp, reverse=True)
    assert len(set(ramp)) == steps + 1


def test_frames_that_need_too_many_points_are_refused() -> None:
    slow = frame()
    slow["dur"] = _durations_ps(500e3, 2e6, 0.75, 0.75)
    with pytest.raises(ValueError, match=f"more than {MAX_POINTS}"):
        waveform([slow])


def run(monkeypatch: pytest.MonkeyPatch, *arguments: str) -> int:
    monkeypatch.setattr("sys.argv", ["canfd_frame_gen", *arguments])
    return canfd_frame_gen.main()


@pytest.mark.parametrize("dominant", ["0", "-2"])
def test_a_dominant_level_not_above_zero_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    dominant: str,
) -> None:
    with pytest.raises(SystemExit):
        run(monkeypatch, "1M", "2M", "--dominant", dominant)
    assert "--dominant must be above 0 V" in capsys.readouterr().err


def test_the_command_prints_the_frame(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(monkeypatch, "1M", "2M") == 0
    bits, tags, summary = capsys.readouterr().out.splitlines()
    levels, _ = _frame_bits(DEFAULT_ID, DEFAULT_PAYLOAD)
    assert bits == "".join(map(str, levels))
    assert tags.startswith("n" * 16 + "b" + "d")
    assert summary == (
        "131 bits, BRS 875 ns, CRC delimiter 625 ns, 3940 points at 25 ns"
    )


def test_bad_crc_flips_the_last_crc_bit_alone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(monkeypatch, "1M", "2M", "--bad-crc") == 0
    bits = capsys.readouterr().out.splitlines()[0]
    levels, tags = _frame_bits(DEFAULT_ID, DEFAULT_PAYLOAD)
    differing = [
        i for i, (a, b) in enumerate(zip(bits, levels, strict=True)) if int(a) != b
    ]
    assert differing == [tags.index("crcdel") - 1]


def test_no_brs_prints_every_bit_at_the_nominal_rate(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(monkeypatch, "1M", "2M", "--no-brs") == 0
    bits, tags, summary = capsys.readouterr().out.splitlines()
    levels, _ = _frame_bits(DEFAULT_ID, DEFAULT_PAYLOAD, brs=0)
    assert bits == "".join(map(str, levels))
    assert tags == "n" * len(levels)
    assert summary.startswith(f"{len(levels)} bits, BRS 1000 ns, CRC delimiter 1000 ns")


def test_bad_crc_without_a_rate_switch_flips_the_last_crc_bit_alone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(monkeypatch, "1M", "2M", "--no-brs", "--bad-crc") == 0
    bits = capsys.readouterr().out.splitlines()[0]
    levels, tags = _frame_bits(DEFAULT_ID, DEFAULT_PAYLOAD, brs=0)
    differing = [
        i for i, (a, b) in enumerate(zip(bits, levels, strict=True)) if int(a) != b
    ]
    assert differing == [tags.index("crcdel") - 1]


def test_a_dip_without_a_rate_switch_sits_in_the_same_bit() -> None:
    levels, tags = _frame_bits(DEFAULT_ID, DEFAULT_PAYLOAD, brs=0)
    one = frame()
    one["fb"], one["tags"] = levels, tags
    one["dur"] = _durations_ps(1e6, 2e6, 0.75, 0.75, switch=False)
    period = _sample_period([one], (40, 60))
    clean = _frame_values(one, period, (), (40, 60), 2.0)
    dipped = _frame_values(one, period, {1}, (40, 60), 2.0)
    changed = [i for i, (a, b) in enumerate(zip(clean, dipped, strict=True)) if a != b]
    # ESI follows 16 nominal bits and BRS, each a nominal bit long.
    esi = 17 * 1_000_000 // period
    per_bit = 1_000_000 // period
    assert changed == list(range(esi + 2 * per_bit // 5, esi + 3 * per_bit // 5))


@pytest.fixture
def scope(monkeypatch: pytest.MonkeyPatch) -> FakeScope:
    """A scope the command opens, its mask test off, its generator at the
    scope's 0.5 Vpp sine."""
    resource = FakeScope()
    resource.answers[":MTESt:ENABle?"] = "0"
    resource.answers[":WGEN:VOLTage:LOW?"] = "-2.5E-01"
    manager = FakeManager(resource)
    monkeypatch.setattr("pyvisa.ResourceManager", lambda _: manager)
    return resource


RESOURCE = "TCPIP::scope::5025::SOCKET"


@pytest.mark.parametrize(
    ("polarity", "low", "high", "sof"),
    [("H-L", "0.0", "2.0", "1"), ("L-H", "-2.0", "0.0", "-1")],
)
def test_the_command_plays_the_frame_at_the_polarity(
    monkeypatch: pytest.MonkeyPatch,
    scope: FakeScope,
    polarity: str,
    low: str,
    high: str,
    sof: str,
) -> None:
    assert (
        run(monkeypatch, "1M", "2M", "--polarity", polarity, "--resource", RESOURCE)
        == 0
    )
    data = next(c for c in scope.written if c.startswith(":WGEN:ARBitrary:DATA "))
    points = data.split(" ", 1)[1].split(",")
    assert len(points) == DEFAULT_POINTS
    assert points[0] == sof  # SOF, dominant: the high level, or the low one
    assert f":WGEN:VOLTage:LOW {low}" in scope.written
    assert f":WGEN:VOLTage:HIGH {high}" in scope.written
    # The frame and its idle, 3940 points of 25 ns, repeated.
    frequency = next(c for c in scope.written if c.startswith(":WGEN:FREQuency "))
    assert float(frequency.split()[1]) == pytest.approx(1e12 / (3940 * 25_000))
    assert ":WGEN:OUTPut ON" in scope.written


def test_off_turns_the_mask_test_off_before_the_generator(
    monkeypatch: pytest.MonkeyPatch, scope: FakeScope
) -> None:
    scope.answers[":MTESt:ENABle?"] = "1"
    assert run(monkeypatch, "1M", "2M", "--off", "--resource", RESOURCE) == 0
    commands = [c for c in scope.written if not c.endswith("?")]
    assert commands == [":MTESt:ENABle OFF", ":WGEN:OUTPut OFF"]


def test_a_run_of_five_ending_the_data_field_gets_no_stuff_bit() -> None:
    levels, _ = _frame_bits(DEFAULT_ID, b"\x55\x1f")
    stuffed, _ = _frame_bits(DEFAULT_ID, b"\x55\x1e")
    # 0x1E ends 11110: nothing to stuff either, so the frames are as long.
    assert len(levels) == len(stuffed)
