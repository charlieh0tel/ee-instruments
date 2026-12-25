import argparse
from pathlib import Path
from typing import Self

import pytest
from test_noise_marker import NOISE_READINGS, Noisy
from test_spectrum_analyzer import Analyzer as Plain
from test_spectrum_analyzer import Normalizing, Tracking

from ee_instruments import spectrum_analyzer_cli
from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    CenterSpan,
    Detector,
    MarkerState,
    NoTrackingGenerator,
    SpectrumAnalyzer,
    StartStop,
    Sweep,
    SweepState,
    Trace,
)


class Analyzer(SpectrumAnalyzer):
    """A model that records what it is told."""

    FREQUENCY_RANGE_HZ = (0.0, 1e9)
    MIN_SPAN_HZ = 100.0
    REFERENCE_LEVEL_RANGE_DBM = (-100.0, 30.0)
    DETECTORS = (Detector.NORMAL, Detector.SAMPLE)
    ATTENUATIONS_DB = (0, 10, 20)
    RESOLUTION_BANDWIDTHS_HZ = (1e3, 3e3)
    VIDEO_BANDWIDTHS_HZ = (1e3, 3e3)
    DIVISIONS_DB = (1, 10)
    SWEEP_TIME_RANGE_S = (0.05, 100.0)
    ZERO_SPAN_SWEEP_TIME_RANGE_S = (50e-6, 6000.0)

    def __init__(self) -> None:
        # What it was told, in order.
        self.calls: list[tuple[object, ...]] = []

    def open(self) -> Self:
        self.calls.append(("open",))
        return self

    def close(self) -> None:
        self.calls.append(("close",))

    def preset(self) -> None:
        self.calls.append(("preset",))

    def _set_sweep(self, sweep: Sweep) -> None:
        self.calls.append(("sweep", sweep))

    def sweep(self) -> SweepState:
        raise NotImplementedError

    def take_sweep(self, *, timeout_s: float | None = None) -> None:
        self.calls.append(("take", timeout_s))

    def find_peak(self) -> MarkerState:
        self.calls.append(("peak",))
        return self._marker(300e6)

    def _marker(self, frequency_hz: float) -> MarkerState:
        return MarkerState(
            frequency_hz=frequency_hz, amplitude=-10.5, unit=AmplitudeUnit.DBM
        )

    def read_marker(self, *, frequency_hz: float) -> MarkerState:
        self.calls.append(("marker", frequency_hz))
        return self._marker(frequency_hz)

    def read_noise_marker(self, *, frequency_hz: float) -> MarkerState:
        self.calls.append(("noise marker", frequency_hz))
        return self._marker(frequency_hz)

    def trace(self) -> Trace:
        self.calls.append(("trace",))
        return Trace(
            start_hz=1e6,
            stop_hz=3e6,
            amplitudes=(-50.0, -20.0, -51.5),
            unit=AmplitudeUnit.DBM,
        )


def run(*argv: str, analyzer: Analyzer | None = None) -> list[tuple[object, ...]]:
    """Parse and run a core verb on the analyzer as a command's `main`
    does: what the verb refuses before opening, then its act; what the
    analyzer was told."""
    analyzer = analyzer or Analyzer()
    parser = argparse.ArgumentParser()
    spectrum_analyzer_cli.add_verbs(parser.add_subparsers(required=True), Analyzer)
    args = parser.parse_args(argv)
    check: spectrum_analyzer_cli.Check | None = vars(args).get("check_analyzer")
    if check is not None:
        check(analyzer, args)
    with analyzer:
        args.act(analyzer, args)
    return analyzer.calls


def marker_arguments(*argv: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    spectrum_analyzer_cli.add_verbs(parser.add_subparsers(required=True), Analyzer)
    return parser.parse_args(["marker", *argv])


def test_add_verbs_adds_the_core_verbs_and_returns_their_parsers() -> None:
    parser = argparse.ArgumentParser()
    added = spectrum_analyzer_cli.add_verbs(parser.add_subparsers(), Analyzer)
    assert tuple(added) == spectrum_analyzer_cli.VERBS


def test_sweep_sets_takes_and_prints_the_peak(
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls = run("sweep", "--center", "300M", "--span", "1M", "--timeout", "5")
    sweep = Sweep(
        frequency=CenterSpan(center_hz=300e6, span_hz=1e6),
        reference_level_dBm=0.0,
        detector=Detector.NORMAL,
    )
    assert calls == [("open",), ("sweep", sweep), ("take", 5.0), ("peak",), ("close",)]
    assert capsys.readouterr().out == "300000000.0 Hz -10.5 dBm\n"


def test_sweep_takes_every_setting() -> None:
    calls = run(
        "sweep",
        "--start",
        "1M",
        "--stop",
        "2M",
        "--reference-level",
        "-20",
        "--detector",
        "sample",
        "--attenuation",
        "10",
        "--rbw",
        "1k",
        "--vbw",
        "3k",
        "--sweep-time",
        "2",
    )
    assert calls[1] == (
        "sweep",
        Sweep(
            frequency=StartStop(start_hz=1e6, stop_hz=2e6),
            reference_level_dBm=-20.0,
            detector=Detector.SAMPLE,
            attenuation_dB=10,
            resolution_bandwidth_hz=1e3,
            video_bandwidth_hz=3e3,
            sweep_time_s=2.0,
        ),
    )
    assert calls[2] == ("take", None)


@pytest.mark.parametrize(
    "arguments",
    [["--center", "300e6"], ["--start", "1e6", "--span", "1e6"], []],
)
def test_sweep_needs_one_pair_of_frequencies(arguments: list[str]) -> None:
    analyzer = Analyzer()
    with pytest.raises(ValueError, match="--center and --span"):
        run("sweep", *arguments, analyzer=analyzer)
    assert analyzer.calls == []


@pytest.mark.parametrize(
    ("arguments", "match"),
    [
        (["--center", "2G", "--span", "1M"], "not within"),
        (["--center", "300M", "--span", "1M", "--attenuation", "5"], "attenuation"),
        (["--center", "300M", "--span", "1M", "--rbw", "2k"], "resolution bandwidth"),
    ],
)
def test_a_sweep_outside_the_models_limits_is_refused_before_opening(
    arguments: list[str], match: str
) -> None:
    analyzer = Analyzer()
    with pytest.raises(ValueError, match=match):
        run("sweep", *arguments, analyzer=analyzer)
    assert analyzer.calls == []


def test_sweep_takes_only_the_models_detectors(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        run("sweep", "--center", "300M", "--span", "1M", "--detector", "positive-peak")
    assert "argument --detector: invalid choice" in capsys.readouterr().err


def test_peak_prints_the_highest_point(capsys: pytest.CaptureFixture[str]) -> None:
    assert run("peak") == [("open",), ("peak",), ("close",)]
    assert capsys.readouterr().out == "300000000.0 Hz -10.5 dBm\n"


def test_marker_prints_the_trace_or_the_noise_at_a_frequency(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert run("marker", "100M")[1] == ("marker", 100e6)
    assert capsys.readouterr().out == "100000000.0 Hz -10.5 dBm\n"
    assert run("marker", "100M", "--noise")[1] == ("noise marker", 100e6)
    assert capsys.readouterr().out == "100000000.0 Hz -10.5 dBm/Hz\n"


def test_marker_noise_count_prints_the_mean_the_count_and_the_spread(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with Noisy(*NOISE_READINGS) as analyzer:
        args = marker_arguments("100M", "--noise", "--count", "10")
        args.check_analyzer(analyzer, args)
        args.act(analyzer, args)
    assert capsys.readouterr().out.splitlines() == [
        "100000000.0 Hz -145.82 dBm/Hz",
        "count 10",
        "standard deviation 5.57 dB",
    ]


def test_marker_noise_count_of_one_has_no_spread(
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls = run("marker", "100M", "--noise", "--count", "1")
    assert calls[1:-1] == [("take", None), ("noise marker", 100e6)]
    assert capsys.readouterr().out.splitlines() == [
        "100000000.0 Hz -10.5 dBm/Hz",
        "count 1",
        "standard deviation none",
    ]


@pytest.mark.parametrize(
    ("arguments", "match"),
    [
        (["--count", "3"], "give --noise"),
        (["--noise", "--count", "0"], "fewer than 1"),
    ],
)
def test_a_count_without_noise_or_below_one_is_refused_before_opening(
    arguments: list[str], match: str
) -> None:
    analyzer = Analyzer()
    with pytest.raises(ValueError, match=match):
        run("marker", "100M", *arguments, analyzer=analyzer)
    assert analyzer.calls == []


def test_a_marker_outside_the_models_frequencies_is_refused_before_opening() -> None:
    analyzer = Analyzer()
    with pytest.raises(ValueError, match="marker"):
        run("marker", "2G", analyzer=analyzer)
    assert analyzer.calls == []


def test_trace_writes_csv_to_standard_output_or_a_file(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    text = (
        "frequency_hz,amplitude_dBm\n"
        "1000000.0,-50.0\n2000000.0,-20.0\n3000000.0,-51.5\n"
    )
    run("trace")
    assert capsys.readouterr().out == text
    run("trace", str(tmp_path / "trace.csv"))
    assert (tmp_path / "trace.csv").read_text() == text
    assert capsys.readouterr().out == ""


def parse(*argv: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    spectrum_analyzer_cli.add_tracking_generator(parser.add_subparsers())
    return parser.parse_args([spectrum_analyzer_cli.TRACKING_GENERATOR_VERB, *argv])


def test_the_verb_takes_a_state_and_by_default_no_level() -> None:
    args = parse("on")
    assert (args.state, args.level) == ("on", None)
    assert parse("off", "--level", "-5").level == -5.0


@pytest.mark.parametrize("argv", [(), ("up",), ("--level", "-5")])
def test_the_verb_needs_on_or_off(argv: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit):
        parse(*argv)


def test_a_level_out_of_range_is_refused_before_opening() -> None:
    with pytest.raises(ValueError, match="tracking generator level 1.0 dBm"):
        spectrum_analyzer_cli.check_tracking_generator(
            Tracking(fitted=False), parse("on", "--level", "1")
        )
    spectrum_analyzer_cli.check_tracking_generator(
        Tracking(fitted=False), parse("on", "--level", "0")
    )


def test_a_level_for_a_model_without_one_is_refused_before_opening() -> None:
    with pytest.raises(NoTrackingGenerator):
        spectrum_analyzer_cli.check_tracking_generator(
            Plain(), parse("off", "--level", "0")
        )
    # With no level there is nothing to check: the analyzer refuses.
    spectrum_analyzer_cli.check_tracking_generator(Plain(), parse("off"))


@pytest.mark.parametrize(
    ("argv", "sent"),
    [
        (("on",), [("on", True)]),
        (("off",), [("on", False)]),
        (("on", "--level", "-5"), [("level", -5.0), ("on", True)]),
        (("off", "--level", "-5"), [("on", False), ("level", -5.0)]),
    ],
)
def test_the_level_is_set_before_on_and_after_off(
    argv: tuple[str, ...], sent: list[tuple[str, object]]
) -> None:
    analyzer = Tracking(fitted=True)
    spectrum_analyzer_cli.set_tracking_generator(analyzer, parse(*argv))
    assert analyzer.sent == sent


def test_an_analyzer_without_one_refuses_the_verb() -> None:
    analyzer = Tracking(fitted=False)
    with pytest.raises(NoTrackingGenerator):
        spectrum_analyzer_cli.set_tracking_generator(
            analyzer, parse("on", "--level", "-5")
        )
    assert analyzer.sent == []


def test_the_state_is_printed_a_value_a_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    spectrum_analyzer_cli.print_tracking_generator(Tracking(fitted=True))
    assert capsys.readouterr().out.splitlines() == [
        "tracking_generator_on: True",
        "tracking_generator_level_dBm: -20.0",
    ]


def test_nothing_is_printed_for_an_analyzer_without_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    spectrum_analyzer_cli.print_tracking_generator(Tracking(fitted=False))
    spectrum_analyzer_cli.print_tracking_generator(Plain())
    assert capsys.readouterr().out == ""


def more(*argv: str) -> argparse.Namespace:
    """Parse a power-offset, store-thru or normalize command."""
    parser = argparse.ArgumentParser()
    verbs = parser.add_subparsers(required=True)
    spectrum_analyzer_cli.add_power_offset(verbs)
    added = spectrum_analyzer_cli.add_normalization(verbs, Normalizing)
    assert tuple(added) == spectrum_analyzer_cli.NORMALIZATION_VERBS
    return parser.parse_args(argv)


def test_power_offset_sets_the_offset_checked_before_opening() -> None:
    analyzer = Normalizing(fitted=True)
    args = more(spectrum_analyzer_cli.POWER_OFFSET_VERB, "-3")
    args.check_analyzer(analyzer, args)
    args.act(analyzer, args)
    assert analyzer.sent == [("offset", -3.0)]
    args = more("power-offset", "101")
    with pytest.raises(ValueError, match="tracking generator offset 101.0 dB"):
        args.check_analyzer(analyzer, args)
    with pytest.raises(NoTrackingGenerator):
        args.check_analyzer(Tracking(fitted=True), args)


def test_store_thru_stores_the_trace_then_sweeps() -> None:
    analyzer = Normalizing(fitted=True)
    args = more("store-thru")
    args.act(analyzer, args)
    assert analyzer.sent == [("thru", None), ("sweep", None)]
    assert "check_analyzer" not in vars(args)


@pytest.mark.parametrize(
    ("argv", "sent"),
    [
        (("on",), [("normalize", True), ("sweep", None), ("at limit", None)]),
        (("off",), [("normalize", False), ("sweep", None)]),
        (
            ("on", "--reference-level", "-10", "--reference-position", "50"),
            [
                ("reference", (-10.0, 50.0)),
                ("normalize", True),
                ("sweep", None),
                ("at limit", None),
            ],
        ),
        (
            ("off", "--reference-position", "100"),
            [("normalize", False), ("sweep", None), ("reference", (None, 100.0))],
        ),
    ],
)
def test_normalize_sets_the_reference_before_on_and_after_off(
    argv: tuple[str, ...], sent: list[tuple[str, object]]
) -> None:
    analyzer = Normalizing(fitted=True)
    # On to be turned off, off to be turned on.
    analyzer.normalized = argv[0] == "off"
    args = more("normalize", *argv)
    args.check_analyzer(analyzer, args)
    args.act(analyzer, args)
    assert analyzer.sent == sent


@pytest.mark.parametrize("state", ["on", "off"])
def test_normalize_already_so_sets_nothing_and_takes_no_sweep(state: str) -> None:
    analyzer = Normalizing(fitted=True)
    analyzer.normalized = state == "on"
    args = more("normalize", state)
    args.act(analyzer, args)
    assert analyzer.sent == ([("at limit", None)] if state == "on" else [])


@pytest.mark.parametrize(
    ("option", "reference"),
    [
        (("--reference-level", "0"), (0.0, None)),
        (("--reference-position", "0"), (None, 0.0)),
    ],
)
def test_normalize_sweeps_after_a_reference_set_while_on(
    option: tuple[str, ...], reference: tuple[float | None, float | None]
) -> None:
    analyzer = Normalizing(fitted=True)
    analyzer.normalized = True
    args = more("normalize", "on", *option)
    args.act(analyzer, args)
    assert analyzer.sent == [
        ("reference", reference),
        ("sweep", None),
        ("at limit", None),
    ]


@pytest.mark.parametrize(
    ("state", "at_limit", "warned"),
    [("on", True, True), ("on", False, False), ("off", True, False)],
)
def test_normalize_on_warns_of_a_trace_at_the_limit_and_leaves_it(
    capsys: pytest.CaptureFixture[str], state: str, at_limit: bool, warned: bool
) -> None:
    analyzer = Normalizing(fitted=True)
    analyzer.normalized = state == "off"
    analyzer.at_limit = at_limit
    args = more("normalize", state)
    args.act(analyzer, args)
    assert analyzer.normalized is (state == "on")
    printed = capsys.readouterr()
    assert printed.out == ""
    warning = f"warning: {spectrum_analyzer_cli.AT_LIMIT}\n"
    assert printed.err == (warning if warned else "")


def test_normalize_refuses_a_reference_out_of_range_before_opening(
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = more("normalize", "on", "--reference-position", "101")
    with pytest.raises(ValueError, match="101.0 percent"):
        args.check_analyzer(Normalizing(fitted=True), args)
    with pytest.raises(SystemExit):
        more("normalize", "--help")
    assert "--reference-position PERCENT" in capsys.readouterr().out


def test_the_offset_and_the_normalization_are_printed_for_status(
    capsys: pytest.CaptureFixture[str],
) -> None:
    analyzer = Normalizing(fitted=True)
    analyzer.normalized = True
    spectrum_analyzer_cli.print_tracking_generator(analyzer)
    spectrum_analyzer_cli.print_normalization(analyzer)
    assert capsys.readouterr().out.splitlines() == [
        "tracking_generator_on: True",
        "tracking_generator_level_dBm: -20.0",
        "tracking_generator_offset_dB: 3.0",
        "normalization_on: True",
        "normalization_reference_level_dB: 0.0",
        "normalization_reference_position: 100.0",
    ]
    spectrum_analyzer_cli.print_normalization(Tracking(fitted=True))
    assert capsys.readouterr().out == ""


def test_a_negative_zero_is_printed_as_zero(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    spectrum_analyzer_cli.print_marker(
        MarkerState(frequency_hz=300e6, amplitude=-0.0, unit=AmplitudeUnit.DB)
    )
    assert capsys.readouterr().out == "300000000.0 Hz 0.0 dB\n"
    analyzer = Analyzer()
    monkeypatch.setattr(
        analyzer,
        "trace",
        lambda: Trace(
            start_hz=1e6, stop_hz=2e6, amplitudes=(-0.0, -0.5), unit=AmplitudeUnit.DB
        ),
    )
    run("trace", analyzer=analyzer)
    assert capsys.readouterr().out == (
        "frequency_hz,amplitude_dB\n1000000.0,0.0\n2000000.0,-0.5\n"
    )
