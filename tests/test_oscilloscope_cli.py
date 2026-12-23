import argparse
import io
from pathlib import Path

import numpy as np
import pytest

from ee_instruments import oscilloscope_cli
from ee_instruments.sampled import Waveform


def parser(*, samples_required: bool = True) -> argparse.ArgumentParser:
    top = argparse.ArgumentParser()
    verbs = top.add_subparsers(required=True)
    oscilloscope_cli.add_acquire(
        verbs, channels=(1, 2, 3), samples_help="N", samples_required=samples_required
    )
    return top


def records() -> dict[int, Waveform]:
    times = np.array([0.0, 1e-6])
    return {
        1: Waveform(times, np.array([0.5, -0.5])),
        3: Waveform(times, np.array([1.0, 2.0])),
    }


def test_the_channels_default_to_the_first() -> None:
    args = parser().parse_args(["acquire", "--samples", "16"])
    assert oscilloscope_cli.selected_channels(args) == [1]
    args = parser().parse_args(["acquire", "--samples", "16", "--channel", "3"])
    assert oscilloscope_cli.selected_channels(args) == [3]


def test_samples_required_or_not() -> None:
    with pytest.raises(SystemExit):
        parser().parse_args(["acquire"])
    assert parser(samples_required=False).parse_args(["acquire"]).samples is None


def test_a_channel_the_scope_lacks_is_refused() -> None:
    with pytest.raises(SystemExit):
        parser().parse_args(["acquire", "--samples", "16", "--channel", "4"])


def test_write_csv() -> None:
    out = io.StringIO()
    oscilloscope_cli.write_csv(out, records())
    assert out.getvalue().splitlines() == [
        "# revision: abc1234",
        "time_s,channel1_v,channel3_v",
        "0.0,0.5,1.0",
        "1e-06,-0.5,2.0",
    ]


def test_output_refuses_a_file_that_exists(tmp_path: Path) -> None:
    out = tmp_path / "record.csv"
    out.write_text("kept")
    args = parser().parse_args(["acquire", str(out), "--samples", "16"])
    taken = False
    with pytest.raises(FileExistsError), oscilloscope_cli.output(args):
        taken = True
    assert not taken
    assert out.read_text() == "kept"


def test_output_refuses_a_file_it_cannot_make_before_the_record(
    tmp_path: Path,
) -> None:
    args = parser().parse_args(
        ["acquire", str(tmp_path / "none" / "record.csv"), "--samples", "16"]
    )
    taken = False
    with pytest.raises(FileNotFoundError), oscilloscope_cli.output(args):
        taken = True
    assert not taken


def test_output_makes_the_file_before_the_record_and_keeps_it(tmp_path: Path) -> None:
    out = tmp_path / "record.csv"
    args = parser().parse_args(["acquire", str(out), "--samples", "16"])
    with oscilloscope_cli.output(args) as file:
        assert out.exists()
        oscilloscope_cli.write_csv(file, records())
    assert out.read_text().startswith("# revision: abc1234\ntime_s,channel1_v,")


@pytest.mark.parametrize("error", [TimeoutError, KeyboardInterrupt])
def test_output_leaves_no_file_of_a_record_not_taken(
    tmp_path: Path, error: type[BaseException]
) -> None:
    out = tmp_path / "record.csv"
    args = parser().parse_args(["acquire", str(out), "--samples", "16"])
    with pytest.raises(error), oscilloscope_cli.output(args):
        raise error
    assert not out.exists()


def test_output_to_standard_output(capsys: pytest.CaptureFixture[str]) -> None:
    args = parser().parse_args(["acquire", "--samples", "16"])
    with oscilloscope_cli.output(args) as file:
        oscilloscope_cli.write_csv(file, records())
    assert capsys.readouterr().out.startswith("# revision: abc1234\n")
