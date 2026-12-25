from typing import Any, Self

import pytest

from ee_instruments.spectrum_analyzer import (
    AmplitudeUnit,
    CenterSpan,
    Detector,
    MarkerState,
    NoNormalization,
    Normalization,
    NoTrackingGenerator,
    SpectrumAnalyzer,
    StartStop,
    Sweep,
    SweepState,
    Trace,
    TrackingGeneratorState,
)

# 100 MHz, 1 MHz wide, everything else left to the analyzer.
SWEEP: dict[str, Any] = {
    "frequency": CenterSpan(center_hz=100e6, span_hz=1e6),
    "reference_level_dBm": 0.0,
    "detector": Detector.NORMAL,
}


class Analyzer(SpectrumAnalyzer):
    """A model that records the sweeps it is given."""

    FREQUENCY_RANGE_HZ = (0.0, 1e9)
    MIN_SPAN_HZ = 100.0
    REFERENCE_LEVEL_RANGE_DBM = (-100.0, 30.0)
    DETECTORS = (Detector.NORMAL, Detector.SAMPLE)
    ATTENUATIONS_DB = (0, 10, 20)
    RESOLUTION_BANDWIDTHS_HZ = (1e3, 3e3)
    VIDEO_BANDWIDTHS_HZ = (1e3, 3e3, 10e3)
    DIVISIONS_DB = (1, 10)
    SWEEP_TIME_RANGE_S = (0.05, 100.0)
    ZERO_SPAN_SWEEP_TIME_RANGE_S = (50e-6, 6000.0)

    def __init__(self) -> None:
        self.sweeps: list[Sweep] = []

    def open(self) -> Self:
        return self

    def close(self) -> None:
        pass

    def preset(self) -> None:
        pass

    def _set_sweep(self, sweep: Sweep) -> None:
        self.sweeps.append(sweep)

    def sweep(self) -> SweepState:
        raise NotImplementedError

    def take_sweep(self, *, timeout_s: float | None = None) -> None:
        pass

    def find_peak(self) -> MarkerState:
        raise NotImplementedError

    def read_marker(self, *, frequency_hz: float) -> MarkerState:
        raise NotImplementedError

    def read_noise_marker(self, *, frequency_hz: float) -> MarkerState:
        raise NotImplementedError

    def trace(self) -> Trace:
        raise NotImplementedError


def test_a_center_and_span_has_a_start_and_stop() -> None:
    frequency = CenterSpan(center_hz=100e6, span_hz=1e6)
    assert (frequency.start_hz, frequency.stop_hz) == (99.5e6, 100.5e6)


def test_a_start_and_stop_has_a_span() -> None:
    assert StartStop(start_hz=88e6, stop_hz=108e6).span_hz == 20e6


def test_a_negative_span_is_refused() -> None:
    with pytest.raises(ValueError, match="negative"):
        CenterSpan(center_hz=100e6, span_hz=-1.0)


@pytest.mark.parametrize("stop_hz", [88e6, 87e6, float("nan")])
def test_a_stop_not_above_the_start_is_refused(stop_hz: float) -> None:
    with pytest.raises(ValueError, match="not above"):
        StartStop(start_hz=88e6, stop_hz=stop_hz)


def test_a_sweeps_state_has_a_center_and_span() -> None:
    state = SweepState(
        start_hz=88e6,
        stop_hz=108e6,
        reference_level=0.0,
        unit=AmplitudeUnit.DBM,
        detector=Detector.NORMAL,
        attenuation_dB=10.0,
        resolution_bandwidth_hz=300e3,
        video_bandwidth_hz=300e3,
        sweep_time_s=0.05,
    )
    assert (state.center_hz, state.span_hz) == (98e6, 20e6)


def test_a_traces_frequencies_run_from_start_to_stop() -> None:
    trace = Trace(
        start_hz=100.0,
        stop_hz=200.0,
        amplitudes=(-10.0, -20.0, -30.0, -40.0, -50.0),
        unit=AmplitudeUnit.DBM,
    )
    assert trace.frequencies_hz == (100.0, 125.0, 150.0, 175.0, 200.0)


def test_a_zero_span_traces_frequencies_are_all_the_center() -> None:
    trace = Trace(
        start_hz=1e6, stop_hz=1e6, amplitudes=(-10.0, -20.0), unit=AmplitudeUnit.DBM
    )
    assert trace.frequencies_hz == (1e6, 1e6)


@pytest.mark.parametrize("amplitudes", [(), (-10.0,)])
def test_a_trace_of_under_two_points(amplitudes: tuple[float, ...]) -> None:
    trace = Trace(
        start_hz=1e6, stop_hz=2e6, amplitudes=amplitudes, unit=AmplitudeUnit.DBM
    )
    assert trace.frequencies_hz == (1e6,) * len(amplitudes)


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"frequency": CenterSpan(center_hz=0.0, span_hz=1e6)}, "not within"),
        ({"frequency": StartStop(start_hz=999e6, stop_hz=1.001e9)}, "not within"),
        ({"frequency": CenterSpan(center_hz=1.1e9, span_hz=0.0)}, "not within"),
        ({"frequency": CenterSpan(center_hz=float("nan"), span_hz=0.0)}, "not within"),
        ({"frequency": CenterSpan(center_hz=100e6, span_hz=99.0)}, "span"),
        ({"reference_level_dBm": -100.1}, "reference level"),
        ({"reference_level_dBm": 30.1}, "reference level"),
        ({"detector": Detector.POSITIVE_PEAK}, "detector positive-peak"),
        ({"attenuation_dB": 5}, "attenuation"),
        ({"attenuation_dB": 30}, "attenuation"),
        ({"resolution_bandwidth_hz": 2e3}, "resolution bandwidth"),
        ({"resolution_bandwidth_hz": 10e3}, "resolution bandwidth"),
        ({"video_bandwidth_hz": 30e3}, "video bandwidth"),
        ({"division_dB": 2}, "log scale"),
        ({"sweep_time_s": 0.049}, "sweep time"),
        ({"sweep_time_s": 100.1}, "sweep time"),
        (
            {
                "frequency": CenterSpan(center_hz=100e6, span_hz=0.0),
                "sweep_time_s": 49e-6,
            },
            "sweep time",
        ),
    ],
)
def test_a_sweep_outside_the_limits_raises_before_it_is_set(
    changes: dict[str, Any], match: str
) -> None:
    analyzer = Analyzer()
    with pytest.raises(ValueError, match=match):
        analyzer.set_sweep(Sweep(**{**SWEEP, **changes}))
    assert not analyzer.sweeps


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"frequency": StartStop(start_hz=0.0, stop_hz=1e9)},
        {"frequency": CenterSpan(center_hz=100e6, span_hz=100.0)},
        {"frequency": CenterSpan(center_hz=1e9, span_hz=0.0)},
        {"reference_level_dBm": -100.0},
        {"reference_level_dBm": 30.0},
        {"detector": Detector.SAMPLE},
        {"attenuation_dB": 0},
        {"division_dB": 1},
        {"resolution_bandwidth_hz": 3e3, "video_bandwidth_hz": 10e3},
        {"sweep_time_s": 0.05},
        {"sweep_time_s": 100.0},
        # Zero span's own sweep times.
        {
            "frequency": CenterSpan(center_hz=100e6, span_hz=0.0),
            "sweep_time_s": 50e-6,
        },
        {
            "frequency": CenterSpan(center_hz=100e6, span_hz=0.0),
            "sweep_time_s": 6000.0,
        },
    ],
)
def test_a_sweep_at_the_limits_is_set(changes: dict[str, Any]) -> None:
    analyzer = Analyzer()
    sweep = Sweep(**{**SWEEP, **changes})
    analyzer.set_sweep(sweep)
    assert analyzer.sweeps == [sweep]


class Tracking(Analyzer):
    """A model whose tracking generator is an option, fitted or not, and
    records what it is sent."""

    TRACKING_GENERATOR_LEVEL_RANGE_DBM = (-20.0, 0.0)

    def __init__(self, *, fitted: bool) -> None:
        super().__init__()
        self.fitted = fitted
        self.sent: list[tuple[str, object]] = []

    def has_tracking_generator(self) -> bool:
        return self.fitted

    def _set_tracking_generator(self, on: bool) -> None:
        self.sent.append(("on", on))

    def _set_tracking_generator_level(self, level_dBm: float) -> None:
        self.sent.append(("level", level_dBm))

    def _tracking_generator(self) -> TrackingGeneratorState:
        return TrackingGeneratorState(on=True, level_dBm=-20.0)


class Normalizing(Tracking):
    """A model whose generator's level can be offset, and that normalizes,
    the reference's position in percent."""

    TRACKING_GENERATOR_OFFSET_RANGE_DB = (-100.0, 100.0)
    NORMALIZED_REFERENCE_LEVEL_RANGE_DB = (-50.0, 50.0)
    NORMALIZED_REFERENCE_POSITION_RANGE = (0.0, 100.0)
    NORMALIZED_REFERENCE_POSITION_UNIT = "percent"
    # Whether normalization is on, and the trace at the model's limit.
    normalized = False
    at_limit = False

    def _set_tracking_generator_offset(self, offset_dB: float) -> None:
        self.sent.append(("offset", offset_dB))

    def _tracking_generator_offset(self) -> float:
        return 3.0

    def _store_thru(self) -> None:
        self.sent.append(("thru", None))

    def _set_normalization(self, on: bool) -> None:
        self.sent.append(("normalize", on))
        self.normalized = on

    def take_sweep(self, *, timeout_s: float | None = None) -> None:
        self.sent.append(("sweep", timeout_s))

    def _set_normalized_reference(
        self, *, level_dB: float | None, position: float | None
    ) -> None:
        self.sent.append(("reference", (level_dB, position)))

    def _normalization(self) -> Normalization:
        return Normalization(
            on=self.normalized, reference_level_dB=0.0, reference_position=100.0
        )

    def _normalized_trace_at_limit(self) -> bool:
        self.sent.append(("at limit", None))
        return self.at_limit


def test_an_analyzer_has_no_tracking_generator_unless_its_model_says() -> None:
    analyzer = Analyzer()
    assert not analyzer.has_tracking_generator()
    with pytest.raises(NoTrackingGenerator, match="no tracking generator"):
        analyzer.set_tracking_generator(on=False)
    with pytest.raises(NoTrackingGenerator, match="Analyzer has no"):
        analyzer.set_tracking_generator_level(level_dBm=-10.0)
    with pytest.raises(NoTrackingGenerator):
        analyzer.tracking_generator()


def test_a_tracking_generator_not_fitted_is_refused_before_anything_is_set() -> None:
    analyzer = Tracking(fitted=False)
    with pytest.raises(NoTrackingGenerator):
        analyzer.set_tracking_generator(on=True)
    with pytest.raises(NoTrackingGenerator):
        analyzer.set_tracking_generator(on=False)
    with pytest.raises(NoTrackingGenerator):
        analyzer.set_tracking_generator_level(level_dBm=-10.0)
    with pytest.raises(NoTrackingGenerator):
        analyzer.tracking_generator()
    assert analyzer.sent == []


def test_a_tracking_generator_is_set_and_read() -> None:
    analyzer = Tracking(fitted=True)
    analyzer.set_tracking_generator_level(level_dBm=-20.0)
    analyzer.set_tracking_generator_level(level_dBm=0.0)
    analyzer.set_tracking_generator(on=True)
    analyzer.set_tracking_generator(on=False)
    assert analyzer.sent == [
        ("level", -20.0),
        ("level", 0.0),
        ("on", True),
        ("on", False),
    ]
    assert analyzer.tracking_generator() == TrackingGeneratorState(
        on=True, level_dBm=-20.0
    )


@pytest.mark.parametrize("level_dBm", [-20.1, 0.1])
def test_a_tracking_generator_level_out_of_range_is_refused(level_dBm: float) -> None:
    """Before the analyzer is asked whether it has one."""
    analyzer = Tracking(fitted=False)
    with pytest.raises(ValueError, match="tracking generator level"):
        analyzer.set_tracking_generator_level(level_dBm=level_dBm)
    assert analyzer.sent == []


@pytest.mark.parametrize("frequency_hz", [-1.0, 1.1e9, float("nan")])
def test_a_marker_outside_the_frequencies_is_refused(frequency_hz: float) -> None:
    with pytest.raises(ValueError, match="marker"):
        Analyzer().check_marker(frequency_hz)


def test_an_instance_may_have_narrower_limits_than_its_model() -> None:
    analyzer = Analyzer()
    analyzer.FREQUENCY_RANGE_HZ = (0.0, 500e6)
    with pytest.raises(ValueError, match="not within"):
        analyzer.check_sweep(
            Sweep(**{**SWEEP, "frequency": CenterSpan(center_hz=600e6, span_hz=1e6)})
        )
    assert Analyzer.FREQUENCY_RANGE_HZ == (0.0, 1e9)
    Analyzer().check_marker(600e6)


def test_an_instance_may_have_a_narrower_tracking_generator_level_range() -> None:
    analyzer = Tracking(fitted=True)
    analyzer.TRACKING_GENERATOR_LEVEL_RANGE_DBM = (-10.0, 0.0)
    with pytest.raises(ValueError, match="tracking generator level -20.0 dBm"):
        analyzer.set_tracking_generator_level(level_dBm=-20.0)
    assert analyzer.sent == []
    Tracking(fitted=True).check_tracking_generator_level(-20.0)


def test_a_tracking_generators_offset_is_set_and_read() -> None:
    analyzer = Normalizing(fitted=True)
    analyzer.set_tracking_generator_offset(offset_dB=-100.0)
    assert analyzer.sent == [("offset", -100.0)]
    assert analyzer.tracking_generator_offset() == 3.0


def test_an_offset_out_of_range_or_with_no_generator_sets_nothing() -> None:
    analyzer = Normalizing(fitted=True)
    with pytest.raises(ValueError, match="tracking generator offset 100.5 dB"):
        analyzer.set_tracking_generator_offset(offset_dB=100.5)
    absent = Normalizing(fitted=False)
    with pytest.raises(NoTrackingGenerator):
        absent.set_tracking_generator_offset(offset_dB=1.0)
    with pytest.raises(NoTrackingGenerator):
        absent.tracking_generator_offset()
    assert analyzer.sent == absent.sent == []


def test_a_model_whose_generator_has_no_offset_refuses_one() -> None:
    analyzer = Tracking(fitted=True)
    with pytest.raises(NoTrackingGenerator, match="no tracking generator offset"):
        analyzer.set_tracking_generator_offset(offset_dB=0.0)
    with pytest.raises(NoTrackingGenerator, match="no tracking generator offset"):
        analyzer.tracking_generator_offset()
    assert analyzer.sent == []


def test_normalization_is_stored_set_and_read_with_or_without_a_generator() -> None:
    analyzer = Normalizing(fitted=False)
    analyzer.store_thru()
    analyzer.set_normalization(on=True)
    analyzer.set_normalized_reference(level_dB=-50.0, position=100.0)
    analyzer.set_normalized_reference(position=0.0)
    analyzer.set_normalized_reference()
    assert analyzer.sent == [
        ("thru", None),
        ("normalize", True),
        ("reference", (-50.0, 100.0)),
        ("reference", (None, 0.0)),
    ]
    assert analyzer.normalization().reference_position == 100.0


@pytest.mark.parametrize(
    ("reference", "match"),
    [
        ({"level_dB": 50.5}, "normalized reference level 50.5 dB"),
        ({"position": 100.5}, "normalized reference position 100.5 percent"),
        ({"level_dB": 0.0, "position": -1.0}, "normalized reference position"),
    ],
)
def test_a_normalized_reference_out_of_range_sets_nothing(
    reference: dict[str, float], match: str
) -> None:
    analyzer = Normalizing(fitted=True)
    with pytest.raises(ValueError, match=match):
        analyzer.set_normalized_reference(**reference)
    assert analyzer.sent == []


def test_a_model_that_does_not_normalize_refuses() -> None:
    analyzer = Tracking(fitted=True)
    for act in (
        analyzer.store_thru,
        lambda: analyzer.set_normalization(on=False),
        lambda: analyzer.set_normalized_reference(level_dB=0.0),
        analyzer.check_normalized_reference,
        analyzer.normalization,
        analyzer.normalized_trace_at_limit,
    ):
        with pytest.raises(NoNormalization, match="Tracking does not normalize"):
            act()
    assert analyzer.sent == []


def test_normalization_is_set_and_no_more_whatever_its_state() -> None:
    analyzer = Normalizing(fitted=True)
    for on in (False, True, True, False):
        analyzer.set_normalization(on=on)
    assert analyzer.sent == [
        ("normalize", False),
        ("normalize", True),
        ("normalize", True),
        ("normalize", False),
    ]
