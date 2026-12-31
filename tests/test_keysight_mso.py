import dataclasses
import math
import time
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import pyvisa
from fake_scope import REMOTE, RUN, SETTINGS_CONFLICT, FakeScope
from fake_scpi import (
    MAX_OFFSET_V,
    UNDEFINED_HEADER,
    FakeBlocks,
    FakeManager,
    FakeResource,
    like_a_scope,
)
from pyvisa.constants import StatusCode

from ee_instruments import keysight_mso
from ee_instruments.config import Config
from ee_instruments.keysight_mso import (
    CLIPPED_HIGH,
    CLIPPED_LOW,
    HOLE,
    AcquireMode,
    AcquireType,
    CanDecodeState,
    CanFdBus,
    CanSignal,
    CanTrigger,
    ChannelSetup,
    ChannelState,
    Coupling,
    DecodeDisplayState,
    Edge,
    EdgeTrigger,
    EdgeTriggerState,
    FdStandard,
    GlitchQualifier,
    GlitchTrigger,
    GlitchTriggerState,
    Impedance,
    Input,
    KeysightMSO,
    Lister,
    Measurement,
    Polarity,
    Preamble,
    RunState,
    Slope,
    Sweep,
    Timebase,
    TimebaseMode,
    TimebaseState,
    TimeReference,
    TriggerMode,
)
from ee_instruments.scpi import ScpiError, SettingsMismatch

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

RESOURCE = "TCPIP::scope::5025::SOCKET"


class RefusingManager(FakeManager):
    """Refuses the first `refusals` opens, as the scope's VXI-11 server can."""

    def __init__(self, resource: object, refusals: int) -> None:
        super().__init__(resource)
        self.refusals = refusals

    def open_resource(self, resource_name: str, **kwargs: Any) -> object:
        if self.refusals:
            self.refusals -= 1
            raise pyvisa.errors.VisaIOError(StatusCode.error_connection_lost)
        return super().open_resource(resource_name, **kwargs)


@pytest.fixture(autouse=True)
def no_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    for wait in ("OPEN_RETRY_S", "POLL_S", "STOP_SETTLE_S"):
        monkeypatch.setattr(keysight_mso, wait, 0)


def opened() -> tuple[KeysightMSO, FakeResource]:
    """A scope stopped, its remote interface enabled."""
    resource = FakeResource(echo=like_a_scope)
    resource.answers[CONDITION] = f"+{REMOTE}"
    return KeysightMSO(FakeManager(resource), RESOURCE).open(), resource


def acquiring(work_polls: int = 0) -> tuple[KeysightMSO, FakeScope]:
    """A scope whose state follows its acquisitions."""
    resource = FakeScope(work_polls)
    return KeysightMSO(FakeManager(resource), RESOURCE).open(), resource


def commands(resource: FakeResource) -> list[str]:
    """What was written other than queries."""
    return [c for c in resource.written if not c.endswith("?")]


def queries(resource: FakeResource) -> list[str]:
    """The queries written."""
    return [c for c in resource.written if c.endswith("?")]


# What set() asks after its commands: nothing of the settings.
SET_QUERIES = ["*OPC?", "SYST:ERR?"]
# A waveform preamble of 3 points, 1 ns apart from -1 ns, 1 mV a count.
PREAMBLE_OF_3 = "+1,+0,+3,+1,+1.0E-09,-1.0E-09,+0,+1.0E-03,+0.0E+00,+32768"
CONDITION = ":OPERegister:CONDition?"
# What end_acquisition() writes to a scope stopped with its remote interface
# enabled.
ENDED = [CONDITION, ":STOP", CONDITION]


def scope_answering(header: str, answer: str) -> tuple[KeysightMSO, FakeResource]:
    """A scope that answers `header`'s query with `answer`, whatever was set."""
    scope, resource = opened()
    resource.echo = lambda h, value: answer if h == header else like_a_scope(h, value)
    return scope, resource


def test_open_neither_clears_nor_writes() -> None:
    resource = FakeResource()
    with KeysightMSO(FakeManager(resource), RESOURCE):
        pass
    assert resource.clears == 0
    assert resource.written == []
    assert resource.timeout == KeysightMSO.TIMEOUT_S * 1000
    assert resource.closed


def test_open_retries_a_refused_connection() -> None:
    resource = FakeResource()
    scope = KeysightMSO(RefusingManager(resource, refusals=2), RESOURCE).open()
    assert scope.inst is resource


def test_open_gives_up_after_its_attempts() -> None:
    manager = RefusingManager(FakeResource(), refusals=3)
    with pytest.raises(pyvisa.errors.VisaIOError):
        KeysightMSO(manager, RESOURCE).connect(attempts=3)


def test_errors_drains_the_queue() -> None:
    scope, resource = opened()
    resource.errors.append(UNDEFINED_HEADER)
    assert scope.errors() == [UNDEFINED_HEADER]
    assert scope.errors() == []


def test_binary_blocks_need_a_pyvisa_resource() -> None:
    scope, resource = opened()
    resource.answers[":MTESt:TITLe?"] = '"CAN-FD(H-L) 1M-2Mbps"'
    with pytest.raises(TypeError):
        scope.get_mask()


@pytest.mark.parametrize("title", ["", '""'])
def test_no_mask_raises_without_asking_for_it(title: str) -> None:
    scope, resource = opened()
    resource.answers[":MTESt:TITLe?"] = title
    with pytest.raises(RuntimeError, match="no mask loaded"):
        scope.get_mask()
    assert ":MTESt:DATA?" not in resource.written


@pytest.mark.parametrize("channel", [0, 5])
def test_no_such_channel_raises_before_sending(channel: int) -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="no analog channel"):
        scope.solo_channel(channel)
    with pytest.raises(ValueError, match="no analog channel"):
        scope.measure_channel(channel, Measurement.VPP)
    assert resource.written == []


def test_wgen_values_out_of_range_raise_before_sending() -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="-1..1"):
        scope.wgen_arb([0.0, 1.5], frequency=1e3, low=0.0, high=1.0)
    with pytest.raises(ValueError, match="not below high"):
        scope.wgen_arb([0.0, 1.0], frequency=1e3, low=1.0, high=1.0)
    with pytest.raises(ValueError, match="1 to 8192 points, not 8193"):
        scope.wgen_arb([0.0] * 8193, frequency=1e3, low=0.0, high=1.0)
    with pytest.raises(ValueError, match="1 to 8192 points, not 0"):
        scope.wgen_arb([], frequency=1e3, low=0.0, high=1.0)
    assert resource.written == []


WGEN_LOW_QUERY = ":WGEN:VOLTage:LOW?"


@pytest.mark.parametrize(
    ("present_low", "low", "high", "levels"),
    [
        # Down, the new low below the present one: the low first.
        ("+0.0E+00", -2.0, -1.0, [":WGEN:VOLTage:LOW -2.0", ":WGEN:VOLTage:HIGH -1.0"]),
        # Up: the high first.
        ("+0.0E+00", 2.0, 3.0, [":WGEN:VOLTage:HIGH 3.0", ":WGEN:VOLTage:LOW 2.0"]),
        # The same low: the high first.
        ("+0.0E+00", 0.0, 1.0, [":WGEN:VOLTage:HIGH 1.0", ":WGEN:VOLTage:LOW 0.0"]),
    ],
)
def test_wgen_arb_sends_the_levels_in_the_order_that_never_crosses(
    present_low: str, low: float, high: float, levels: list[str]
) -> None:
    scope, resource = opened()
    resource.answers[WGEN_LOW_QUERY] = present_low
    scope.wgen_arb([0.0, 1.0, -0.5], frequency=2083.3333333, low=low, high=high)
    assert resource.written == [
        # Off before anything else, not waited for.
        ":WGEN:OUTPut OFF",
        "SYST:ERR?",
        ":WGEN:FUNCtion ARBitrary",
        ":WGEN:ARBitrary:INTerpolate ON",
        ":WGEN:ARBitrary:DATA 0,1,-0.5",
        ":WGEN:FREQuency 2083.3333333",
        ":WGEN:OUTPut:LOAD ONEMeg",
        *SET_QUERIES,
        # The low the generator has, after the function and the load.
        WGEN_LOW_QUERY,
        *levels,
        *SET_QUERIES,
        ":WGEN:OUTPut ON",
        "SYST:ERR?",
    ]


@pytest.mark.parametrize(
    "refused", [":WGEN:ARBitrary:DATA", ":WGEN:VOLTage:HIGH", ":WGEN:VOLTage:LOW"]
)
def test_wgen_arb_refused_leaves_the_output_off(refused: str) -> None:
    scope, resource = opened()
    resource.answers[WGEN_LOW_QUERY] = "+0.0E+00"
    resource.refused.add(refused)
    with pytest.raises(ScpiError, match="settings refused"):
        scope.wgen_arb([0.0, 1.0], frequency=1e3, low=0.0, high=2.0)
    assert resource.written[0] == ":WGEN:OUTPut OFF"
    assert ":WGEN:OUTPut ON" not in resource.written
    assert resource.answers[":WGEN:OUTPut?"] == "0"


def test_wgen_arb_sends_no_level_when_the_waveform_is_refused() -> None:
    scope, resource = opened()
    resource.refused.add(":WGEN:ARBitrary:DATA")
    with pytest.raises(ScpiError, match="settings refused"):
        scope.wgen_arb([0.0, 1.0], frequency=1e3, low=0.0, high=2.0)
    assert not any(w.startswith(":WGEN:VOLTage") for w in resource.written)


def test_wgen_off_writes_and_checks_the_error_queue() -> None:
    scope, resource = opened()
    scope.wgen_off()
    assert resource.written == [":WGEN:OUTPut OFF", "SYST:ERR?"]


def test_a_refused_wgen_output_raises() -> None:
    scope, resource = opened()
    resource.refused.add(":WGEN:OUTPut")
    with pytest.raises(ScpiError, match="wavegen output refused"):
        scope.wgen_off()


def test_wgen_getters() -> None:
    scope, resource = opened()
    resource.answers |= {
        ":WGEN:OUTPut?": "1",
        ":WGEN:ARBitrary:DATA:ATTRibute:POINts?": "+480",
    }
    assert scope.wgen_output() is True
    assert scope.wgen_points() == 480


@pytest.mark.parametrize(("answer", "on"), [("0", False), ("1", True)])
def test_mask_test_on(answer: str, on: bool) -> None:
    scope, resource = opened()
    resource.answers[":MTESt:ENABle?"] = answer
    assert scope.mask_test_on() is on


def test_stop_mask_test_checks_that_it_is_off() -> None:
    scope, resource = opened()
    resource.answers[":MTESt:ENABle?"] = "1"
    scope.stop_mask_test()
    assert commands(resource) == [":MTESt:ENABle OFF"]
    assert resource.written[-1] == ":MTESt:ENABle?"


def test_stop_mask_test_sends_nothing_with_the_test_off() -> None:
    scope, resource = opened()
    resource.answers[":MTESt:ENABle?"] = "0"
    scope.stop_mask_test()
    assert commands(resource) == []


def test_a_mask_test_left_on_raises() -> None:
    scope, resource = scope_answering(":MTESt:ENABle", "1")
    resource.answers[":MTESt:ENABle?"] = "1"
    with pytest.raises(RuntimeError, match="mask test still on"):
        scope.stop_mask_test()


def test_stop_mask_test_over_usb_raises_without_sending() -> None:
    resource = FakeResource()
    resource.answers[":MTESt:ENABle?"] = "1"
    scope = KeysightMSO(FakeManager(resource), "USB0::0x0957::0x17B2::X::0::INSTR")
    with pytest.raises(RuntimeError, match="front panel"):
        scope.open().stop_mask_test()
    assert resource.written == [":MTESt:ENABle?"]


def test_preset_turns_the_mask_test_off_first() -> None:
    scope, resource = opened()
    resource.answers[":MTESt:ENABle?"] = "1"
    scope.preset()
    assert commands(resource) == [":MTESt:ENABle OFF", "SYST:PRES"]


def test_reset_turns_the_mask_test_off_first() -> None:
    scope, resource = opened()
    resource.answers[":MTESt:ENABle?"] = "1"
    scope.reset()
    assert commands(resource) == [":MTESt:ENABle OFF", "*RST"]


def test_reset_is_not_sent_with_the_mask_test_still_on() -> None:
    scope, resource = scope_answering(":MTESt:ENABle", "1")
    resource.answers[":MTESt:ENABle?"] = "1"
    with pytest.raises(RuntimeError, match="mask test still on"):
        scope.reset()
    assert "*RST" not in resource.written


def test_reset_over_usb_is_not_sent_with_the_mask_test_on() -> None:
    resource = FakeResource(echo=like_a_scope)
    resource.answers[":MTESt:ENABle?"] = "1"
    scope = KeysightMSO(FakeManager(resource), "USB0::0x0957::0x17B2::X::INSTR").open()
    with pytest.raises(RuntimeError, match="front panel"):
        scope.reset()
    assert resource.written == [":MTESt:ENABle?"]


def test_start_canfd_eye_turns_the_mask_test_on_then_starts() -> None:
    scope, resource = opened()
    scope.start_canfd_eye(2e6)
    # Neither is waited for.
    assert resource.written == [
        ":MTESt:ENABle ON",
        "SYST:ERR?",
        ":MTES:TSEQ:CAN:FD 2000000",
        "SYST:ERR?",
    ]


def test_start_canfd_eye_does_not_start_with_the_mask_test_refused() -> None:
    scope, resource = opened()
    resource.refused.add(":MTESt:ENABle")
    with pytest.raises(ScpiError, match="mask test not turned on"):
        scope.start_canfd_eye(2e6)
    assert not any(c.startswith(":MTES:TSEQ") for c in resource.written)


def test_start_canfd_eye_raises_on_a_refused_rate() -> None:
    scope, resource = opened()
    resource.refused.add(":MTES:TSEQ:CAN:FD")
    with pytest.raises(ScpiError, match="eye test not started"):
        scope.start_canfd_eye(1.0)


def test_mask_counts_reads_the_failed_before_the_tested() -> None:
    scope, resource = opened()
    resource.answers.update(
        {
            ":MTESt:COUNt:WAVeforms?": "1200",
            ":MTESt:COUNt:FWAVeforms?": "3",
            ":MTESt:COUNt:TIME?": "+1.5E+00",
        }
    )
    assert scope.mask_counts() == (1200, 3, 1.5)
    assert resource.written == [
        ":MTESt:COUNt:FWAVeforms?",
        ":MTESt:COUNt:WAVeforms?",
        ":MTESt:COUNt:TIME?",
    ]


@pytest.mark.parametrize(
    ("reset", "command", "match"),
    [
        ("reset_mask_counts", ":MTESt:COUNt:RESet", "mask count reset failed"),
        ("reset_can_counts", ":SBUS1:CAN:COUNt:RESet", "CAN count reset failed"),
    ],
)
def test_a_count_reset_checks_the_error_queue(
    reset: str, command: str, match: str
) -> None:
    scope, resource = opened()
    getattr(scope, reset)()
    assert resource.written == [command, "SYST:ERR?"]
    resource.errors.append(UNDEFINED_HEADER)
    with pytest.raises(ScpiError, match=match):
        getattr(scope, reset)()


def can_bus(**settings: float) -> CanFdBus:
    """A 1M/5M bus sampled at 75 %, dominant high, `settings` over that."""
    defaults = {
        "nominal_bps": 1e6,
        "data_bps": 5e6,
        "sample_point_pct": 75.0,
        "data_sample_point_pct": 75.0,
        "level_v": 0.7,
    }
    return CanFdBus(**(defaults | settings))


@pytest.mark.parametrize(
    ("setting", "value", "match"),
    [
        ("nominal_bps", 5_000.0, "nominal bit rate 5000.0 bit/s not from"),
        ("nominal_bps", 4.5e6, "nominal bit rate 4500000.0 bit/s not from"),
        ("data_bps", 12e6, "data bit rate 12000000.0 bit/s not from"),
        ("sample_point_pct", 20.0, "sample point 20.0 % not from 30.0 to 90.0"),
        (
            "data_sample_point_pct",
            95.0,
            "data sample point 95.0 % not from 30.0 to 90.0",
        ),
    ],
)
def test_a_bus_the_decoder_would_not_take_raises(
    setting: str, value: float, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        can_bus(**{setting: value})


def test_the_decoder_takes_5_mbit_nominal_and_the_limits() -> None:
    can_bus(nominal_bps=5e6, data_bps=10e6)
    can_bus(nominal_bps=10e3, data_bps=10e3, sample_point_pct=30.0)
    can_bus(sample_point_pct=90.0, data_sample_point_pct=30.0)


def test_canfd_decode_sets_each_setting_then_runs() -> None:
    scope, resource = opened()
    bus = can_bus(nominal_bps=500e3, data_bps=2e6, sample_point_pct=80.0, level_v=-0.7)
    scope.setup_canfd_decode(bus, channel=2, trigger=CanTrigger.ALL_ERRORS)
    assert commands(resource) == [
        ":CHANnel2:SCALe 0.6",
        ":CHANnel2:OFFSet -0.6",
        ":TRIGger:MODE EDGE",
        ":TRIGger:EDGE:SOURce CHANnel2",
        ":TRIGger:EDGE:SLOPe POSitive",
        ":TRIGger:EDGE:LEVel -0.7",
        ":TRIGger:SWEep NORMal",
        ":SBUS1:MODE CAN",
        ":SBUS1:CAN:SOURce CHANnel2",
        ":SBUS1:CAN:SIGNal:DEFinition DIFL",
        ":SBUS1:CAN:SIGNal:BAUDrate 500000",
        ":SBUS1:CAN:SIGNal:FDBaudrate 2000000",
        ":SBUS1:CAN:SAMPlepoint 80.0",
        ":SBUS1:CAN:FDSPoint 75.0",
        ":SBUS1:CAN:FDSTandard ISO",
        ":SBUS1:DISPlay ON",
        ":LISTer:DISPlay SBUS1",
        ":TRIGger:MODE SBUS1",
        ":SBUS1:CAN:TRIGger ALLerrors",
        ":RUN",
    ]
    # The queue cleared; the settings waited for; :RUN only checked.
    assert queries(resource) == ["SYST:ERR?", *SET_QUERIES, "SYST:ERR?"]
    assert resource.written[-2:] == [":RUN", "SYST:ERR?"]


def test_can_decode_reads_what_the_scope_has() -> None:
    scope, _ = opened()
    bus = can_bus(nominal_bps=500e3, data_bps=2e6, sample_point_pct=80.0, level_v=-0.7)
    scope.setup_canfd_decode(bus, channel=2, trigger=CanTrigger.SOF)
    assert scope.can_decode() == CanDecodeState(
        channel=2,
        signal=CanSignal.DIFF_LOW,
        nominal_bps=500_000,
        data_bps=2_000_000,
        sample_point_pct=80.0,
        data_sample_point_pct=75.0,
        standard=FdStandard.ISO,
    )
    assert scope.decode_display() == DecodeDisplayState(bus=True, lister=Lister.SBUS1)
    assert scope.trigger_mode() is TriggerMode.SBUS1


def test_can_decode_reads_a_state_the_driver_does_not_set() -> None:
    scope, resource = opened()
    resource.answers |= {
        ":SBUS1:CAN:SOURce?": "DIG3",
        ":SBUS1:CAN:SIGNal:DEFinition?": "RX",
        ":SBUS1:CAN:SIGNal:BAUDrate?": "+125000",
        ":SBUS1:CAN:SIGNal:FDBaudrate?": "+1000000",
        ":SBUS1:CAN:SAMPlepoint?": "+8.75E+01",
        ":SBUS1:CAN:FDSPoint?": "+7.00E+01",
        ":SBUS1:CAN:FDSTandard?": "NISO",
        ":SBUS1:DISPlay?": "0",
        ":LISTer:DISPlay?": "ALL",
    }
    decode = scope.can_decode()
    assert decode.channel is None
    assert decode.signal is CanSignal.RX
    assert decode.standard is FdStandard.NON_ISO
    assert scope.decode_display() == DecodeDisplayState(bus=False, lister=Lister.ALL)


def test_canfd_decode_dominant_high() -> None:
    scope, resource = opened()
    scope.setup_canfd_decode(can_bus(), channel=1, trigger=CanTrigger.SOF)
    assert ":SBUS1:CAN:SIGNal:DEFinition DIFH" in resource.written
    assert ":CHANnel1:OFFSet 0.6" in resource.written


def test_canfd_decode_raises_on_a_refused_setting() -> None:
    scope, resource = opened()
    resource.refused.add(":SBUS1:CAN:TRIGger")
    with pytest.raises(ScpiError, match="settings refused"):
        scope.setup_canfd_decode(can_bus(), channel=1, trigger=CanTrigger.SOF)
    assert ":RUN" not in resource.written


def test_canfd_decode_raises_on_an_error_queued_by_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope, resource = opened()
    monkeypatch.setattr(scope, "run", lambda: resource.errors.append(UNDEFINED_HEADER))
    with pytest.raises(ScpiError, match="decode setup failed"):
        scope.setup_canfd_decode(can_bus(), channel=1, trigger=CanTrigger.SOF)


@pytest.mark.parametrize("trigger", list(CanTrigger))
def test_can_trigger_reads_a_short_form(trigger: CanTrigger) -> None:
    scope, resource = opened()
    scope.setup_canfd_decode(can_bus(), channel=1, trigger=trigger)
    assert f":SBUS1:CAN:TRIGger {trigger}" in resource.written
    assert scope.can_trigger() is trigger


def scope_measuring(top: str, base: str, rise: str) -> tuple[KeysightMSO, FakeResource]:
    scope, resource = opened()
    resource.answers |= {
        ":MEAS:vtop? CHAN2": top,
        ":MEAS:vbase? CHAN2": base,
        ":MEAS:risetime? CHAN2": rise,
    }
    return scope, resource


def test_edge() -> None:
    scope, resource = scope_measuring("+2.79E+00", "+8.0E-02", "+2.08E-08")
    edge = scope.edge(2)
    assert edge == Edge(top=2.79, base=0.08, rise_s=20.8e-9)
    assert resource.written[:3] == [":MEAS:DEF THR,STAN", *SET_QUERIES]
    assert edge.level(0.5) == pytest.approx(1.435)


@pytest.mark.parametrize(("mode", "zoomed"), [("MAIN", False), ("WIND", True)])
def test_no_edge_raises_with_what_is_missing_and_the_screen(
    mode: str, zoomed: bool
) -> None:
    scope, resource = scope_measuring("+9.9E+37", "+8.0E-02", "+9.9E+37")
    resource.answers |= {
        ":CHANnel2:SCALe?": "+1.0E+00",
        ":CHANnel2:OFFSet?": "+2.0E+00",
        ":CHANnel2:COUPling?": "DC",
        ":CHANnel2:IMPedance?": "ONEM",
        ":CHANnel2:BWLimit?": "0",
        ":CHANnel2:PROBe?": "+1.0E+00",
        ":CHANnel2:DISPlay?": "1",
        ":TIMebase:MODE?": mode,
        ":TIMebase:SCALe?": "+2.0E-07",
        ":TIMebase:POSition?": "+0.0E+00",
        ":TIMebase:REFerence?": "CENT",
    }
    with pytest.raises(ValueError, match="no top, rise time;") as raised:
        scope.edge(2)
    assert "-2.00 to +6.00 V" in str(raised.value)
    assert ("zoomed" in str(raised.value)) is zoomed


def test_refused_thresholds_raise() -> None:
    scope, resource = scope_measuring("+2.79E+00", "+8.0E-02", "+2.08E-08")
    resource.refused.add(":MEAS:DEF")
    with pytest.raises(ScpiError, match="settings refused"):
        scope.edge(2)


@pytest.mark.parametrize(
    ("input_", "commands"),
    [
        (Input.DC_ONE_MEG, [":CHANnel1:IMPedance ONEMeg", ":CHANnel1:COUPling DC"]),
        (Input.AC_ONE_MEG, [":CHANnel1:IMPedance ONEMeg", ":CHANnel1:COUPling AC"]),
        (Input.DC_FIFTY, [":CHANnel1:COUPling DC", ":CHANnel1:IMPedance FIFTy"]),
    ],
)
def test_an_input_leaves_ac_coupling_before_fifty_ohm(
    input_: Input, commands: list[str]
) -> None:
    assert input_.commands(1) == commands
    assert ChannelSetup(scale_v=1.0, input=input_).commands(1)[:2] == commands


def test_set_channel_sends_each_setting_and_reads_nothing_back() -> None:
    scope, resource = opened()
    setup = ChannelSetup(
        scale_v=0.123456,
        offset_v=-0.25,
        input=Input.DC_FIFTY,
        bandwidth_limit=True,
        probe=10.0,
        display=False,
    )
    scope.set_channel(setup, channel=3)
    assert resource.written == [
        ":CHANnel3:COUPling DC",
        ":CHANnel3:IMPedance FIFTy",
        ":CHANnel3:PROBe 10.0",
        ":CHANnel3:BWLimit ON",
        ":CHANnel3:SCALe 0.123456",
        ":CHANnel3:OFFSet -0.25",
        ":CHANnel3:DISPlay OFF",
        *SET_QUERIES,
    ]


def test_set_channel_leaves_the_probe_alone_by_default() -> None:
    scope, resource = opened()
    scope.set_channel(ChannelSetup(scale_v=0.6), channel=1)
    assert not any(":PROBe" in c for c in resource.written)
    assert ":CHANnel1:IMPedance ONEMeg" in resource.written


def test_channel_reads_what_the_scope_took() -> None:
    scope, resource = opened()
    setup = ChannelSetup(
        scale_v=0.123456,
        offset_v=3.0,
        input=Input.DC_FIFTY,
        bandwidth_limit=True,
        probe=10.0,
    )
    scope.set_channel(setup, channel=3)
    # The scale to three digits, the offset clamped, keywords short.
    assert resource.answers[":CHANnel3:IMPedance?"] == "FIFT"
    assert scope.channel(channel=3) == ChannelState(
        scale_v=0.123,
        offset_v=MAX_OFFSET_V,
        coupling=Coupling.DC,
        impedance=Impedance.FIFTY,
        bandwidth_limit=True,
        probe=10.0,
        display=True,
    )
    assert queries(resource)[len(SET_QUERIES) :] == [
        ":CHANnel3:SCALe?",
        ":CHANnel3:OFFSet?",
        ":CHANnel3:COUPling?",
        ":CHANnel3:IMPedance?",
        ":CHANnel3:BWLimit?",
        ":CHANnel3:PROBe?",
        ":CHANnel3:DISPlay?",
    ]


def test_channel_reads_a_state_the_driver_refuses_to_set() -> None:
    scope, resource = opened()
    resource.answers |= {
        ":CHANnel1:SCALe?": "+5.00E+00",
        ":CHANnel1:OFFSet?": "+0.0E+00",
        ":CHANnel1:COUPling?": "AC",
        ":CHANnel1:IMPedance?": "FIFT",
        ":CHANnel1:BWLimit?": "0",
        ":CHANnel1:PROBe?": "+1.00E+00",
        ":CHANnel1:DISPlay?": "1",
    }
    state = scope.channel(channel=1)
    assert state.coupling is Coupling.AC
    assert state.impedance is Impedance.FIFTY


def test_channel_of_no_channel_raises_before_asking() -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="no analog channel"):
        scope.channel(channel=0)
    assert resource.written == []


def test_an_answer_of_another_type_raises() -> None:
    scope, resource = opened()
    resource.answers[":ACQuire:TYPE?"] = "ETIM"
    with pytest.raises(ValueError, match=":ACQuire:TYPE. answered 'ETIM'"):
        scope.acquire_type()


def test_an_autoprobe_refusing_its_ratio_raises() -> None:
    scope, resource = opened()
    resource.refused.add(":CHANnel2:PROBe")
    with pytest.raises(ScpiError, match="settings refused"):
        scope.set_channel(ChannelSetup(scale_v=0.5, probe=1.0), channel=2)


@pytest.mark.parametrize(
    ("setup", "match"),
    [
        ({"scale_v": 0.0}, "scale must be positive"),
        ({"scale_v": 1.0, "probe": 0.0001}, "probe ratio"),
        ({"scale_v": 1.0, "probe": 20000.0}, "probe ratio"),
    ],
)
def test_a_channel_setup_the_scope_would_not_take_raises(
    setup: dict[str, Any], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        ChannelSetup(**setup)


def test_set_channel_on_no_channel_raises_before_sending() -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="no analog channel"):
        scope.set_channel(ChannelSetup(scale_v=1.0), channel=5)
    assert resource.written == []


def test_set_timebase_sends_each_setting_and_reads_nothing_back() -> None:
    scope, resource = opened()
    scope.set_timebase(
        Timebase(scale_s=200e-9, position_s=-810e-9, reference=TimeReference.LEFT)
    )
    assert resource.written == [
        ":TIMebase:REFerence LEFT",
        ":TIMebase:SCALe 2e-07",
        ":TIMebase:POSition -8.1e-07",
        *SET_QUERIES,
    ]


@pytest.mark.parametrize(
    ("answer", "mode"),
    [
        ("MAIN", TimebaseMode.MAIN),
        ("WIND", TimebaseMode.WINDOW),
        ("XY", TimebaseMode.XY),
        ("ROLL", TimebaseMode.ROLL),
    ],
)
def test_timebase_reads_what_the_scope_has(answer: str, mode: TimebaseMode) -> None:
    scope, resource = opened()
    resource.answers |= {
        ":TIMebase:MODE?": answer,
        ":TIMebase:SCALe?": "+2.00E-07",
        ":TIMebase:POSition?": "-8.10E-07",
        ":TIMebase:REFerence?": "CUST",
    }
    assert scope.timebase() == TimebaseState(
        mode=mode,
        scale_s=200e-9,
        position_s=-810e-9,
        reference=TimeReference.CUSTOM,
    )


def test_a_nonpositive_time_scale_raises() -> None:
    with pytest.raises(ValueError, match="time scale must be positive"):
        Timebase(scale_s=0.0)


EDGE = EdgeTrigger(channel=2, level_v=-0.7, slope=Slope.NEGATIVE, sweep=Sweep.NORMAL)


def test_set_edge_trigger_sends_each_setting_and_reads_nothing_back() -> None:
    scope, resource = opened()
    scope.set_edge_trigger(EDGE)
    assert resource.written == [
        ":TRIGger:MODE EDGE",
        ":TRIGger:EDGE:SOURce CHANnel2",
        ":TRIGger:EDGE:SLOPe NEGative",
        ":TRIGger:EDGE:LEVel -0.7",
        ":TRIGger:SWEep NORMal",
        *SET_QUERIES,
    ]


def test_edge_trigger_reads_what_the_scope_has() -> None:
    scope, resource = opened()
    scope.set_edge_trigger(EDGE)
    assert resource.answers[":TRIGger:EDGE:SOURce?"] == "CHAN2"
    assert scope.edge_trigger() == EdgeTriggerState(
        channel=2, level_v=-0.7, slope=Slope.NEGATIVE, sweep=Sweep.NORMAL
    )
    assert scope.trigger_mode() is TriggerMode.EDGE


@pytest.mark.parametrize("source", ["EXT", "LINE", "DIG7", "WGEN", "NONE"])
def test_an_edge_trigger_on_no_analog_channel_has_none(source: str) -> None:
    scope, resource = opened()
    resource.answers |= {
        ":TRIGger:EDGE:SOURce?": source,
        ":TRIGger:EDGE:LEVel?": "+1.50E+00",
        ":TRIGger:EDGE:SLOPe?": "ALT",
        ":TRIGger:SWEep?": "AUTO",
    }
    assert scope.edge_trigger() == EdgeTriggerState(
        channel=None, level_v=1.5, slope=Slope.ALTERNATE, sweep=Sweep.AUTO
    )


def test_an_edge_trigger_with_no_level_raises() -> None:
    scope, resource = opened()
    resource.answers |= {
        ":TRIGger:EDGE:SOURce?": "NONE",
        ":TRIGger:EDGE:LEVel?": "NONE",
    }
    with pytest.raises(ValueError, match=":TRIGger:EDGE:LEVel. answered 'NONE'"):
        scope.edge_trigger()


@pytest.mark.parametrize(
    ("answer", "mode"),
    [
        ("EDGE", TriggerMode.EDGE),
        ("GLIT", TriggerMode.GLITCH),
        ("SHOL", TriggerMode.SETUP_HOLD),
        ("SBUS2", TriggerMode.SBUS2),
        ("NONE", TriggerMode.NONE),
    ],
)
def test_trigger_mode(answer: str, mode: TriggerMode) -> None:
    scope, resource = opened()
    resource.answers[":TRIGger:MODE?"] = answer
    assert scope.trigger_mode() is mode


def test_a_refused_trigger_setting_raises() -> None:
    scope, resource = opened()
    resource.refused.add(":TRIGger:EDGE:LEVel")
    with pytest.raises(ScpiError, match="settings refused"):
        scope.set_edge_trigger(EDGE)


def test_an_edge_trigger_on_no_channel_raises() -> None:
    with pytest.raises(ValueError, match="no analog channel"):
        EdgeTrigger(channel=0, level_v=1.0)


@pytest.mark.parametrize(
    ("acquire_type", "averages", "commands"),
    [
        (AcquireType.NORMAL, None, [":ACQuire:TYPE NORMal"]),
        (AcquireType.HIGH_RES, None, [":ACQuire:TYPE HRESolution"]),
        (AcquireType.PEAK, None, [":ACQuire:TYPE PEAK"]),
        (AcquireType.AVERAGE, 64, [":ACQuire:TYPE AVERage", ":ACQuire:COUNt 64"]),
    ],
)
def test_set_acquire_type(
    acquire_type: AcquireType, averages: int | None, commands: list[str]
) -> None:
    scope, resource = opened()
    scope.set_acquire_type(acquire_type, averages=averages)
    assert resource.written == [*commands, *SET_QUERIES]


@pytest.mark.parametrize(
    ("acquire_type", "averages", "match"),
    [
        (AcquireType.AVERAGE, None, "averages must be 2 to 65536"),
        (AcquireType.AVERAGE, 1, "averages must be 2 to 65536"),
        (AcquireType.AVERAGE, 65537, "averages must be 2 to 65536"),
        (AcquireType.NORMAL, 8, "only AVERage takes averages"),
    ],
)
def test_set_acquire_type_checks_averages_before_sending(
    acquire_type: AcquireType, averages: int | None, match: str
) -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match=match):
        scope.set_acquire_type(acquire_type, averages=averages)
    assert resource.written == []


@pytest.mark.parametrize(
    ("answer", "acquire_type"),
    [
        ("NORM", AcquireType.NORMAL),
        ("AVER", AcquireType.AVERAGE),
        ("HRES", AcquireType.HIGH_RES),
        ("PEAK", AcquireType.PEAK),
    ],
)
def test_acquire_type_and_averages(answer: str, acquire_type: AcquireType) -> None:
    scope, resource = opened()
    resource.answers |= {":ACQuire:TYPE?": answer, ":ACQuire:COUNt?": "+64"}
    assert scope.acquire_type() is acquire_type
    assert scope.averages() == 64


@pytest.mark.parametrize("state", list(RunState))
def test_run_state(state: RunState) -> None:
    scope, resource = opened()
    resource.answers[":RSTate?"] = str(state)
    assert scope.run_state() is state


def test_acquire_single_waits_for_the_trigger_then_the_end() -> None:
    scope, resource = opened()
    # The latch cleared, then untriggered once, then triggered.  As a 4054A
    # answered through 20 segments: running (8) with the remote interface
    # enabled (16), then stopped with it disabled and Wait Trig (32) set,
    # then enabled again.
    resource.sequences[":TER?"] = deque(["+1", "+0", "+1", "+0"])
    resource.sequences[":OPERegister:CONDition?"] = deque(["+24", "+32", "+48"])
    assert scope.acquire_single(timeout_s=60)
    assert resource.written.count(":OPERegister:CONDition?") == 3
    assert ":SING" in resource.written
    assert ":STOP" not in resource.written
    assert "*OPC?" not in resource.written


def test_acquire_single_stops_when_nothing_triggers() -> None:
    scope, resource = acquiring()
    assert not scope.acquire_single(timeout_s=0.01)
    assert not resource.armed
    assert resource.written[-2:] == [":STOP", CONDITION]
    assert "*OPC?" not in resource.written


def test_acquire_single_ends_a_part_of_the_segments_before_returning() -> None:
    # Stopped with segments acquired, the scope works on them with its
    # remote interface disabled: a command sent then is refused and *OPC?
    # is not answered.
    scope, resource = acquiring(work_polls=3)
    resource.triggers_once = True
    assert not scope.acquire_single(timeout_s=0.01)
    assert SETTINGS_CONFLICT not in resource.errors
    assert resource.disabled_polls == 0
    scope.set_real_time()
    assert scope.acquire_mode() is AcquireMode.REAL_TIME
    assert not resource.errors


def test_acquire_single_cancelled_ends_the_acquisition() -> None:
    scope, resource = acquiring()
    assert not scope.acquire_single(timeout_s=60, cancelled=lambda: True)
    assert not resource.armed
    assert ":STOP" in resource.written


def test_end_acquisition_stops_an_armed_scope_by_status_queries_alone() -> None:
    scope, resource = acquiring()
    scope.single()
    scope.end_acquisition()
    assert not resource.armed
    assert resource.written == [":SING", CONDITION, ":STOP", CONDITION]


def test_end_acquisition_waits_for_the_remote_interface_before_stopping() -> None:
    scope, resource = acquiring(work_polls=2)
    scope.single()
    resource.finish()
    scope.end_acquisition()
    assert resource.written == [
        ":SING",
        CONDITION,
        CONDITION,
        CONDITION,
        ":STOP",
        CONDITION,
    ]
    assert SETTINGS_CONFLICT not in resource.errors


def test_end_acquisition_is_bounded() -> None:
    scope, resource = opened()
    resource.answers[CONDITION] = f"+{RUN}"
    with pytest.raises(TimeoutError, match="acquisition not ended.*condition 8"):
        scope.end_acquisition(timeout_s=0.01)
    assert ":STOP" not in resource.written
    assert "*OPC?" not in resource.written


def test_a_mode_change_ends_an_armed_acquisition_first() -> None:
    # Without it, set()'s *OPC? is left waiting on the acquisition.
    scope, resource = acquiring()
    scope.single()
    scope.set_real_time()
    assert not resource.armed
    scope.single()
    scope.set_segmented(2)
    assert scope.acquire_mode() is AcquireMode.SEGMENTED


# As a 4054A answered, in ASCii format.
PREAMBLE = (
    "+4,+0,+640,+1,+3.12500000E-010,+9.25937500E-007,+0,"
    "+1.30753100E-004,-1.25000000E-002,+32768"
)


def test_preamble_parse() -> None:
    assert Preamble.parse(PREAMBLE) == Preamble(
        format=4,
        type=0,
        points=640,
        count=1,
        x_increment=312.5e-12,
        x_origin=925.9375e-9,
        x_reference=0,
        y_increment=130.7531e-6,
        y_origin=-12.5e-3,
        y_reference=32768,
    )


def test_a_short_preamble_raises() -> None:
    with pytest.raises(ValueError, match="not a waveform preamble"):
        Preamble.parse("+1,+0,+640")


def word_preamble(points: int, x_origin: float = -1e-6) -> Preamble:
    """WORD: 1 ns and 1 mV a step, 0 V at value 32768."""
    return Preamble(1, 0, points, 1, 1e-9, x_origin, 0, 1e-3, 0.0, 32768)


def test_preamble_scales_times_and_volts() -> None:
    preamble = Preamble(1, 0, 3, 1, 2e-9, 16e-9, 1, 0.5e-3, 0.1, 100)
    assert preamble.times() == pytest.approx([14e-9, 16e-9, 18e-9])
    volts = preamble.volts(np.array([100, 300, 50], dtype=np.uint16))
    assert volts == pytest.approx([0.1, 0.2, 0.075])


@pytest.mark.parametrize("y_reference", [128, 32768])
def test_volts_do_not_wrap_at_the_ends_of_the_range(y_reference: int) -> None:
    preamble = Preamble(1, 0, 2, 1, 1e-9, 0.0, 0, 1e-3, 0.0, y_reference)
    volts = preamble.volts(np.array([1, 65535], dtype=np.uint16))
    assert volts == pytest.approx(
        [(1 - y_reference) * 1e-3, (65535 - y_reference) * 1e-3]
    )


def test_a_record_shorter_than_its_preamble_raises() -> None:
    with pytest.raises(RuntimeError, match="2 points, preamble 3"):
        word_preamble(3).volts(np.array([1, 2], dtype=np.uint16))


def test_volts_mark_holes_and_clipped_samples() -> None:
    codes = [HOLE, CLIPPED_LOW, CLIPPED_HIGH, 0x0010, 0x0110, 0xFEF0, 0xFF10, 32768]
    volts = word_preamble(len(codes)).volts(np.array(codes, dtype=np.uint16))
    assert np.isnan(volts[0])
    assert volts[1:3].tolist() == [-np.inf, np.inf]
    # The codes alone: those next to them are samples.
    assert volts[3:] == pytest.approx([(c - 32768) * 1e-3 for c in codes[3:]])


@pytest.mark.parametrize("format_", [0, 4])
def test_volts_of_another_format_raise(format_: int) -> None:
    preamble = dataclasses.replace(word_preamble(1), format=format_)
    with pytest.raises(ValueError, match=f"format {format_}: not WORD"):
        preamble.volts(np.array([1], dtype=np.uint16))


def test_waveform_sets_up_fetches_and_scales(monkeypatch: pytest.MonkeyPatch) -> None:
    scope, resource = opened()
    blocks = FakeBlocks([31768, 32768, 34768])
    monkeypatch.setattr(scope, "message_based", lambda: blocks)
    resource.answers[":TIMebase:MODE?"] = "MAIN"
    resource.answers[":WAVeform:PREamble?"] = (
        "+1,+0,+3,+1,+1.0E-09,-1.0E-09,+0,+1.0E-03,+0.0E+00,+32768"
    )
    waveform = scope.waveform(4)
    assert waveform.times == pytest.approx([-1e-9, 0.0, 1e-9])
    assert waveform.volts == pytest.approx([-1.0, 0.0, 2.0])
    assert blocks.queries == [":WAVeform:DATA?"]
    assert resource.written == [
        ":TIMebase:MODE?",
        ":WAVeform:SOURce CHANnel4",
        ":WAVeform:FORMat WORD",
        ":WAVeform:BYTeorder LSBFirst",
        ":WAVeform:UNSigned ON",
        ":WAVeform:POINts:MODE RAW",
        ":WAVeform:POINts MAXimum",
        *SET_QUERIES,
        ":WAVeform:PREamble?",
    ]


def test_waveform_from_no_channel_raises_before_sending() -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="no analog channel"):
        scope.waveform(0)
    assert resource.written == []


@pytest.mark.parametrize(
    ("measure", "query"),
    [
        (Measurement.FALLTIME, ":MEAS:falltime? CHAN3"),
        (Measurement.NDUTY, ":MEAS:nduty? CHAN3"),
        (Measurement.NWIDTH, ":MEAS:nwidth? CHAN3"),
        (Measurement.OVERSHOOT, ":MEAS:overshoot? CHAN3"),
        (Measurement.PERIOD, ":MEAS:period? CHAN3"),
        (Measurement.PRESHOOT, ":MEAS:preshoot? CHAN3"),
        (Measurement.PWIDTH, ":MEAS:pwidth? CHAN3"),
    ],
)
def test_measure_channel_queries_by_name(measure: Measurement, query: str) -> None:
    scope, resource = opened()
    resource.answers[query] = "+1.25E-06"
    assert scope.measure_channel(3, measure) == 1.25e-6


def test_measure_channel_puts_options_before_the_source() -> None:
    scope, resource = opened()
    resource.answers[":MEAS:vrms? CYCLE,AC,CHAN1"] = "+3.0E-01"
    assert scope.measure_channel(1, Measurement.VRMS, "CYCLE", "AC") == 0.3


@pytest.mark.parametrize(
    ("answer", "value"),
    [("+9.9E+37", math.inf), ("-9.9E+37", -math.inf), ("+9.8E+37", 9.8e37)],
)
def test_no_result_is_infinite(answer: str, value: float) -> None:
    scope, resource = opened()
    resource.answers[":MEAS:period? CHAN1"] = answer
    assert scope.measure_channel(1, Measurement.PERIOD) == value


def test_waveform_refuses_a_zoomed_timebase() -> None:
    scope, resource = opened()
    resource.answers[":TIMebase:MODE?"] = "WIND"
    with pytest.raises(RuntimeError, match="timebase is WINDow"):
        scope.setup_waveform(1)
    assert not any(w.startswith(":WAVeform") for w in resource.written)


def test_solo_channel_sends_each_display_and_reads_nothing_back() -> None:
    scope, resource = opened()
    scope.solo_channel(3)
    assert resource.written == [
        ":CHANnel1:DISPlay OFF",
        ":CHANnel2:DISPlay OFF",
        ":CHANnel3:DISPlay ON",
        ":CHANnel4:DISPlay OFF",
        ":POD1:DISPlay OFF",
        ":POD2:DISPlay OFF",
        *SET_QUERIES,
    ]


def test_a_refused_display_raises() -> None:
    scope, resource = opened()
    resource.refused.add(":POD2:DISPlay")
    with pytest.raises(ScpiError, match="settings refused"):
        scope.solo_channel(1)


def unidentified_probe(channel: int) -> tuple[KeysightMSO, FakeResource]:
    """A scope with the mask test off and, on the channel, a probe it cannot
    identify, as *RST leaves it: 1:1 into 1 Mohm."""
    scope, resource = opened()
    resource.answers |= {
        ":MTESt:ENABle?": "0",
        f":CHANnel{channel}:PROBe:ID?": "NONE",
        f":CHANnel{channel}:PROBe?": "+1.00E+00",
        f":CHANnel{channel}:IMPedance?": "ONEM",
    }
    return scope, resource


def test_prepare_channel_sets_the_input_and_reports_it() -> None:
    scope, resource = unidentified_probe(2)
    probe = scope.prepare_channel(2, input=Input.DC_FIFTY, attenuation=10.0)
    assert probe == ("NONE", 10.0, "FIFT")
    written = commands(resource)
    assert written[0] == "*RST"
    assert written[-3:] == [
        ":CHANnel2:COUPling DC",
        ":CHANnel2:IMPedance FIFTy",
        ":CHANnel2:PROBe 10.0",
    ]
    assert ":CHANnel2:DISPlay ON" in written
    scope.check_probe(2, before=probe)


def test_prepare_channel_without_a_reset_or_an_input() -> None:
    scope, resource = unidentified_probe(1)
    assert scope.prepare_channel(1, reset=False) == ("NONE", 1.0, "ONEM")
    assert not any(
        c.startswith(("*RST", ":CHANnel1:IMP", ":CHANnel1:PROB"))
        for c in commands(resource)
    )


def test_prepare_channel_leaves_a_ratio_that_is_already_so() -> None:
    scope, resource = unidentified_probe(1)
    resource.answers[":CHANnel1:PROBe?"] = "+10.0E+00"
    resource.refused.add(":CHANnel1:PROBe")
    probe = scope.prepare_channel(1, input=Input.DC_FIFTY, attenuation=10.0)
    assert probe == ("NONE", 10.0, "FIFT")
    assert ":CHANnel1:PROBe 10.0" not in resource.written


def test_prepare_channel_raises_on_a_refused_ratio() -> None:
    scope, resource = unidentified_probe(1)
    resource.refused.add(":CHANnel1:PROBe")
    with pytest.raises(ScpiError, match="settings refused"):
        scope.prepare_channel(1, attenuation=10.0)


def test_prepare_channel_raises_on_an_impedance_the_scope_did_not_take() -> None:
    scope, resource = unidentified_probe(1)
    resource.echo = lambda header, value: (
        "ONEM" if header == ":CHANnel1:IMPedance" else like_a_scope(header, value)
    )
    with pytest.raises(SettingsMismatch, match="CHAN1: impedance: expected FIFTy"):
        scope.prepare_channel(1, input=Input.DC_FIFTY)


def test_prepare_channel_raises_on_a_ratio_the_scope_did_not_take() -> None:
    scope, resource = unidentified_probe(1)
    resource.echo = lambda header, value: (
        "+1.00E+00" if header == ":CHANnel1:PROBe" else like_a_scope(header, value)
    )
    with pytest.raises(SettingsMismatch, match="probe ratio: expected 10.0"):
        scope.prepare_channel(1, attenuation=10.0)


def test_prepare_channel_checks_the_ratio_before_sending() -> None:
    scope, resource = unidentified_probe(1)
    with pytest.raises(ValueError, match="probe ratio"):
        scope.prepare_channel(1, attenuation=20000.0)
    assert resource.written == []


def test_check_probe_raises_on_a_change() -> None:
    scope, resource = unidentified_probe(1)
    probe = scope.prepare_channel(1, reset=False)
    resource.answers[":CHANnel1:PROBe?"] = "+10.0E+00"
    with pytest.raises(RuntimeError, match="probe settings changed"):
        scope.check_probe(1, before=probe)


def test_timebase_spanning_centers_the_window() -> None:
    timebase = Timebase.spanning(start_s=-34e-6, end_s=6e-6)
    assert timebase.scale_s == pytest.approx(4e-6)
    assert timebase.position_s == pytest.approx(-14e-6)
    assert timebase.reference is TimeReference.CENTER


# The BRS pulse of a 1M/2M bus sampled at 70 to 80 %.
BRS_GLITCH = GlitchTrigger(
    channel=2, level_v=-0.7, polarity=Polarity.POSITIVE, min_s=825e-9, max_s=925e-9
)


def test_set_glitch_trigger_sends_each_setting_and_reads_nothing_back() -> None:
    scope, resource = opened()
    scope.set_glitch_trigger(BRS_GLITCH)
    assert resource.written == [
        ":TRIGger:MODE GLITch",
        ":TRIGger:GLITch:QUALifier RANGe",
        ":TRIGger:GLITch:RANGe 9.25e-07,8.25e-07",
        ":TRIGger:GLITch:SOURce CHANnel2",
        ":TRIGger:GLITch:POLarity POSitive",
        ":TRIGger:GLITch:LEVel -0.7,CHANnel2",
        ":TRIGger:NREJect ON",
        ":TRIGger:SWEep NORMal",
        *SET_QUERIES,
    ]


def test_glitch_trigger_reads_what_the_scope_has() -> None:
    scope, resource = opened()
    scope.set_glitch_trigger(BRS_GLITCH)
    assert resource.answers[":TRIGger:GLITch:RANGe?"] == "+9.25E-07,+8.25E-07"
    assert resource.answers[":TRIGger:GLITch:LEVel?"] == "-7.00E-01"
    assert scope.glitch_trigger() == GlitchTriggerState(
        channel=2,
        level_v=-0.7,
        polarity=Polarity.POSITIVE,
        qualifier=GlitchQualifier.RANGE,
        min_s=825e-9,
        max_s=925e-9,
        noise_reject=True,
        sweep=Sweep.NORMAL,
    )
    assert scope.trigger_mode() is TriggerMode.GLITCH


def test_a_glitch_range_of_one_time_raises() -> None:
    scope, resource = opened()
    resource.answers[":TRIGger:GLITch:RANGe?"] = "+9.25E-07"
    with pytest.raises(ValueError, match=":TRIGger:GLITch:RANGe. answered"):
        scope.glitch_trigger()


def test_a_refused_glitch_setting_raises() -> None:
    scope, resource = opened()
    resource.refused.add(":TRIGger:GLITch:RANGe")
    with pytest.raises(ScpiError, match="settings refused"):
        scope.set_glitch_trigger(BRS_GLITCH)


@pytest.mark.parametrize(
    ("channel", "min_s", "max_s", "match"),
    [
        (0, 1e-6, 2e-6, "no analog channel"),
        (1, 2e-6, 1e-6, "no pulse from"),
        (1, 0.0, 1e-6, "no pulse from"),
        (1, 5e-9, 1e-6, "shortest pulse 5e-09 s not from 1e-08 to 9.99"),
        (1, 10e-9, 12e-9, "longest pulse 1.2e-08 s not from 1.5e-08 to 10.0"),
        (1, 1.0, 11.0, "longest pulse 11.0 s not from"),
    ],
)
def test_a_glitch_trigger_the_scope_would_not_take_raises(
    channel: int, min_s: float, max_s: float, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        GlitchTrigger(
            channel=channel,
            level_v=0.7,
            polarity=Polarity.NEGATIVE,
            min_s=min_s,
            max_s=max_s,
        )


def test_set_main_timebase() -> None:
    scope, resource = opened()
    scope.set_main_timebase()
    assert resource.written == [":TIMebase:MODE MAIN", *SET_QUERIES]


@pytest.mark.parametrize(("dominant_high", "offset"), [(True, "0.6"), (False, "-0.6")])
def test_set_canfd_channel(dominant_high: bool, offset: str) -> None:
    scope, resource = opened()
    scope.set_canfd_channel(channel=4, dominant_high=dominant_high)
    assert resource.written == [
        ":CHANnel4:SCALe 0.6",
        f":CHANnel4:OFFSet {offset}",
        ":CHANnel4:BWLimit OFF",
        *SET_QUERIES,
    ]


def test_set_canfd_channel_on_no_channel_raises_before_sending() -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="no analog channel"):
        scope.set_canfd_channel(channel=5, dominant_high=True)
    assert resource.written == []


@pytest.mark.parametrize(
    ("bus", "lister", "expected"),
    [
        (True, True, [":SBUS1:DISPlay ON", ":LISTer:DISPlay SBUS1"]),
        (True, False, [":LISTer:DISPlay OFF", ":SBUS1:DISPlay ON"]),
        (False, False, [":LISTer:DISPlay OFF", ":SBUS1:DISPlay OFF"]),
    ],
)
def test_set_decode_display(bus: bool, lister: bool, expected: list[str]) -> None:
    scope, resource = opened()
    scope.set_decode_display(bus=bus, lister=lister)
    assert resource.written == [*expected, *SET_QUERIES]
    wanted = Lister.SBUS1 if lister else Lister.OFF
    assert scope.decode_display() == DecodeDisplayState(bus=bus, lister=wanted)


def test_the_lister_without_its_bus_raises_before_sending() -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="only a displayed bus"):
        scope.set_decode_display(bus=False, lister=True)
    assert resource.written == []


def test_set_segmented_sends_each_setting_and_reads_nothing_back() -> None:
    scope, resource = opened()
    scope.set_segmented(500)
    assert resource.written == [
        *ENDED,
        ":ACQuire:TYPE NORMal",
        ":ACQuire:MODE SEGMented",
        ":ACQuire:SEGMented:COUNt 500",
        *SET_QUERIES,
    ]
    assert resource.answers[":ACQuire:MODE?"] == "SEGM"
    assert scope.acquire_mode() is AcquireMode.SEGMENTED
    assert scope.segments() == 500


@pytest.mark.parametrize("segments", [1, 1001])
def test_set_segmented_checks_the_count_before_sending(segments: int) -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="segments must be 2 to 1000"):
        scope.set_segmented(segments)
    assert resource.written == []


def test_segments_reads_fewer_than_were_asked_for() -> None:
    scope, _ = scope_answering(":ACQuire:SEGMented:COUNt", "+250")
    scope.set_segmented(500)
    assert scope.segments() == 250


def test_set_real_time() -> None:
    scope, resource = opened()
    scope.set_real_time()
    assert resource.written == [*ENDED, ":ACQuire:MODE RTIMe", *SET_QUERIES]
    assert resource.answers[":ACQuire:MODE?"] == "RTIM"
    assert scope.acquire_mode() is AcquireMode.REAL_TIME


def test_acquire_mode_reads_one_the_driver_does_not_set() -> None:
    scope, resource = opened()
    resource.answers[":ACQuire:MODE?"] = "ETIM"
    assert scope.acquire_mode() is AcquireMode.EQUIVALENT_TIME


def test_segments_are_counted_selected_and_tagged() -> None:
    scope, resource = opened()
    resource.answers |= {
        ":WAVeform:SEGMented:COUNt?": "+500",
        ":WAVeform:SEGMented:TTAG?": "+1.25000000E-03",
    }
    assert scope.segment_count() == 500
    scope.select_segment(1)
    scope.select_segment(1000)
    assert commands(resource) == [
        ":ACQuire:SEGMented:INDex 1",
        ":ACQuire:SEGMented:INDex 1000",
    ]
    assert scope.selected_segment() == 1000
    assert scope.segment_time_tag() == 1.25e-3


@pytest.mark.parametrize("index", [0, 1001])
def test_no_such_segment_raises_before_sending(index: int) -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="no segment"):
        scope.select_segment(index)
    assert resource.written == []


def test_a_refused_segment_raises() -> None:
    scope, resource = opened()
    resource.refused.add(":ACQuire:SEGMented:INDex")
    with pytest.raises(ScpiError, match="settings refused"):
        scope.select_segment(2)


class FakeSetups:
    """pyvisa's binary-block calls: answers a block query with `block`,
    records what is written."""

    def __init__(self, block: bytes = b"") -> None:
        self.block = block
        self.timeout = 2000.0
        # (message, values) of each block written.
        self.written: list[tuple[str, bytes]] = []

    def query_binary_values(
        self, message: str, datatype: str, container: object
    ) -> bytes:
        return self.block

    def write_binary_values(self, message: str, values: bytes, datatype: str) -> None:
        self.written.append((message, values))


def unanswered_block(
    monkeypatch: pytest.MonkeyPatch, status: StatusCode
) -> tuple[KeysightMSO, FakeResource]:
    """A scope that leaves a block query unanswered, the read failing with
    `status`."""
    scope, resource = opened()
    resource.timeout = scope.TIMEOUT_S * 1000
    blocks = FakeSetups()

    def unanswered(message: str, datatype: str, container: object) -> bytes:
        raise pyvisa.errors.VisaIOError(status)

    monkeypatch.setattr(blocks, "query_binary_values", unanswered)
    monkeypatch.setattr(scope, "message_based", lambda: blocks)
    return scope, resource


def test_an_unanswered_block_query_raises_timeout_and_settles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope, resource = unanswered_block(monkeypatch, StatusCode.error_timeout)
    with pytest.raises(TimeoutError, match=":DISP:DATA"):
        scope.get_png()
    assert resource.clears == 1
    # The class's timeout, not a shorter one.
    assert resource.timeout == 30000


def test_unanswered_waveform_data_raises_timeout_and_settles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope, resource = unanswered_block(monkeypatch, StatusCode.error_timeout)
    with pytest.raises(TimeoutError, match=":WAVeform:DATA"):
        scope.waveform_data()
    assert resource.clears == 1


@pytest.mark.parametrize("load", ["setup", "mask"])
def test_a_block_the_scope_does_not_take_raises_timeout(
    monkeypatch: pytest.MonkeyPatch, load: str
) -> None:
    scope, resource = unanswered_block(monkeypatch, StatusCode.error_timeout)
    resource.answers[":MTESt:ENABle?"] = "0"

    def not_taken(message: str, values: bytes, datatype: str) -> None:
        raise pyvisa.errors.VisaIOError(StatusCode.error_timeout)

    monkeypatch.setattr(scope.message_based(), "write_binary_values", not_taken)
    sent = len(resource.written)
    with pytest.raises(TimeoutError, match="TCPIP"):
        if load == "setup":
            scope.load_setup(b"setup")
        else:
            scope.load_mask("mask")
    # Nothing is waited for after a block not taken.
    assert "*OPC?" not in resource.written[sent:]


def test_a_block_query_failing_otherwise_raises_as_it_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope, resource = unanswered_block(monkeypatch, StatusCode.error_connection_lost)
    with pytest.raises(pyvisa.errors.VisaIOError):
        scope.setup()
    assert resource.clears == 0


def test_an_unanswered_block_query_raises_timeout_when_it_cannot_settle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope, resource = unanswered_block(monkeypatch, StatusCode.error_timeout)

    def dead() -> None:
        raise pyvisa.errors.VisaIOError(StatusCode.error_io)

    monkeypatch.setattr(resource, "clear", dead)
    with pytest.raises(TimeoutError, match=":LISTer:DATA"):
        scope.get_lister()


def cli(
    monkeypatch: pytest.MonkeyPatch, *argv: str, block: bytes = b""
) -> tuple[FakeResource, FakeSetups]:
    """Run the command against a fake scope with the mask test off."""
    resource, blocks = (
        FakeResource(idn="KEYSIGHT,MSO-X 4054A,0,07.60"),
        FakeSetups(block),
    )
    resource.answers[":MTESt:ENABle?"] = "0"
    resource.answers[":MTESt:TITLe?"] = '"a mask"'
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    monkeypatch.setattr(KeysightMSO, "message_based", lambda self: blocks)
    assert keysight_mso.main(list(argv)) == 0
    return resource, blocks


def test_cli_identify(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cli(monkeypatch, "identify")
    assert capsys.readouterr().out == "KEYSIGHT,MSO-X 4054A,0,07.60\n"


def test_cli_opens_the_scope_given(
    monkeypatch: pytest.MonkeyPatch, site_settings: Config
) -> None:
    opened_names: list[str] = []

    class Manager(FakeManager):
        def open_resource(self, resource_name: str, **kwargs: Any) -> object:
            opened_names.append(resource_name)
            return super().open_resource(resource_name, **kwargs)

    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: Manager(FakeResource())
    )
    keysight_mso.main(["--resource", "USB0::0x0957::0x17B2::MY1::0::INSTR", "identify"])
    keysight_mso.main(["identify"])
    assert opened_names == [
        "USB0::0x0957::0x17B2::MY1::0::INSTR",
        site_settings.resource(keysight_mso.CONFIG_SECTION),
    ]


def test_cli_grab_writes_the_png(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    png = b"\x89PNG data"
    cli(monkeypatch, "grab", str(tmp_path / "screen.png"), block=png)
    assert (tmp_path / "screen.png").read_bytes() == png
    assert capsysbinary.readouterr().out == b""
    cli(monkeypatch, "grab", block=png)
    assert capsysbinary.readouterr().out == png


def test_cli_saves_and_restores_a_setup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    setup = bytes(range(256))
    file = tmp_path / "setup.bin"
    cli(monkeypatch, "save", str(file), block=setup)
    assert file.read_bytes() == setup
    resource, blocks = cli(monkeypatch, "restore", str(file))
    assert blocks.written == [(":SYSTem:SETup ", setup)]
    # The mask test off before, and the error queue checked after.
    assert ":MTESt:ENABle?" in resource.written
    assert resource.written[-2:] == ["*OPC?", "SYST:ERR?"]


def test_cli_save_writes_over_no_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "setup.bin"
    file.write_bytes(b"kept")
    with pytest.raises(FileExistsError):
        cli(monkeypatch, "save", str(file), block=b"new")
    assert file.read_bytes() == b"kept"


def test_load_mask_leaves_the_sequence_line_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope, resource = opened()
    blocks = FakeSetups()
    monkeypatch.setattr(scope, "message_based", lambda: blocks)
    scope.load_mask(
        "setup\r\n:CHAN%d:DISP ON\r\n:MTES:TSEQ:CAN:FD 2000000\r\n:RUN\r\n",
        channel=3,
    )
    ((message, block),) = blocks.written
    assert message == ":MTESt:DATA "
    # Sent inside the mask, the line wedged the scope.
    assert block == b"setup\n:CHAN3:DISP ON\n:RUN\n"
    assert not any("TSEQ" in command for command in resource.written)


@pytest.mark.parametrize(
    "line", [":MTES:TSEQ:CAN:FD 2E+6", ":MTESt:TSEQ:CAN:FD 2000000", ":mtes:tseq 1"]
)
def test_load_mask_leaves_out_any_form_of_the_sequence_line(
    monkeypatch: pytest.MonkeyPatch, line: str
) -> None:
    scope, _ = opened()
    blocks = FakeSetups()
    monkeypatch.setattr(scope, "message_based", lambda: blocks)
    scope.load_mask(f"setup\n{line}\n:RUN\n")
    assert blocks.written == [(":MTESt:DATA ", b"setup\n:RUN\n")]


def test_cli_saves_and_restores_a_mask(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mask = b"MASK_FILE_548XX\n\nsetup\n:CHAN2:DISP ON\n"
    file = tmp_path / "eye.msk"
    cli(monkeypatch, "save-mask", str(file), block=mask)
    assert file.read_bytes() == mask
    resource, blocks = cli(monkeypatch, "restore-mask", str(file))
    assert blocks.written == [(":MTESt:DATA ", mask)]
    # The mask test off before, and the error queue checked after.
    assert ":MTESt:ENABle?" in resource.written
    assert resource.written[-2:] == ["*OPC?", "SYST:ERR?"]


def test_cli_save_mask_writes_over_no_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "eye.msk"
    file.write_bytes(b"kept")
    with pytest.raises(FileExistsError):
        cli(monkeypatch, "save-mask", str(file), block=b"new")
    assert file.read_bytes() == b"kept"


@pytest.mark.parametrize(
    ("options", "channel"), [([], b"1"), (["--channel", "3"], b"3")]
)
def test_cli_restore_mask_fills_in_the_channel(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    options: list[str],
    channel: bytes,
) -> None:
    file = tmp_path / "eye.msk"
    file.write_bytes(b":CHAN%d:DISP ON\r\n")
    _, blocks = cli(monkeypatch, "restore-mask", str(file), *options)
    assert blocks.written == [(":MTESt:DATA ", b":CHAN" + channel + b":DISP ON\n")]


def test_cli_restore_mask_refuses_a_channel_the_file_has_no_place_for(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    file = tmp_path / "eye.msk"
    file.write_bytes(b":CHAN2:DISP ON\n")
    with pytest.raises(ValueError, match="has no %d"):
        cli(monkeypatch, "restore-mask", str(file), "--channel", "3")


def test_load_setup_raises_on_a_queued_error(monkeypatch: pytest.MonkeyPatch) -> None:
    scope, resource = opened()
    resource.answers[":MTESt:ENABle?"] = "0"
    blocks = FakeSetups()
    monkeypatch.setattr(scope, "message_based", lambda: blocks)

    def refuse(message: str, values: bytes, datatype: str) -> None:
        resource.errors.append(UNDEFINED_HEADER)

    monkeypatch.setattr(blocks, "write_binary_values", refuse)
    with pytest.raises(ScpiError, match="setup load failed"):
        scope.load_setup(b"not a setup")


def test_cli_prints_the_error_queue(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeResource()
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    original = KeysightMSO.open

    def open_then_queue(self: KeysightMSO) -> KeysightMSO:
        scope = original(self)
        resource.errors.append(UNDEFINED_HEADER)
        return scope

    monkeypatch.setattr(KeysightMSO, "open", open_then_queue)
    assert keysight_mso.main(["errors"]) == 0
    assert capsys.readouterr().out == UNDEFINED_HEADER + "\n"


def test_cli_status_prints_the_settings_read_back(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = FakeResource()
    resource.answers |= {
        ":RSTate?": "STOP",
        ":TRIGger:MODE?": "EDGE",
        ":ACQuire:TYPE?": "NORM",
        ":ACQuire:MODE?": "RTIM",
        ":TIMebase:MODE?": "MAIN",
        ":TIMebase:SCALe?": "+2.00E-07",
        ":TIMebase:POSition?": "-8.10E-07",
        ":TIMebase:REFerence?": "CENT",
    }
    for channel in keysight_mso.CHANNELS:
        resource.answers |= {
            f":CHANnel{channel}:SCALe?": "+5.00E-01",
            f":CHANnel{channel}:OFFSet?": "+0.0E+00",
            f":CHANnel{channel}:COUPling?": "DC",
            f":CHANnel{channel}:IMPedance?": "ONEM",
            f":CHANnel{channel}:BWLimit?": "0",
            f":CHANnel{channel}:PROBe?": "+1.00E+01",
            f":CHANnel{channel}:DISPlay?": str(int(channel == 1)),
        }
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert keysight_mso.main(["status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[:4] == [
        "run state: STOP",
        "trigger mode: EDGE",
        "acquire: type NORMal, mode RTIMe",
        "timebase: mode MAIN, scale_s 2e-07, position_s -8.1e-07, reference CENTer",
    ]
    assert lines[4:] == [
        f"channel {channel}: scale_v 0.5, offset_v 0.0, coupling DC, impedance"
        f" ONEMeg, bandwidth_limit False, probe 10.0, display {channel == 1}"
        for channel in keysight_mso.CHANNELS
    ]


def test_waveform_asks_for_the_points_given(monkeypatch: pytest.MonkeyPatch) -> None:
    scope, resource = opened()
    monkeypatch.setattr(scope, "message_based", lambda: FakeBlocks([0, 0, 0]))
    resource.answers[":TIMebase:MODE?"] = "MAIN"
    resource.answers[":WAVeform:PREamble?"] = PREAMBLE_OF_3
    scope.waveform(1, points=1000)
    assert ":WAVeform:POINts 1000" in resource.written
    assert ":WAVeform:POINts MAXimum" not in resource.written


@pytest.mark.parametrize("points", [99, 10_000_001])
def test_waveform_refuses_points_before_sending(points: int) -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match=f"{points} points: not 100 to 10000000"):
        scope.waveform(1, points=points)
    assert resource.written == []


def acquire_cli(
    monkeypatch: pytest.MonkeyPatch, *argv: str, triggers: bool = True
) -> FakeResource:
    """Run the command's acquire against a fake scope, stopped, that
    triggers at once or never, each channel's record 3 points."""
    resource = FakeResource(idn="KEYSIGHT,MSO-X 4054A,0,07.60")
    resource.answers[":TIMebase:MODE?"] = "MAIN"
    resource.answers[":WAVeform:PREamble?"] = PREAMBLE_OF_3
    resource.answers[":TER?"] = "+1" if triggers else "+0"
    resource.answers[CONDITION] = f"+{REMOTE}"
    blocks = FakeBlocks([31768, 32768, 34768], [33768, HOLE, CLIPPED_HIGH])
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    monkeypatch.setattr(KeysightMSO, "message_based", lambda self: blocks)
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    assert keysight_mso.main(["acquire", *argv]) == 0
    return resource


def test_cli_acquire_takes_a_single_and_writes_csv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    out = tmp_path / "record.csv"
    argv = [str(out), "--channel", "1", "--channel", "4", "--samples", "100"]
    resource = acquire_cli(monkeypatch, *argv)
    assert out.read_text().splitlines() == [
        "# revision: abc1234",
        "time_s,channel1_v,channel4_v",
        "-1e-09,-1.0,1.0",
        "0.0,0.0,nan",
        "1e-09,2.0,inf",
    ]
    written = resource.written
    single = written.index(":SING")
    assert written.index(":WAVeform:POINts 100") < single
    assert written.index(":WAVeform:SOURce CHANnel4") > single
    assert ":WAVeform:POINts MAXimum" not in written


def test_cli_acquire_without_samples_takes_every_point(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = acquire_cli(monkeypatch)
    assert ":WAVeform:POINts MAXimum" in resource.written
    assert capsys.readouterr().out.splitlines()[1] == "time_s,channel1_v"


def test_cli_acquire_untriggered_raises_after_stopping(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(TimeoutError, match="no record in 0.01 s"):
        acquire_cli(monkeypatch, "--timeout", "10m", triggers=False)


def test_cli_acquire_refuses_the_samples_before_acquiring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = FakeResource(idn="KEYSIGHT,MSO-X 4054A,0,07.60")
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    with pytest.raises(ValueError, match="50 points"):
        keysight_mso.main(["acquire", "--samples", "50"])
    assert ":SING" not in resource.written
