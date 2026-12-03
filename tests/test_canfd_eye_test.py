import argparse
import random
from pathlib import Path

import pytest

from ee_instruments import canfd_eye_test
from ee_instruments.canfd_eye_test import (
    Window,
    brs_window,
    parse_rate,
    parse_window,
    rate_label,
    save_run,
    window_conflict,
)
from ee_instruments.canfd_frame_gen import durations_ps, frame_bits

PS_PER_S = 1e12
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
    durations = durations_ps(nominal, data, sp, dsp)
    widths = set()
    for _ in range(FRAMES):
        payload = bytes(rng.randrange(256) for _ in range(8))
        levels, tags = frame_bits(rng.randrange(0x800), payload)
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
    conflict = window_conflict(*bus, window)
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
    assert window_conflict(*bus, window) is None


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
    conflict = window_conflict(1e6, 2e6, 0.7, 0.8, 0.75, window)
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
        run_main(monkeypatch, "500k", "2M", "-o", str(tmp_path))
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


def test_save_run_writes_the_rows_before_the_screenshot(tmp_path: Path) -> None:
    def unanswered() -> bytes:
        raise TimeoutError(":DISP:DATA?")

    stem = tmp_path / "CAN-FD(L-H) 1M-2.5Mbps-run"
    with pytest.raises(TimeoutError):
        save_run(stem, ["a", "b"], [(1, 2)], unanswered)
    assert [path.name for path in tmp_path.iterdir()] == [f"{stem.name}.csv"]
    assert (tmp_path / f"{stem.name}.csv").read_text() == "a,b\n1,2\n"


def test_save_run_does_not_overwrite(tmp_path: Path) -> None:
    stem = tmp_path / "run"
    save_run(stem, ["a"], [(1,)], lambda: b"png")
    assert (tmp_path / "run.png").read_bytes() == b"png"
    with pytest.raises(FileExistsError):
        save_run(stem, ["a"], [(2,)], lambda: b"other")
