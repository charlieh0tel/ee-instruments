"""Tests for danl.plot() and hp_8560e's plot-danl, of the measurements
test_danl makes."""

import dataclasses
import re
import sys
from pathlib import Path
from typing import Any

import matplotlib.axes
import pytest
from test_danl import MEASURED, write_danl
from test_phase_noise import NOISE, texts, unopened

from ee_instruments import danl, hp_8560e, phase_noise

# What an SVG of MEASURED says.
TITLE = (
    "Displayed average noise; HP8560E, serial number 3517A01898;"
    " 2026-12-14 20:00:00+00:00"
)


@dataclasses.dataclass(frozen=True, kw_only=True)
class Line:
    """What a call of `Axes.plot()` drew."""

    xs: list[float]
    ys: list[float]
    keywords: dict[str, Any]


def drawn(monkeypatch: pytest.MonkeyPatch) -> list[Line]:
    """Each line and set of marks the plot draws from here on."""
    lines: list[Line] = []
    plot = matplotlib.axes.Axes.plot

    def record(self: matplotlib.axes.Axes, *args: Any, **kwargs: Any) -> Any:
        lines.append(Line(xs=list(args[0]), ys=list(args[1]), keywords=kwargs))
        return plot(self, *args, **kwargs)

    monkeypatch.setattr(matplotlib.axes.Axes, "plot", record)
    return lines


@pytest.mark.parametrize("suffix", phase_noise.PLOT_SUFFIXES)
def test_plot_writes_a_picture(tmp_path: Path, suffix: str) -> None:
    picture = tmp_path / f"danl{suffix}"
    danl.plot(MEASURED, picture, noise=NOISE)
    assert picture.stat().st_size > 1000


def test_the_svg_plot_says_what_was_measured(tmp_path: Path) -> None:
    picture = tmp_path / "danl.svg"
    danl.plot(MEASURED, picture, noise=NOISE)
    said = texts(picture)
    assert picture.read_text(encoding="utf-8").isascii()
    for text in (
        TITLE,
        "By frequency, at a reference level of -60 dBm, 0 dB of attenuation",
        "By reference level; hollow: a bound, clipped or of a residual line",
        "Frequency (Hz)",
        "Reference level (dBm)",
        "Displayed noise (dBm/Hz)",
        "Displayed noise, mean over frequency (dBm/Hz)",
        "1 kHz RBW",
        "specified",
    ):
        assert text in said


def test_with_attenuation_the_levels_are_at_the_mixer(tmp_path: Path) -> None:
    measured = dataclasses.replace(
        MEASURED, settings=dataclasses.replace(MEASURED.settings, attenuation_dB=10)
    )
    picture = tmp_path / "danl.svg"
    danl.plot(measured, picture, noise=NOISE)
    said = texts(picture)
    assert "Mixer level (dBm)" in said
    assert "By mixer level; hollow: a bound, clipped or of a residual line" in said
    assert "Reference level (dBm)" not in said


def test_the_plot_draws_each_reading_and_mean_and_hollows_the_bounds(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """MEASURED through 1 kHz: at -60 dBm, -149.5 at 1 MHz and -153.25 at
    10 MHz, clipped; at -40 dBm, -148.25, of a residual line, and -151.0.
    Each mean has a bound in it, so is a bound."""
    lines = drawn(monkeypatch)
    danl.plot(MEASURED, tmp_path / "danl.svg", noise=NOISE)

    def marks(*, hollow: bool) -> list[tuple[list[float], list[float]]]:
        return [
            (line.xs, line.ys)
            for line in lines
            if line.keywords.get("marker") == "o"
            and (line.keywords.get("markerfacecolor") == "none") is hollow
        ]

    by_frequency, by_level = (
        [line for line in lines if "label" in line.keywords][at] for at in (0, 1)
    )
    assert (by_frequency.xs, by_frequency.ys) == ([1e6, 10e6], [-149.5, -153.25])
    assert by_level.xs == [-60.0, -40.0]
    assert by_level.ys == [
        pytest.approx((-149.5 - 153.25) / 2),
        pytest.approx((-148.25 - 151.0) / 2),
    ]
    assert marks(hollow=False) == [([1e6], [-149.5])]
    assert marks(hollow=True) == [([10e6], [-153.25]), (by_level.xs, by_level.ys)]


def test_the_specified_displayed_noise_is_the_analyzers_own(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Stepping at 10 MHz, from -137.73 dBm/Hz below it to -142.73: the
    specification's, not the measured noise `NOISE` may have."""
    lines = drawn(monkeypatch)
    noise = danl.analyzer_noise(NOISE, MEASURED)
    danl.plot(MEASURED, tmp_path / "danl.svg", noise=noise)
    (specified,) = [line for line in lines if line.keywords.get("label") == "specified"]
    assert specified.xs == [1e6, 10e6]
    assert specified.ys == [
        pytest.approx(-137.73, abs=0.01),
        pytest.approx(-142.73, abs=0.01),
    ]
    assert specified.keywords["drawstyle"] == "steps-post"


def test_the_level_drawn_by_frequency_is_the_one_given(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    lines = drawn(monkeypatch)
    picture = tmp_path / "danl.svg"
    danl.plot(MEASURED, picture, noise=NOISE, reference_level_dBm=-40.0)
    by_frequency = next(line for line in lines if "label" in line.keywords)
    assert by_frequency.ys == [-148.25, -151.0]
    assert "By frequency, at a reference level of -40 dBm, 0 dB of attenuation" in (
        texts(picture)
    )


def test_a_level_not_measured_or_a_plot_of_another_suffix_is_refused(
    tmp_path: Path,
) -> None:
    with pytest.raises(ValueError, match="-50 dBm not measured: -60, -40"):
        danl.plot(
            MEASURED, tmp_path / "danl.svg", noise=NOISE, reference_level_dBm=-50.0
        )
    with pytest.raises(ValueError, match="one of .png .svg"):
        danl.plot(MEASURED, tmp_path / "danl.pdf", noise=NOISE)
    assert not list(tmp_path.iterdir())


def test_cli_plots_a_measurement_over_a_picture_there_without_an_analyzer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unopened(monkeypatch)
    file = write_danl(tmp_path / "danl.json", MEASURED)
    picture = tmp_path / "danl.svg"
    picture.write_text("old", encoding="ascii")
    argv = ["plot-danl", str(file), str(picture), "--reference-level", "-40"]
    assert hp_8560e.main(argv) == 0
    said = texts(picture)
    assert TITLE in said
    assert "By frequency, at a reference level of -40 dBm, 0 dB of attenuation" in said


@pytest.mark.parametrize(
    ("picture", "why"),
    [
        ("danl.json", "the same file as"),
        ("danl.pdf", "one of .png .svg"),
    ],
)
def test_cli_refuses_a_plot_it_cannot_write(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, picture: str, why: str
) -> None:
    unopened(monkeypatch)
    file = write_danl(tmp_path / "danl.json", MEASURED)
    kept = file.read_text(encoding="ascii")
    with pytest.raises(ValueError, match=why):
        hp_8560e.main(["plot-danl", str(file), str(tmp_path / picture)])
    assert file.read_text(encoding="ascii") == kept


def test_cli_refuses_a_file_not_of_the_form(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unopened(monkeypatch)
    file = tmp_path / "danl.json"
    file.write_text('{"format": "another"}', encoding="ascii")
    with pytest.raises(
        ValueError, match=re.escape(f"{file}: not a file of the format")
    ):
        hp_8560e.main(["plot-danl", str(file), str(tmp_path / "danl.svg")])


def test_cli_without_matplotlib_names_the_extra(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unopened(monkeypatch)
    monkeypatch.setitem(sys.modules, "matplotlib.figure", None)
    file = write_danl(tmp_path / "danl.json", MEASURED)
    with pytest.raises(SystemExit) as ended:
        hp_8560e.main(["plot-danl", str(file), str(tmp_path / "danl.png")])
    assert "uv sync --extra plot" in str(ended.value.code)
