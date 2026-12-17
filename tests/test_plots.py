"""Tests of plots: a plot written with the revision that drew it."""

from pathlib import Path

import pytest
from matplotlib.figure import Figure

from ee_instruments import plots, provenance


def test_a_plot_says_the_revision_that_drew_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(provenance, "revision", lambda: "abc1234+dirty")
    figure = Figure()
    figure.add_subplot().plot([1.0, 2.0], [-1.0, -2.0])
    picture = tmp_path / "plot.svg"
    plots.save(figure, picture, dpi=72)
    text = picture.read_text(encoding="utf-8")
    assert "<!-- ee-instruments abc1234+dirty -->" in text
    assert text.isascii()
