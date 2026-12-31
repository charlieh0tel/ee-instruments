"""classify_glitch on synthetic pulse lists: (level, start, end), level 1
dominant, 0 recessive, times in seconds, trigger at t = 0; and fetch from a
fake scope."""

import argparse
import contextlib
import os
import signal
from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import pytest
from canfd_traces import trace
from fake_scope import FakeScope
from fake_scpi import FakeBlocks, FakeManager, FakeResource, like_a_scope

from ee_instruments import canfd_trigger_check, csv_comments
from ee_instruments.canfd import interrupt_flag, parse_window, window_conflict
from ee_instruments.canfd_trigger_check import (
    Header,
    Pulse,
    _analyze,
    _at_data_rate,
    _capture,
    _check_rates,
    _check_sampling,
    _classify_glitch,
    _decode_header,
    _dominant_levels,
    _load_capture,
    _save_capture,
    _setup_capture,
    _trigger_setup,
    _wrong_bound,
    acquire,
    fetch,
    pulses,
)
from ee_instruments.keysight_mso import CLIPPED_LOW, HOLE, KeysightMSO
from ee_instruments.sampled import FloatArray

WINDOW = (807e-9, 913e-9)
T_END = 6e-6
BRS_END = -4e-9  # BRS ends, and ESI starts, just before the trigger
HDR: Header = {"fdf": 1, "brs": 1, "brs_end": BRS_END}


def frame(esi_width: float) -> list[Pulse]:
    """FDF, res, BRS, ESI, then 2.5 us runs to the end of the record."""
    esi_end = BRS_END + esi_width
    return [
        (0, -4e-6, -3e-6),  # FDF
        (1, -3e-6, -866e-9),  # res
        (0, -866e-9, BRS_END),  # BRS
        (1, BRS_END, esi_end),  # ESI
        (0, esi_end, esi_end + 2.5e-6),
        (1, esi_end + 2.5e-6, T_END),  # open-ended, runs off the record
    ]


def test_esi_before_trigger_counts_as_data_rate_bit() -> None:
    verdict, width, why = _classify_glitch(frame(500e-9), HDR, WINDOW, T_END, 1e6, 2e6)
    assert verdict == "brs", why
    assert width is not None
    assert abs(width - 862e-9) < 1e-12


def test_a_run_only_the_data_rate_makes_counts_as_data_rate_bits() -> None:
    # ESI and the next bit dominant, 1 us, as wide as a nominal bit; then
    # five recessive data-phase bits, 2.5 us, which no nominal bits make.
    verdict, _, why = _classify_glitch(frame(1e-6), HDR, WINDOW, T_END, 1e6, 2e6)
    assert verdict == "brs", why
    assert "data-rate bits True" in why


def nominal_wide_frame() -> list[Pulse]:
    """frame() with every pulse after BRS two or four data-phase bits: as
    wide as one or two nominal ones."""
    return [
        *frame(1e-6)[:4],
        (0, BRS_END + 1e-6, BRS_END + 3e-6),
        (1, BRS_END + 3e-6, BRS_END + 4e-6),
        (0, BRS_END + 4e-6, BRS_END + 5e-6),
        (1, BRS_END + 5e-6, T_END),
    ]


def test_a_brs_with_no_pulse_only_the_data_rate_makes_is_ambiguous() -> None:
    verdict, width, why = _classify_glitch(
        nominal_wide_frame(), HDR, WINDOW, T_END, 1e6, 2e6
    )
    assert verdict == "ambiguous", why
    assert "data-rate bits False, fdf 1 brs 1, no pulse only the data rate" in why
    assert width == pytest.approx(862e-9)


@pytest.mark.parametrize(
    "header",
    [
        HDR | {"brs": 0},
        HDR | {"fdf": 0},
        HDR | {"brs_end": None},
        HDR | {"brs_end": BRS_END - 100e-9},
    ],
)
def test_a_trigger_not_on_the_frames_brs_is_wrong_whatever_follows(
    header: Header,
) -> None:
    for ps in (frame(500e-9), nominal_wide_frame()):
        verdict, _, why = _classify_glitch(ps, header, WINDOW, T_END, 1e6, 2e6)
        assert verdict == "wrong", why


@pytest.mark.parametrize(
    ("width_ns", "nominal", "data", "only"),
    [
        (500, 1e6, 2e6, True),  # one data-phase bit
        (590, 1e6, 2e6, True),  # within a fifth of a bit
        (610, 1e6, 2e6, False),
        (1000, 1e6, 2e6, False),  # two: a nominal bit
        (1500, 1e6, 2e6, True),  # three
        (2000, 1e6, 2e6, False),
        (2500, 1e6, 2e6, True),  # five
        (200, 500e3, 5e6, True),
        (500, 500e3, 5e6, False),  # two and a half
        (1000, 500e3, 5e6, True),  # five, half a nominal bit
        (2000, 500e3, 5e6, False),  # ten: a nominal bit
        (0, 1e6, 2e6, False),
    ],
)
def test_a_pulse_only_the_data_rate_makes(
    width_ns: float, nominal: float, data: float, only: bool
) -> None:
    assert _at_data_rate(width_ns * 1e-9, 1 / nominal, 1 / data) is only


def slow_frame(esi_width: float) -> list[Pulse]:
    """frame() at 500k/5M: 2 us and 200 ns bits, a 1650 ns BRS."""
    esi_end = BRS_END + esi_width
    return [
        (0, -8e-6, -5.654e-6),  # FDF
        (1, -5.654e-6, -1.654e-6),  # two dominant bits: no res alone
        (0, -1.654e-6, BRS_END),  # BRS
        (1, BRS_END, esi_end),  # ESI
        (0, esi_end, esi_end + 1e-6),
        (1, esi_end + 1e-6, T_END),
    ]


SLOW_WINDOW = (1550e-9, 1800e-9)


def test_a_data_rate_bit_is_one_at_the_data_rate() -> None:
    brs = _classify_glitch(slow_frame(200e-9), HDR, SLOW_WINDOW, T_END, 500e3, 5e6)
    assert brs[0] == "brs", brs[2]
    # A 500 ns pulse is a data-rate bit at 2M, not at 5M; the 1 us run
    # after it, lengthened to 2 us, is a nominal bit.
    ps = slow_frame(500e-9)
    ps[4:] = [(0, ps[4][1], ps[4][1] + 2e-6), (1, ps[4][1] + 2e-6, T_END)]
    none = _classify_glitch(ps, HDR, SLOW_WINDOW, T_END, 500e3, 5e6)
    assert none[0] == "ambiguous", none[2]
    assert "data-rate bits False" in none[2]


def test_an_undecoded_frame_is_judged_by_nominal_bits() -> None:
    ps = slow_frame(200e-9)
    ps[1:2] = [(0, -5.654e-6, -3.654e-6), (1, -3.654e-6, -1.654e-6)]  # FDF, res
    ps[0] = (1, -8e-6, -5.654e-6)
    verdict, _, why = _classify_glitch(ps, None, SLOW_WINDOW, T_END, 500e3, 5e6)
    assert verdict == "ambiguous", why


def test_rates_too_close_are_refused() -> None:
    _check_rates(1e6, 2e6)
    with pytest.raises(ValueError, match="under 2 times the nominal"):
        _check_rates(1e6, 1.5e6)


def test_a_record_sampled_too_coarsely_is_refused() -> None:
    _check_sampling(20e-9, 5e6)
    with pytest.raises(ValueError, match=r"5\.0 samples in a data-phase bit"):
        _check_sampling(40e-9, 5e6)


def test_setup_capture_spans_follow_the_rates() -> None:
    scope, resource, args = capture_scope(nominal=500_000, data=5_000_000)
    _setup_capture(scope, args, -1, _trigger_setup(args, -1, SLOW_WINDOW))
    # 34 nominal bits before the trigger and 12 data-phase bits after.
    assert float(resource.answers[":TIMebase:SCALe?"]) == pytest.approx(
        7.04e-6, rel=0.01
    )
    assert float(resource.answers[":TIMebase:POSition?"]) == pytest.approx(
        -32.8e-6, rel=0.01
    )
    scope, resource, args = capture_scope(trigger="sof", nominal=500_000)
    _setup_capture(scope, args, -1, _trigger_setup(args, -1, SLOW_WINDOW))
    # 12 nominal bits before the SOF, more than the 11 of idle, and 40 after.
    assert float(resource.answers[":TIMebase:SCALe?"]) == pytest.approx(
        10.4e-6, rel=0.01
    )
    assert float(resource.answers[":TIMebase:POSition?"]) == pytest.approx(
        28e-6, rel=0.01
    )


# WORD, signed: 3 points, 1 ns and 1 mV a step, from -1 ns, 0 V at value 0.
SEGMENT_PREAMBLE = "+1,+0,+3,+1,+1.0E-09,-1.0E-09,+0,+1.0E-03,+0.0E+00,+32768"


def segmented_scope(
    monkeypatch: pytest.MonkeyPatch, blocks: FakeBlocks
) -> tuple[KeysightMSO, FakeResource]:
    """A scope holding a segment per block, each time tagged 1.5 ms."""
    resource = FakeResource()
    scope = KeysightMSO(FakeManager(resource), "TCPIP::scope::5025::SOCKET").open()
    monkeypatch.setattr(scope, "message_based", lambda: blocks)
    resource.answers |= {
        ":TIMebase:MODE?": "MAIN",
        ":WAVeform:PREamble?": SEGMENT_PREAMBLE,
        ":WAVeform:SEGMented:TTAG?": "+1.5E-03",
    }
    return scope, resource


def test_fetch_scales_each_segment(monkeypatch: pytest.MonkeyPatch) -> None:
    blocks = FakeBlocks([32768, 32769, 32770], [32765, 32764, CLIPPED_LOW])
    scope, resource = segmented_scope(monkeypatch, blocks)
    t, segs, tags = fetch(scope, 1, 2)
    assert t == pytest.approx([-1e-9, 0.0, 1e-9])
    assert segs == pytest.approx(np.array([[0.0, 1e-3, 2e-3], [-3e-3, -4e-3, -np.inf]]))
    assert tags.tolist() == [1.5e-3, 1.5e-3]
    assert ":ACQuire:SEGMented:INDex 2" in resource.written
    assert blocks.queries == [":WAVeform:DATA?"] * 2


def test_fetch_raises_on_a_segment_timed_otherwise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope, resource = segmented_scope(monkeypatch, FakeBlocks([1, 2, 3]))
    resource.sequences[":WAVeform:PREamble?"] = deque(
        [SEGMENT_PREAMBLE, SEGMENT_PREAMBLE.replace("-1.0E-09", "-2.0E-09")]
    )
    with pytest.raises(RuntimeError, match="segment 2 preamble differs"):
        fetch(scope, 1, 2)


def test_fetch_raises_on_a_short_segment(monkeypatch: pytest.MonkeyPatch) -> None:
    scope, _ = segmented_scope(monkeypatch, FakeBlocks([1, 2, 3], [1]))
    with pytest.raises(RuntimeError, match="segment 2: 1 points, preamble 3"):
        fetch(scope, 1, 2)


def test_fetch_raises_on_a_segment_with_a_hole(monkeypatch: pytest.MonkeyPatch) -> None:
    scope, _ = segmented_scope(monkeypatch, FakeBlocks([1, 2, 3], [1, HOLE, HOLE]))
    with pytest.raises(RuntimeError, match="segment 2: 2 samples not acquired"):
        fetch(scope, 1, 2)


def capture_scope(
    **options: object,
) -> tuple[KeysightMSO, FakeResource, argparse.Namespace]:
    """A scope with its mask test off and no probe identified on channel 1,
    and the segments command's arguments, `options` over its defaults."""
    return _capture_scope(FakeResource(echo=like_a_scope), **options)


def _capture_scope(
    resource: FakeResource, **options: object
) -> tuple[KeysightMSO, FakeResource, argparse.Namespace]:
    scope = KeysightMSO(FakeManager(resource), "TCPIP::scope::5025::SOCKET").open()
    resource.answers |= {
        ":MTESt:ENABle?": "0",
        ":CHANnel1:PROBe:ID?": "NONE",
        ":CHANnel1:PROBe?": "+1.00E+00",
        ":CHANnel1:IMPedance?": "ONEM",
        ":OPERegister:CONDition?": "+16",
    }
    defaults: dict[str, object] = {
        "channel": 1,
        "impedance": "50",
        "probe": 10.0,
        "trigger": "glitch",
        "level": 0.7,
        "nominal": 1_000_000,
        "data": 2_000_000,
        "sp": 75.0,
        "dsp": 75.0,
        "segments": 500,
        "timeout": 0.01,
        "reset": False,
    }
    return scope, resource, argparse.Namespace(**(defaults | options))


def sent(resource: FakeResource) -> list[str]:
    """What was written other than queries."""
    return [c for c in resource.written if not c.endswith("?")]


# What prepare_channel sends with no reset: channel 1 solo, 50 ohm, 10:1.
PREPARED = [
    ":CHANnel1:DISPlay ON",
    ":CHANnel2:DISPlay OFF",
    ":CHANnel3:DISPlay OFF",
    ":CHANnel4:DISPlay OFF",
    ":POD1:DISPlay OFF",
    ":POD2:DISPlay OFF",
    ":CHANnel1:COUPling DC",
    ":CHANnel1:IMPedance FIFTy",
    ":CHANnel1:PROBe 10.0",
]


def test_setup_capture_for_the_glitch_trigger() -> None:
    scope, resource, args = capture_scope()
    _setup_capture(scope, args, -1, _trigger_setup(args, -1, WINDOW))
    assert sent(resource) == [
        ":STOP",
        *PREPARED,
        ":CHANnel1:SCALe 0.6",
        ":CHANnel1:OFFSet -0.6",
        ":CHANnel1:BWLimit OFF",
        ":LISTer:DISPlay OFF",
        ":SBUS1:DISPlay OFF",
        ":TRIGger:MODE GLITch",
        ":TRIGger:GLITch:QUALifier RANGe",
        ":TRIGger:GLITch:RANGe 9.13e-07,8.07e-07",
        ":TRIGger:GLITch:SOURce CHANnel1",
        ":TRIGger:GLITch:POLarity POSitive",
        ":TRIGger:GLITch:LEVel -0.7,CHANnel1",
        ":TRIGger:NREJect ON",
        ":TRIGger:SWEep NORMal",
        ":TIMebase:MODE MAIN",
        ":TIMebase:REFerence CENTer",
        ":TIMebase:SCALe 4e-06",
        ":TIMebase:POSition -1.4e-05",
        ":STOP",
        ":ACQuire:TYPE NORMal",
        ":ACQuire:MODE SEGMented",
        ":ACQuire:SEGMented:COUNt 500",
    ]
    assert resource.answers[":TRIGger:GLITch:RANGe?"] == "+9.13E-07,+8.07E-07"


def test_setup_capture_for_start_of_frame() -> None:
    scope, resource, args = capture_scope(trigger="sof", level=1.2)
    _setup_capture(scope, args, 1, _trigger_setup(args, 1, WINDOW))
    written = sent(resource)
    assert written[: len(PREPARED) + 4] == [
        ":STOP",
        *PREPARED,
        ":CHANnel1:SCALe 0.6",
        ":CHANnel1:OFFSet 0.6",
        ":CHANnel1:BWLimit OFF",
    ]
    assert ":TRIGger:EDGE:LEVel 1.2" in written
    assert ":SBUS1:CAN:SIGNal:DEFinition DIFH" in written
    assert written[written.index(":SBUS1:CAN:TRIGger SOF") :] == [
        ":SBUS1:CAN:TRIGger SOF",
        ":RUN",
        ":STOP",
        ":LISTer:DISPlay OFF",
        ":SBUS1:DISPlay ON",
        ":TIMebase:REFerence CENTer",
        ":TIMebase:SCALe 5.2e-06",
        ":TIMebase:POSition 1.4000000000000001e-05",
        ":STOP",
        ":ACQuire:TYPE NORMal",
        ":ACQuire:MODE SEGMented",
        ":ACQuire:SEGMented:COUNt 500",
    ]
    assert ":TIMebase:MODE MAIN" not in written


def test_setup_capture_raises_on_a_probe_changed() -> None:
    scope, resource, args = capture_scope()
    resource.sequences[":CHANnel1:PROBe:ID?"] = deque(["NONE", "N2792A"])
    with pytest.raises(RuntimeError, match="probe settings changed"):
        _setup_capture(scope, args, -1, _trigger_setup(args, -1, WINDOW))


def triggered(resource: FakeResource, segments: str) -> None:
    """The scope triggers at once and holds this many segments."""
    resource.answers |= {
        ":TER?": "+1",
        ":OPERegister:CONDition?": "+16",
        ":WAVeform:SEGMented:COUNt?": segments,
    }


def test_acquire_counts_the_segments(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ee_instruments.keysight_mso.POLL_S", 0)
    scope, resource, _ = capture_scope()
    triggered(resource, "+500")
    assert acquire(scope, 500, timeout_s=60) == 500


def test_acquire_raises_on_another_number_of_segments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("ee_instruments.keysight_mso.POLL_S", 0)
    scope, resource, _ = capture_scope()
    triggered(resource, "+250")
    with pytest.raises(RuntimeError, match="asked for 500 segments, scope has 250"):
        acquire(scope, 500, timeout_s=60)


@pytest.fixture
def no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    for wait in ("POLL_S", "STOP_SETTLE_S"):
        monkeypatch.setattr(f"ee_instruments.keysight_mso.{wait}", 0)


def acquiring_scope(
    work_polls: int = 0,
) -> tuple[KeysightMSO, FakeScope, argparse.Namespace]:
    """capture_scope(), the scope's state following its acquisitions."""
    resource = FakeScope(work_polls)
    scope, _, args = _capture_scope(resource)
    resource.answers[":TIMebase:MODE?"] = "MAIN"
    return scope, resource, args


@pytest.mark.usefixtures("no_waits")
def test_capture_of_too_few_segments_leaves_segmented_memory() -> None:
    # Stopped with segments acquired, the scope works on them with its
    # remote interface disabled: the mode change waits for it.
    scope, resource, args = acquiring_scope(work_polls=3)
    resource.triggers_once = True
    assert _capture(scope, args, -1, _trigger_setup(args, -1, WINDOW)) is None
    assert not resource.armed
    assert resource.answers[":ACQuire:MODE?"] == "RTIM"
    assert not resource.errors


@pytest.mark.usefixtures("no_waits")
def test_capture_interrupted_ends_the_acquisition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope, resource, args = acquiring_scope()
    args.timeout = 60

    @contextlib.contextmanager
    def interrupted() -> Iterator[Callable[[], bool]]:
        """Ctrl-C comes once the scope is armed."""
        yield lambda: ":SING" in resource.written

    monkeypatch.setattr(canfd_trigger_check, "interrupt_flag", interrupted)
    with pytest.raises(KeyboardInterrupt):
        _capture(scope, args, -1, _trigger_setup(args, -1, WINDOW))
    assert ":SING" in resource.written
    assert not resource.armed
    assert resource.answers[":ACQuire:MODE?"] == "RTIM"


@pytest.mark.usefixtures("no_waits")
def test_capture_failing_leaves_segmented_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope, resource, args = acquiring_scope()

    def fail(*, timeout_s: float, cancelled: object = None) -> bool:
        scope.single()
        raise RuntimeError("failed while armed")

    monkeypatch.setattr(scope, "acquire_single", fail)
    with pytest.raises(RuntimeError, match="failed while armed"):
        _capture(scope, args, -1, _trigger_setup(args, -1, WINDOW))
    assert not resource.armed
    assert resource.answers[":ACQuire:MODE?"] == "RTIM"


@pytest.mark.usefixtures("no_waits")
def test_capture_sends_nothing_after_an_unanswered_query(
    capsys: pytest.CaptureFixture[str],
) -> None:
    scope, resource, args = acquiring_scope()
    resource.silent.add(":TER?")
    with pytest.raises(TimeoutError):
        _capture(scope, args, -1, _trigger_setup(args, -1, WINDOW))
    assert resource.written[-1] == ":TER?"
    assert resource.answers[":ACQuire:MODE?"] == "SEGM"
    assert "nothing more sent" in capsys.readouterr().err


def test_interrupt_flag_takes_ctrl_c_without_raising() -> None:
    with interrupt_flag() as interrupted:
        assert not interrupted()
        signal.raise_signal(signal.SIGINT)
        assert interrupted()
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_segments_refuses_a_trigger_before_opening_the_scope(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def opened(backend: str) -> None:
        raise AssertionError("the scope was opened")

    monkeypatch.setattr("pyvisa.ResourceManager", opened)
    _, _, args = capture_scope(trigger="sof", sp=20.0, polarity="L-H", window=None)
    args.sp_min, args.sp_max = 70.0, 80.0
    args.resource = "TCPIP::scope::5025::SOCKET"
    assert canfd_trigger_check.segments(args) == 2
    assert "sample point 20.0 % not from 30.0 to 90.0" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("given", "opened"),
    [
        ([], "TCPIP::settings-scope::5025::SOCKET"),
        (["--resource", "TCPIP::scope::5025::SOCKET"], "TCPIP::scope::5025::SOCKET"),
    ],
)
def test_segments_opens_the_scope_given_else_the_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, given: list[str], opened: str
) -> None:
    class Opened(Exception):
        """Raised in place of opening the scope."""

    def at(resource_name: str) -> None:
        raise Opened(resource_name)

    monkeypatch.setattr(KeysightMSO, "at", at)
    config = tmp_path / "instruments.toml"
    config.write_text(
        '[keysight_mso]\nresource = "TCPIP::settings-scope::5025::SOCKET"\n'
    )
    argv = ["canfd_trigger_check", "segments", "1M", "2M", "--config", str(config)]
    monkeypatch.setattr("sys.argv", [*argv, *given])
    with pytest.raises(Opened, match=f"^{opened}$"):
        canfd_trigger_check.main()


# A capture's metadata, as segments() saves it.
META = {
    "trigger": "glitch",
    "sign": -1,
    "window": (825e-9, 925e-9),
    "level": 0.7,
    "nominal": 1_000_000,
    "data": 2_000_000,
    "sp": 75.0,
    "dsp": 75.0,
    "resource": "TCPIP::scope::5025::SOCKET",
    "channel": 1,
    "note": "",
}


def frame_trace(
    trigger: str, can_id: int = 0x123, *, esi: int = 0, sign: int = -1
) -> tuple[FloatArray, FloatArray]:
    """canfd_traces.trace() of an 8-byte frame on META's bus."""
    return trace(
        can_id,
        bytes(range(1, 9)),
        nominal=1e6,
        data=2e6,
        sp=0.75,
        dsp=0.75,
        trigger=trigger,
        sign=sign,
        esi=esi,
    )


def glitch_capture() -> tuple[FloatArray, FloatArray, FloatArray]:
    """Two frames caught at the end of their BRS bits: times, volts per
    segment, time tags."""
    t, first = frame_trace("glitch")
    _, second = frame_trace("glitch")
    return t, np.array([first, second]), np.array([0.0, 1.5e-3])


def test_a_capture_is_saved_without_pickling_and_read_back(tmp_path: Path) -> None:
    path = tmp_path / "trig.npz"
    t, segs, tags = glitch_capture()
    _save_capture(path, t, segs, tags, META)
    with np.load(path) as saved:  # numpy refuses a pickled array here
        assert sorted(saved) == ["meta", "segs", "t", "tags"]
        assert saved["meta"].dtype.kind == "U"
    read_t, read_segs, read_tags, meta = _load_capture(path)
    assert meta == META
    assert read_t == pytest.approx(t)
    assert read_segs == pytest.approx(segs)
    assert read_tags.tolist() == [0.0, 1.5e-3]


def test_a_capture_is_not_written_over(tmp_path: Path) -> None:
    path = tmp_path / "trig.npz"
    path.write_bytes(b"before")
    with pytest.raises(FileExistsError):
        _save_capture(path, *glitch_capture(), META)
    assert path.read_bytes() == b"before"


class Hostile:
    """What a capture from elsewhere could have pickled as its metadata."""

    def __reduce__(self) -> tuple[object, tuple[str]]:
        return os.getenv, ("HOME",)


def test_pickled_metadata_is_refused_unread(tmp_path: Path) -> None:
    path = tmp_path / "pickled.npz"
    t, segs, tags = glitch_capture()
    meta = np.empty((), dtype=object)
    meta[()] = Hostile()
    np.savez_compressed(path, t=t, segs=segs, tags=tags, meta=meta)
    with pytest.raises(ValueError, match="metadata is not JSON text"):
        _load_capture(path)


def test_pulses_time_each_edge_where_it_crosses_the_threshold() -> None:
    t = np.arange(8) * 1e-9
    # Dominant low (sign -1): recessive, a dominant pulse, recessive.
    v = np.array([0.0, 0.0, -1.4, -2.0, -2.0, -1.4, 0.0, 0.0])
    found = pulses(t, v, -1, 0.7)
    assert [level for level, _, _ in found] == [0, 1, 0]
    # 0.7 V is halfway from 0 to 1.4 V.
    edges = [0.0, 1.5e-9, 1.5e-9, 5.5e-9, 5.5e-9, 7e-9]
    assert [edge for _, *ends in found for edge in ends] == pytest.approx(edges)


@pytest.mark.parametrize("sign", [1, -1])
def test_pulses_time_an_edge_to_a_clipped_sample_halfway(sign: int) -> None:
    t = np.arange(7) * 1e-9
    v = sign * np.array([-np.inf, -np.inf, 2.0, np.inf, np.inf, 0.0, 0.0])
    found = pulses(t, v, sign, 0.7)
    assert [level for level, _, _ in found] == [0, 1, 0]
    assert [end for _, _, end in found] == pytest.approx([1.5e-9, 4.5e-9, 6e-9])


def test_pulses_do_not_split_on_noise_within_the_hysteresis() -> None:
    t = np.arange(9) * 1e-9
    # Across the threshold and back by 20 mV, inside the 50 mV hysteresis.
    v = np.array([0.0, 0.0, 0.69, 0.72, 0.69, 0.72, 2.0, 2.0, 2.0])
    found = pulses(t, v, 1, 0.7)
    assert [level for level, _, _ in found] == [0, 1]
    # The edge is where it last crossed the threshold itself.
    assert 4e-9 < found[0][2] < 5e-9


def test_pulses_of_a_level_that_never_changes() -> None:
    t = np.arange(4) * 1e-9
    for volts, level in ((2.0, 1), (0.72, 1), (0.0, 0)):
        ((found, start, end),) = pulses(t, np.full(4, volts), 1, 0.7)
        assert (found, start) == (level, 0.0)
        assert end == pytest.approx(3e-9)


TIMING = (1e6, 2e6, 0.75, 0.75)


@pytest.mark.parametrize("can_id", [0x123, 0x000, 0x7FF, 0x555, 0x41F])
def test_decode_header_reads_a_frame_from_its_start(can_id: int) -> None:
    # 0x000, 0x7FF and 0x41F put stuff bits in the arbitration field.
    t, v = frame_trace("sof", can_id)
    header = _decode_header(pulses(t, v, -1), *TIMING, t_from=-2e-6)
    assert header is not None
    assert (header["id"], header["ide"], header["fdf"]) == (can_id, 0, 1)
    assert (header["brs"], header["esi"]) == (1, 0)
    assert header["brs_width"] == pytest.approx(875e-9, abs=1e-9)


def test_decode_header_finds_the_brs_before_a_glitch_trigger() -> None:
    t, v = frame_trace("glitch", sign=1)
    header = _decode_header(pulses(t, v, 1), *TIMING, t_to=0)
    assert header is not None
    assert header["id"] == 0x123
    assert header["brs_end"] == pytest.approx(0.0, abs=1e-9)


def test_decode_header_of_an_error_passive_sender_has_no_brs_width() -> None:
    t, v = frame_trace("sof", esi=1)
    header = _decode_header(pulses(t, v, -1), *TIMING, t_from=-2e-6)
    assert header is not None
    assert (header["brs"], header["esi"]) == (1, 1)
    assert header["brs_width"] is None  # BRS and ESI are one pulse


def test_decode_header_at_other_rates() -> None:
    t, v = trace(
        0x2A5,
        b"\x55",
        nominal=500e3,
        data=5e6,
        sp=0.8,
        dsp=0.7,
        trigger="sof",
    )
    header = _decode_header(pulses(t, v, -1), 500e3, 5e6, 0.8, 0.7, t_from=-4e-6)
    assert header is not None
    assert header["id"] == 0x2A5
    assert header["brs_width"] == pytest.approx(1660e-9, abs=1e-9)


def test_decode_header_without_a_start_of_frame_is_none() -> None:
    t, v = frame_trace("sof")
    late = t > 3e-6  # the idle and the SOF cut off
    assert _decode_header(pulses(t[late], v[late], -1), *TIMING) is None
    # The polarity mistaken: idle reads as dominant.
    assert _decode_header(pulses(t, v, 1), *TIMING, t_from=-2e-6) is None


def test_a_glitch_trigger_on_a_frames_brs_is_classified_brs() -> None:
    t, v = frame_trace("glitch")
    ps = pulses(t, v, -1)
    header = _decode_header(ps, *TIMING, t_to=0)
    verdict, width, why = _classify_glitch(
        ps, header, (825e-9, 925e-9), t[-1], 1e6, 2e6
    )
    assert verdict == "brs", why
    assert width == pytest.approx(875e-9, abs=1e-9)


def test_a_glitch_trigger_elsewhere_in_the_frame_is_classified_wrong() -> None:
    t, v = frame_trace("glitch")
    ps = pulses(t - 3e-6, v, -1)  # the trigger 3 us before the BRS ended
    header = _decode_header(ps, *TIMING, t_to=0)
    verdict, _, why = _classify_glitch(ps, header, (825e-9, 925e-9), t[-1], 1e6, 2e6)
    assert verdict == "wrong", why


def test_analyze_classifies_a_saved_capture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "trig-glitch.npz"
    _save_capture(path, *glitch_capture(), META)
    assert _analyze(path) == 0
    rows = (tmp_path / "trig-glitch.csv").read_text().splitlines()
    assert rows.pop(0) == csv_comments.revision().rstrip()
    assert rows[0].startswith("segment,ttag_s,verdict,trigger_width_ns,id,")
    for row in rows[1:]:
        _, _, verdict, width, can_id, *_ = row.split(",")
        assert (verdict, can_id) == ("brs", "0x123")
        assert float(width) == pytest.approx(875, abs=1)
    out = capsys.readouterr().out
    assert "brs 2, wrong 0, ambiguous 0" in out
    assert "window 825.0-925.0 ns, level 0.7 V" in out


def test_analyze_does_not_classify_a_record_sampled_too_coarsely(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "coarse.npz"
    t, segs, tags = glitch_capture()
    _save_capture(path, t[::100], segs[:, ::100], tags, META)  # 100 ns a sample
    assert _analyze(path) == 1
    assert "5.0 samples in a data-phase bit" in capsys.readouterr().err
    assert not (tmp_path / "coarse.csv").exists()


def test_dominant_levels_by_sender(tmp_path: Path) -> None:
    path = tmp_path / "trig-sof.npz"
    t, v = frame_trace("sof")
    _save_capture(path, t, np.array([v]), np.array([0.0]), META | {"trigger": "sof"})
    assert _dominant_levels([str(path)]) == {0x123: pytest.approx(2.0)}


def test_setup_capture_presets_unless_told_not_to() -> None:
    scope, resource, args = capture_scope(reset=True)
    _setup_capture(scope, args, -1, _trigger_setup(args, -1, WINDOW))
    assert "*RST" in sent(resource)
    scope, resource, args = capture_scope()
    _setup_capture(scope, args, -1, _trigger_setup(args, -1, WINDOW))
    assert "*RST" not in sent(resource)


def sof_capture(
    path: Path,
    can_id: int,
    payload: bytes,
    *,
    nominal: float,
    data: float,
    sp: float,
    dsp: float,
) -> str:
    """Save a `--trigger sof` capture of one frame; the file's name."""
    t, v = trace(
        can_id, payload, nominal=nominal, data=data, sp=sp, dsp=dsp, trigger="sof"
    )
    meta = META | {"trigger": "sof", "nominal": nominal, "data": data}
    meta |= {"sp": 100 * sp, "dsp": 100 * dsp}
    _save_capture(path, t, np.array([v]), np.array([0.0]), meta)
    return str(path)


def suggest_arguments(*files: str) -> argparse.Namespace:
    return argparse.Namespace(npz=list(files), margin=20.0, level=None, auto=False)


def test_suggest_proposes_a_window_the_eye_test_takes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = sof_capture(
        tmp_path / "sof.npz",
        0x123,
        bytes(range(1, 9)),
        nominal=1e6,
        data=2e6,
        sp=0.75,
        dsp=0.75,
    )
    assert canfd_trigger_check.suggest(suggest_arguments(file)) == 0
    out = capsys.readouterr().out
    # The BRS pulse reads 874.7 ns at the level; the window is in whole ns
    # outward.
    assert "margin 20 ns: window 854-895 ns" in out
    assert out.splitlines()[-1] == "--window 854-895"
    assert window_conflict(1e6, 2e6, 0.75, 0.75, 0.75, parse_window("854-895")) is None


def test_suggest_refuses_clipped_dominant_levels(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = Path(
        sof_capture(
            tmp_path / "sof.npz",
            0x123,
            bytes(range(1, 9)),
            nominal=1e6,
            data=2e6,
            sp=0.75,
            dsp=0.75,
        )
    )
    t, segs, tags, meta = _load_capture(file)
    segs[np.abs(segs) > 1.5] *= np.inf
    clipped = tmp_path / "clipped.npz"
    _save_capture(clipped, t, segs, tags, meta)
    assert _dominant_levels([str(clipped)]) == {0x123: np.inf}
    assert canfd_trigger_check.suggest(suggest_arguments(str(clipped))) == 1
    assert "the weakest dominant level is clipped" in capsys.readouterr().out


def test_suggest_proposes_no_window_the_eye_test_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # At 500k/2M, 70 % and 80 %, a BRS pulse is 1500 ns: as long as three
    # data-phase bits.  This frame has no such run, so nothing captured is
    # as wide.
    file = sof_capture(
        tmp_path / "sof.npz", 0x101, b"", nominal=500e3, data=2e6, sp=0.7, dsp=0.8
    )
    t, segs, _, meta = _load_capture(file)
    widths = [end - start for level, start, end in pulses(t, segs[0], -1) if not level]
    assert sum(1480e-9 <= width <= 1520e-9 for width in widths) == 1  # the BRS
    assert canfd_trigger_check.suggest(suggest_arguments(file)) == 1
    out = capsys.readouterr().out
    assert "margin 20 ns: window 1479-1520 ns" in out
    assert (
        "canfd_eye_test refuses it: BRS window 1479-1520 ns holds a run of 3"
        " recessive data-phase bits" in out
    )
    assert "--window" not in out


def test_suggest_proposes_no_window_that_reaches_a_nominal_bit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = sof_capture(
        tmp_path / "sof.npz",
        0x123,
        bytes(range(1, 9)),
        nominal=1e6,
        data=2e6,
        sp=0.75,
        dsp=0.75,
    )
    arguments = suggest_arguments(file)
    arguments.margin = 125.0
    assert canfd_trigger_check.suggest(arguments) == 1
    out = capsys.readouterr().out
    assert "canfd_eye_test refuses it: BRS window 749-1000 ns reaches a whole" in out
    assert "--window" not in out


@pytest.mark.parametrize(
    ("wrong", "segments", "bound"),
    [
        # None wrong: 1 - 0.05 ** (1 / n), about 3 / n.
        (0, 100, 1 - 0.05 ** (1 / 100)),
        (0, 500, 1 - 0.05 ** (1 / 500)),
        (0, 1, 0.95),
        # Clopper and Pearson's, from tables.
        (1, 100, 0.04656),
        (5, 500, 0.02091),
        (3, 3, 1.0),
    ],
)
def test_the_bound_on_wrong_triggers(wrong: int, segments: int, bound: float) -> None:
    assert _wrong_bound(wrong, segments) == pytest.approx(bound, rel=2e-3)


def test_the_bound_is_found_for_many_segments() -> None:
    assert _wrong_bound(0, 100_000) == pytest.approx(3e-5, rel=2e-3)
    assert 0.5 < _wrong_bound(1000, 2000) < 0.52


def test_analyze_bounds_wrong_triggers_over_every_segment(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "trig-glitch.npz"
    _save_capture(path, *glitch_capture(), META)
    assert _analyze(path) == 0
    assert f"0 wrong in 2: 95% upper bound {1 - 0.05**0.5:.2%}" in (
        capsys.readouterr().out
    )


def test_analyze_bounds_wrong_triggers_with_ambiguous_ones_counted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "trig-glitch.npz"
    t, segs, tags = glitch_capture()
    # The second segment dominant until after its frame's start: no idle
    # before a start of frame, so its header is not decoded.
    segs[1][t <= -8e-6] = -2.0
    _save_capture(path, t, segs, tags, META)
    assert _analyze(path) == 0
    out = capsys.readouterr().out
    assert "brs 1, wrong 0, ambiguous 1" in out
    assert (
        f"0 wrong and 1 ambiguous in 2: 95% upper bound {_wrong_bound(1, 2):.2%}"
        f" if every ambiguous one is wrong, {_wrong_bound(0, 2):.2%} if none is"
    ) in out
    assert _wrong_bound(1, 2) == pytest.approx(0.9747, abs=1e-4)
