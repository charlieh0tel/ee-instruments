"""canfd_frame_gen: its command."""

import pytest

from ee_instruments import canfd_frame_gen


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
