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


def test_write_records_refuses_a_file_that_exists(tmp_path: Path) -> None:
    out = tmp_path / "record.csv"
    out.write_text("kept")
    args = parser().parse_args(["acquire", str(out), "--samples", "16"])
    with pytest.raises(FileExistsError):
        oscilloscope_cli.write_records(args, records())
    assert out.read_text() == "kept"


def test_write_records_to_standard_output(capsys: pytest.CaptureFixture[str]) -> None:
    args = parser().parse_args(["acquire", "--samples", "16"])
    oscilloscope_cli.write_records(args, records())
    assert capsys.readouterr().out.startswith("# revision: abc1234\n")
