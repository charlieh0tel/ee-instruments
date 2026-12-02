"""classify_glitch on synthetic pulse lists: (level, start, end), level 1
dominant, 0 recessive, times in seconds, trigger at t = 0; and fetch from a
fake scope."""

from collections import deque

import numpy as np
import pytest
from fake_scpi import FakeBlocks, FakeManager, FakeResource

from ee_instruments.canfd_trigger_check import Header, Pulse, classify_glitch, fetch
from ee_instruments.keysight_mso import KeysightMSO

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
    verdict, width, why = classify_glitch(frame(500e-9), HDR, WINDOW, T_END)
    assert verdict == "brs", why
    assert width is not None
    assert abs(width - 862e-9) < 1e-12


def test_no_data_rate_bit_is_wrong() -> None:
    verdict, _, why = classify_glitch(frame(1e-6), HDR, WINDOW, T_END)
    assert verdict == "wrong", why
    assert "data-rate bits False" in why


# WORD, signed: 3 points, 1 ns and 1 mV a step, from -1 ns, 0 V at value 0.
SEGMENT_PREAMBLE = "+1,+0,+3,+1,+1.0E-09,-1.0E-09,+0,+1.0E-03,+0.0E+00,+0"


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
    blocks = FakeBlocks([0, 1, 2], [-3, -4, -5])
    scope, resource = segmented_scope(monkeypatch, blocks)
    t, segs, tags = fetch(scope, 1, 2)
    assert t == pytest.approx([-1e-9, 0.0, 1e-9])
    assert segs == pytest.approx(np.array([[0.0, 1e-3, 2e-3], [-3e-3, -4e-3, -5e-3]]))
    assert tags.tolist() == [1.5e-3, 1.5e-3]
    assert ":ACQuire:SEGMented:INDex 2" in resource.written
    assert blocks.queries == [":WAVeform:DATA?"] * 2


def test_fetch_raises_on_a_segment_timed_otherwise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope, resource = segmented_scope(monkeypatch, FakeBlocks([0, 1, 2]))
    resource.sequences[":WAVeform:PREamble?"] = deque(
        [SEGMENT_PREAMBLE, SEGMENT_PREAMBLE.replace("-1.0E-09", "-2.0E-09")]
    )
    with pytest.raises(RuntimeError, match="segment 2 preamble differs"):
        fetch(scope, 1, 2)


def test_fetch_raises_on_a_short_segment(monkeypatch: pytest.MonkeyPatch) -> None:
    scope, _ = segmented_scope(monkeypatch, FakeBlocks([0, 1, 2], [0]))
    with pytest.raises(RuntimeError, match="segment 2: 1 points, preamble 3"):
        fetch(scope, 1, 2)
