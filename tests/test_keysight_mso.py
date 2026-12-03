import math
from collections import deque
from typing import Any

import numpy as np
import pytest
import pyvisa
from fake_scpi import (
    UNDEFINED_HEADER,
    FakeBlocks,
    FakeManager,
    FakeResource,
    like_a_scope,
)
from pyvisa.constants import StatusCode

from ee_instruments import keysight_mso
from ee_instruments.keysight_mso import (
    AcquireType,
    CanFdBus,
    CanTrigger,
    ChannelSetup,
    Coupling,
    Edge,
    EdgeTrigger,
    GlitchTrigger,
    Impedance,
    KeysightMSO,
    Measurement,
    Polarity,
    Preamble,
    RunState,
    Slope,
    Sweep,
    Timebase,
    TimeReference,
)
from ee_instruments.scpi import ScpiError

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
    resource = FakeResource(echo=like_a_scope)
    return KeysightMSO(FakeManager(resource), RESOURCE).open(), resource


def commands(resource: FakeResource) -> list[str]:
    """What was written other than queries."""
    return [c for c in resource.written if not c.endswith("?")]


def scope_answering(header: str, answer: str) -> tuple[KeysightMSO, FakeResource]:
    """A scope that reads `header` back as `answer`, whatever was set."""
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
        KeysightMSO(manager, RESOURCE).open(attempts=3)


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
    assert resource.written == []


# How many points the fake wavegen holds.
POINTS_QUERY = ":WGEN:ARBitrary:DATA:ATTRibute:POINts?"


def test_wgen_arb_sets_and_reads_back_each_setting() -> None:
    scope, resource = opened()
    resource.answers[POINTS_QUERY] = "+3"
    scope.wgen_arb([0.0, 1.0, -0.5], frequency=2083.3333333, low=-2.0, high=0.0)
    assert commands(resource) == [
        ":WGEN:FUNCtion ARBitrary",
        ":WGEN:ARBitrary:INTerpolate 1",
        ":WGEN:ARBitrary:DATA 0,1,-0.5",
        ":WGEN:FREQuency 2083.333333",
        ":WGEN:OUTPut:LOAD ONEMeg",
        ":WGEN:VOLTage:HIGH 0.0",
        ":WGEN:VOLTage:LOW -2.0",
        ":WGEN:OUTPut 1",
    ]
    # The points are counted before the frequency is sent.
    written = resource.written
    assert written.index(POINTS_QUERY) < written.index(":WGEN:FREQuency 2083.333333")
    assert resource.answers[":WGEN:FREQuency?"] == "+2.08E+03"


def test_wgen_arb_raises_on_another_number_of_points() -> None:
    scope, resource = opened()
    resource.answers[POINTS_QUERY] = "+2"
    with pytest.raises(ScpiError, match="wavegen points: expected 3, read \\+2"):
        scope.wgen_arb([0.0, 1.0, -0.5], frequency=1e3, low=0.0, high=2.0)
    assert not any(c.startswith(":WGEN:FREQ") for c in resource.written)


def test_wgen_arb_raises_on_a_clamped_level() -> None:
    scope, resource = scope_answering(":WGEN:VOLTage:HIGH", "+5.00E+00")
    resource.answers[POINTS_QUERY] = "+2"
    with pytest.raises(ScpiError, match="wavegen high: expected 8.0"):
        scope.wgen_arb([0.0, 1.0], frequency=1e3, low=0.0, high=8.0)


def test_wgen_arb_raises_on_refused_points() -> None:
    scope, resource = opened()
    resource.refused.add(":WGEN:ARBitrary:DATA")
    with pytest.raises(ScpiError, match="settings refused"):
        scope.wgen_arb([0.0, 1.0], frequency=1e3, low=0.0, high=2.0)


def test_wgen_off_sets_and_reads_back() -> None:
    scope, resource = opened()
    scope.wgen_off()
    assert commands(resource) == [":WGEN:OUTPut 0"]
    assert resource.written[-1] == ":WGEN:OUTPut?"


def test_wgen_left_on_raises() -> None:
    scope, _ = scope_answering(":WGEN:OUTPut", "1")
    with pytest.raises(ScpiError, match="wavegen output: expected 0, read 1"):
        scope.wgen_off()


@pytest.mark.parametrize(("answer", "on"), [("0", False), ("1", True)])
def test_mask_test_on(answer: str, on: bool) -> None:
    scope, resource = opened()
    resource.answers[":MTESt:ENABle?"] = answer
    assert scope.mask_test_on() is on


def test_stop_mask_test_reads_back_that_it_is_off() -> None:
    scope, resource = opened()
    resource.answers[":MTESt:ENABle?"] = "1"
    scope.stop_mask_test()
    assert commands(resource) == [":MTESt:ENABle 0"]
    assert resource.written[-1] == ":MTESt:ENABle?"


def test_stop_mask_test_sends_nothing_with_the_test_off() -> None:
    scope, resource = opened()
    resource.answers[":MTESt:ENABle?"] = "0"
    scope.stop_mask_test()
    assert commands(resource) == []


def test_a_mask_test_left_on_raises() -> None:
    scope, resource = scope_answering(":MTESt:ENABle", "1")
    resource.answers[":MTESt:ENABle?"] = "1"
    with pytest.raises(ScpiError, match="mask test: expected 0, read 1"):
        scope.stop_mask_test()


def test_stop_mask_test_over_usb_raises_without_sending() -> None:
    resource = FakeResource()
    resource.answers[":MTESt:ENABle?"] = "1"
    scope = KeysightMSO(FakeManager(resource), "USB0::0x0957::0x17B2::X::0::INSTR")
    with pytest.raises(RuntimeError, match="front panel"):
        scope.open().stop_mask_test()
    assert resource.written == [":MTESt:ENABle?"]


def test_start_canfd_eye_reads_back_the_mask_test_then_starts() -> None:
    scope, resource = opened()
    scope.start_canfd_eye(2e6)
    assert commands(resource) == [":MTESt:ENABle 1", ":MTES:TSEQ:CAN:FD 2000000"]
    written = resource.written
    assert written.index(":MTESt:ENABle?") < written.index(":MTES:TSEQ:CAN:FD 2000000")
    assert written[-1] == "SYST:ERR?"


def test_start_canfd_eye_does_not_start_with_the_mask_test_off() -> None:
    scope, resource = scope_answering(":MTESt:ENABle", "0")
    with pytest.raises(ScpiError, match="mask test: expected 1, read 0"):
        scope.start_canfd_eye(2e6)
    assert not any(c.startswith(":MTES:TSEQ") for c in resource.written)


def test_start_canfd_eye_raises_on_a_refused_rate() -> None:
    scope, resource = opened()
    resource.refused.add(":MTES:TSEQ:CAN:FD")
    with pytest.raises(ScpiError, match="eye test not started"):
        scope.start_canfd_eye(1.0)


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


def test_canfd_decode_sets_and_reads_back_each_setting() -> None:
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
        ":SBUS1:DISPlay 1",
        ":LISTer:DISPlay SBUS1",
        ":TRIGger:MODE SBUS1",
        ":SBUS1:CAN:TRIGger ALLerrors",
        ":RUN",
    ]
    # The level is read back while the trigger is still the edge's.
    written = resource.written
    assert written.index(":TRIGger:EDGE:LEVel?") < written.index(":SBUS1:MODE CAN")
    assert resource.answers[":SBUS1:CAN:TRIGger?"] == "ALL"
    assert written[-1] == "SYST:ERR?"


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


@pytest.mark.parametrize(
    ("header", "answer", "match"),
    [
        (":SBUS1:CAN:SIGNal:BAUDrate", "+1000100", "CAN bit rate: expected 1000000"),
        (":SBUS1:CAN:SAMPlepoint", "+7.45E+01", "CAN sample point: expected 75.0"),
        (":SBUS1:CAN:FDSPoint", "+7.30E+01", "CAN FD sample point: expected 75.0"),
        (":SBUS1:CAN:SIGNal:DEFinition", "DIFL", "CAN signal: expected DIFH"),
        (":LISTer:DISPlay", "OFF", "lister: expected SBUS1, read OFF"),
        (":TRIGger:MODE", "EDGE", "trigger mode: expected SBUS1, read EDGE"),
    ],
)
def test_canfd_decode_raises_on_a_setting_read_back_otherwise(
    header: str, answer: str, match: str
) -> None:
    scope, _ = scope_answering(header, answer)
    with pytest.raises(ScpiError, match=match):
        scope.setup_canfd_decode(can_bus(), channel=1, trigger=CanTrigger.SOF)


def test_canfd_decode_takes_an_fd_sample_point_a_percent_off() -> None:
    scope, _ = scope_answering(":SBUS1:CAN:FDSPoint", "+7.60E+01")
    scope.setup_canfd_decode(can_bus(), channel=1, trigger=CanTrigger.SOF)


def test_canfd_decode_raises_on_an_error_queued_by_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scope, resource = opened()
    monkeypatch.setattr(scope, "run", lambda: resource.errors.append(UNDEFINED_HEADER))
    with pytest.raises(ScpiError, match="decode setup failed"):
        scope.setup_canfd_decode(can_bus(), channel=1, trigger=CanTrigger.SOF)


@pytest.mark.parametrize("trigger", list(CanTrigger))
def test_a_can_trigger_reads_back_in_its_short_form(trigger: CanTrigger) -> None:
    scope, resource = opened()
    scope.setup_canfd_decode(can_bus(), channel=1, trigger=trigger)
    assert f":SBUS1:CAN:TRIGger {trigger}" in resource.written


def scope_measuring(
    top: str, base: str, rise: str, thresholds: str = "THR,PERC,+90.0,+50.0,+10.0"
) -> tuple[KeysightMSO, FakeResource]:
    scope, resource = opened()
    resource.answers |= {
        ":MEAS:vtop? CHAN2": top,
        ":MEAS:vbase? CHAN2": base,
        ":MEAS:risetime? CHAN2": rise,
        ":MEAS:DEF? THR": thresholds,
    }
    return scope, resource


def test_edge() -> None:
    scope, resource = scope_measuring("+2.79E+00", "+8.0E-02", "+2.08E-08")
    edge = scope.edge(2)
    assert edge == Edge(top=2.79, base=0.08, rise_s=20.8e-9)
    assert ":MEAS:DEF THR,STAN" in resource.written
    assert edge.level(0.5) == pytest.approx(1.435)


def test_no_edge_raises() -> None:
    scope, _ = scope_measuring("+9.9E+37", "+8.0E-02", "+9.9E+37")
    with pytest.raises(ValueError, match="no edge"):
        scope.edge(2)


def test_other_thresholds_raise() -> None:
    scope, _ = scope_measuring(
        "+2.79E+00", "+8.0E-02", "+2.08E-08", "THR,PERC,+80.0,+50.0,+20.0"
    )
    with pytest.raises(ScpiError, match="measurement thresholds"):
        scope.edge(2)


def test_set_channel_sets_and_reads_back_each_setting() -> None:
    scope, resource = opened()
    setup = ChannelSetup(
        scale_v=0.123456,
        offset_v=-0.25,
        coupling=Coupling.DC,
        impedance=Impedance.FIFTY,
        bandwidth_limit=True,
        probe=10.0,
        display=False,
    )
    scope.set_channel(setup, channel=3)
    commands = [c for c in resource.written if not c.endswith("?")]
    assert commands == [
        ":CHANnel3:IMPedance FIFTy",
        ":CHANnel3:PROBe 10.0",
        ":CHANnel3:COUPling DC",
        ":CHANnel3:BWLimit 1",
        ":CHANnel3:SCALe 0.123456",
        ":CHANnel3:OFFSet -0.25",
        ":CHANnel3:DISPlay 0",
    ]
    assert ":CHANnel3:OFFSet?" in resource.written


def test_set_channel_leaves_the_probe_alone_by_default() -> None:
    scope, resource = opened()
    scope.set_channel(ChannelSetup(scale_v=0.6), channel=1)
    assert not any(":PROBe" in c for c in resource.written)
    assert ":CHANnel1:IMPedance ONEMeg" in resource.written


def test_a_clamped_offset_raises() -> None:
    scope, _ = opened()
    with pytest.raises(ScpiError, match="CHAN1 offset: expected 3.0"):
        scope.set_channel(ChannelSetup(scale_v=0.5, offset_v=3.0), channel=1)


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
        (
            {"scale_v": 1.0, "coupling": Coupling.AC, "impedance": Impedance.FIFTY},
            "no AC coupling at 50 ohm",
        ),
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


def test_set_timebase_sets_and_reads_back_each_setting() -> None:
    scope, resource = opened()
    scope.set_timebase(
        Timebase(scale_s=200e-9, position_s=-810e-9, reference=TimeReference.LEFT)
    )
    commands = [c for c in resource.written if not c.endswith("?")]
    assert commands == [
        ":TIMebase:REFerence LEFT",
        ":TIMebase:SCALe 2e-07",
        ":TIMebase:POSition -8.1e-07",
    ]
    assert ":TIMebase:POSition?" in resource.written


def test_a_clamped_time_position_raises() -> None:
    scope, resource = opened()
    resource.echo = lambda header, value: (
        "+0.0E+00" if header == ":TIMebase:POSition" else like_a_scope(header, value)
    )
    with pytest.raises(ScpiError, match="time position: expected 0.001"):
        scope.set_timebase(Timebase(scale_s=1e-6, position_s=1e-3))


def test_a_nonpositive_time_scale_raises() -> None:
    with pytest.raises(ValueError, match="time scale must be positive"):
        Timebase(scale_s=0.0)


def test_set_edge_trigger_sets_and_reads_back_each_setting() -> None:
    scope, resource = opened()
    resource.answers[":CHANnel2:SCALe?"] = "+500E-03"
    scope.set_edge_trigger(
        EdgeTrigger(channel=2, level_v=-0.7, slope=Slope.NEGATIVE, sweep=Sweep.NORMAL)
    )
    commands = [c for c in resource.written if not c.endswith("?")]
    assert commands == [
        ":TRIGger:MODE EDGE",
        ":TRIGger:EDGE:SOURce CHANnel2",
        ":TRIGger:EDGE:SLOPe NEGative",
        ":TRIGger:EDGE:LEVel -0.7",
        ":TRIGger:SWEep NORMal",
    ]
    assert resource.answers[":TRIGger:EDGE:SOURce?"] == "CHAN2"


def test_a_clamped_trigger_level_raises() -> None:
    scope, resource = opened()
    resource.answers[":CHANnel1:SCALe?"] = "+100E-03"
    resource.echo = lambda header, value: (
        "+300E-03" if header == ":TRIGger:EDGE:LEVel" else like_a_scope(header, value)
    )
    with pytest.raises(ScpiError, match="trigger level: expected 5.0"):
        scope.set_edge_trigger(EdgeTrigger(channel=1, level_v=5.0))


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
    assert [c for c in resource.written if not c.endswith("?")] == commands
    assert ":ACQuire:TYPE?" in resource.written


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


@pytest.mark.parametrize("state", list(RunState))
def test_run_state(state: RunState) -> None:
    scope, resource = opened()
    resource.answers[":RSTate?"] = str(state)
    assert scope.run_state() is state


def test_acquire_single_waits_for_the_trigger_then_the_end() -> None:
    scope, resource = opened()
    # The latch cleared, then untriggered once, then triggered; the run bit
    # (8) still set once after the trigger, with Wait Trig (16) also set.
    resource.sequences[":TER?"] = deque(["+1", "+0", "+1", "+0"])
    resource.sequences[":OPERegister:CONDition?"] = deque(["+24", "+0"])
    assert scope.acquire_single(wait_s=60)
    assert resource.written.count(":OPERegister:CONDition?") == 2
    assert ":SING" in resource.written
    assert ":STOP" not in resource.written


def test_acquire_single_stops_when_nothing_triggers() -> None:
    scope, resource = opened()
    resource.answers[":TER?"] = "+0"
    assert not scope.acquire_single(wait_s=0.01)
    assert resource.written[-1] == ":STOP"
    assert ":OPERegister:CONDition?" not in resource.written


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
    """WORD, signed: 1 ns and 1 mV a step, 0 V at value 0."""
    return Preamble(1, 0, points, 1, 1e-9, x_origin, 0, 1e-3, 0.0, 0)


def test_preamble_scales_times_and_volts() -> None:
    preamble = Preamble(1, 0, 3, 1, 2e-9, 16e-9, 1, 0.5e-3, 0.1, 100)
    assert preamble.times() == pytest.approx([14e-9, 16e-9, 18e-9])
    volts = preamble.volts(np.array([100, 300, -100], dtype=np.int16))
    assert volts == pytest.approx([0.1, 0.2, 0.0])


def test_a_record_shorter_than_its_preamble_raises() -> None:
    with pytest.raises(RuntimeError, match="2 points, preamble 3"):
        word_preamble(3).volts(np.array([1, 2], dtype=np.int16))


def test_waveform_sets_up_fetches_and_scales(monkeypatch: pytest.MonkeyPatch) -> None:
    scope, resource = opened()
    blocks = FakeBlocks([-1000, 0, 2000])
    monkeypatch.setattr(scope, "message_based", lambda: blocks)
    resource.answers[":TIMebase:MODE?"] = "MAIN"
    resource.answers[":WAVeform:PREamble?"] = (
        "+1,+0,+3,+1,+1.0E-09,-1.0E-09,+0,+1.0E-03,+0.0E+00,+0"
    )
    waveform = scope.waveform(4)
    assert waveform.times == pytest.approx([-1e-9, 0.0, 1e-9])
    assert waveform.volts == pytest.approx([-1.0, 0.0, 2.0])
    assert blocks.queries == [":WAVeform:DATA?"]
    commands = [c for c in resource.written if not c.endswith("?")]
    assert commands == [
        ":WAVeform:SOURce CHANnel4",
        ":WAVeform:FORMat WORD",
        ":WAVeform:BYTeorder LSBFirst",
        ":WAVeform:UNSigned 0",
        ":WAVeform:POINts:MODE RAW",
        ":WAVeform:POINts MAXimum",
    ]
    assert resource.answers[":WAVeform:BYTeorder?"] == "LSBF"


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
    with pytest.raises(RuntimeError, match="timebase is WIND"):
        scope.setup_waveform(1)
    assert not any(w.startswith(":WAVeform") for w in resource.written)


def test_solo_channel_sets_and_reads_back_each_display() -> None:
    scope, resource = opened()
    scope.solo_channel(3)
    assert commands(resource) == [
        ":CHANnel1:DISPlay 0",
        ":CHANnel2:DISPlay 0",
        ":CHANnel3:DISPlay 1",
        ":CHANnel4:DISPlay 0",
        ":POD1:DISPlay 0",
        ":POD2:DISPlay 0",
    ]
    assert ":POD2:DISPlay?" in resource.written


def test_a_channel_left_on_raises() -> None:
    scope, resource = opened()
    resource.echo = lambda header, value: (
        "1" if header == ":CHANnel2:DISPlay" else like_a_scope(header, value)
    )
    with pytest.raises(ScpiError, match="CHAN2 display: expected 0, read 1"):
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


def test_prepare_channel_sets_and_reads_back_the_input() -> None:
    scope, resource = unidentified_probe(2)
    probe = scope.prepare_channel(2, impedance=Impedance.FIFTY, attenuation=10.0)
    assert probe == ("NONE", 10.0, "FIFT")
    written = commands(resource)
    assert written[0] == "*RST"
    assert written[-2:] == [":CHANnel2:IMPedance FIFTy", ":CHANnel2:PROBe 10.0"]
    assert ":CHANnel2:DISPlay 1" in written
    scope.check_probe(2, probe)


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
    probe = scope.prepare_channel(1, impedance=Impedance.FIFTY, attenuation=10.0)
    assert probe == ("NONE", 10.0, "FIFT")
    assert ":CHANnel1:PROBe 10.0" not in resource.written


def test_prepare_channel_raises_on_a_refused_ratio() -> None:
    scope, resource = unidentified_probe(1)
    resource.refused.add(":CHANnel1:PROBe")
    with pytest.raises(ScpiError, match="settings refused"):
        scope.prepare_channel(1, attenuation=10.0)


def test_prepare_channel_raises_on_an_impedance_not_taken() -> None:
    scope, resource = unidentified_probe(1)
    resource.echo = lambda header, value: (
        "ONEM" if header == ":CHANnel1:IMPedance" else like_a_scope(header, value)
    )
    with pytest.raises(ScpiError, match="CHAN1 impedance: expected FIFTy, read ONEM"):
        scope.prepare_channel(1, impedance=Impedance.FIFTY)


def test_check_probe_raises_on_a_change() -> None:
    scope, resource = unidentified_probe(1)
    probe = scope.prepare_channel(1, reset=False)
    resource.answers[":CHANnel1:PROBe?"] = "+10.0E+00"
    with pytest.raises(RuntimeError, match="probe settings changed"):
        scope.check_probe(1, probe)


def test_timebase_spanning_centers_the_window() -> None:
    timebase = Timebase.spanning(-34e-6, 6e-6)
    assert timebase.scale_s == pytest.approx(4e-6)
    assert timebase.position_s == pytest.approx(-14e-6)
    assert timebase.reference is TimeReference.CENTER


# The BRS pulse of a 1M/2M bus sampled at 70 to 80 %.
BRS_GLITCH = GlitchTrigger(
    channel=2, level_v=-0.7, polarity=Polarity.POSITIVE, min_s=825e-9, max_s=925e-9
)


def test_set_glitch_trigger_sets_and_reads_back_each_setting() -> None:
    scope, resource = opened()
    resource.answers[":CHANnel2:SCALe?"] = "+600E-03"
    scope.set_glitch_trigger(BRS_GLITCH)
    assert commands(resource) == [
        ":TRIGger:MODE GLITch",
        ":TRIGger:GLITch:QUALifier RANGe",
        ":TRIGger:GLITch:RANGe 9.25e-07,8.25e-07",
        ":TRIGger:GLITch:SOURce CHANnel2",
        ":TRIGger:GLITch:POLarity POSitive",
        ":TRIGger:GLITch:LEVel -0.7,CHANnel2",
        ":TRIGger:NREJect 1",
        ":TRIGger:SWEep NORMal",
    ]
    assert resource.answers[":TRIGger:GLITch:RANGe?"] == "+9.25E-07,+8.25E-07"
    assert resource.answers[":TRIGger:GLITch:LEVel?"] == "-7.00E-01"
    assert resource.written[-1] == ":TRIGger:SWEep?"


@pytest.mark.parametrize(
    ("header", "answer", "match"),
    [
        (":TRIGger:GLITch:RANGe", "+9.25E-07,+8.00E-07", "glitch range: expected"),
        (":TRIGger:GLITch:RANGe", "+9.25E-07", "glitch range: expected"),
        (":TRIGger:GLITch:LEVel", "-4.50E-01", "glitch level: expected -0.7"),
        (":TRIGger:GLITch:POLarity", "NEG", "glitch polarity: expected POSitive"),
        (":TRIGger:GLITch:SOURce", "NONE", "glitch source: expected CHANnel2"),
        (":TRIGger:NREJect", "0", "trigger noise reject: expected 1, read 0"),
    ],
)
def test_a_glitch_setting_read_back_otherwise_raises(
    header: str, answer: str, match: str
) -> None:
    scope, resource = scope_answering(header, answer)
    resource.answers[":CHANnel2:SCALe?"] = "+600E-03"
    with pytest.raises(ScpiError, match=match):
        scope.set_glitch_trigger(BRS_GLITCH)


@pytest.mark.parametrize(
    ("channel", "min_s", "max_s", "match"),
    [
        (0, 1e-6, 2e-6, "no analog channel"),
        (1, 2e-6, 1e-6, "no pulse from"),
        (1, 0.0, 1e-6, "no pulse from"),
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


def test_set_main_timebase_sets_and_reads_back() -> None:
    scope, resource = opened()
    scope.set_main_timebase()
    assert commands(resource) == [":TIMebase:MODE MAIN"]
    assert resource.written[-1] == ":TIMebase:MODE?"


def test_a_timebase_left_zoomed_raises() -> None:
    scope, _ = scope_answering(":TIMebase:MODE", "WIND")
    with pytest.raises(ScpiError, match="time base: expected MAIN, read WIND"):
        scope.set_main_timebase()


@pytest.mark.parametrize(("dominant_high", "offset"), [(True, "0.6"), (False, "-0.6")])
def test_set_canfd_channel(dominant_high: bool, offset: str) -> None:
    scope, resource = opened()
    scope.set_canfd_channel(channel=4, dominant_high=dominant_high)
    assert commands(resource) == [
        ":CHANnel4:SCALe 0.6",
        f":CHANnel4:OFFSet {offset}",
        ":CHANnel4:BWLimit 0",
    ]
    assert resource.written[-1] == ":CHANnel4:BWLimit?"


def test_set_canfd_channel_on_no_channel_raises_before_sending() -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="no analog channel"):
        scope.set_canfd_channel(channel=5, dominant_high=True)
    assert resource.written == []


@pytest.mark.parametrize(
    ("bus", "lister", "expected"),
    [
        (True, True, [":SBUS1:DISPlay 1", ":LISTer:DISPlay SBUS1"]),
        (True, False, [":LISTer:DISPlay OFF", ":SBUS1:DISPlay 1"]),
        (False, False, [":LISTer:DISPlay OFF", ":SBUS1:DISPlay 0"]),
    ],
)
def test_set_decode_display(bus: bool, lister: bool, expected: list[str]) -> None:
    scope, resource = opened()
    scope.set_decode_display(bus=bus, lister=lister)
    assert commands(resource) == expected
    assert ":LISTer:DISPlay?" in resource.written


def test_the_lister_without_its_bus_raises_before_sending() -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="only a displayed bus"):
        scope.set_decode_display(bus=False, lister=True)
    assert resource.written == []


def test_set_segmented_sets_and_reads_back_each_setting() -> None:
    scope, resource = opened()
    scope.set_segmented(500)
    assert commands(resource) == [
        ":ACQuire:TYPE NORMal",
        ":ACQuire:MODE SEGMented",
        ":ACQuire:SEGMented:COUNt 500",
    ]
    assert resource.answers[":ACQuire:MODE?"] == "SEGM"
    assert resource.written[-1] == ":ACQuire:SEGMented:COUNt?"


@pytest.mark.parametrize("segments", [1, 1001])
def test_set_segmented_checks_the_count_before_sending(segments: int) -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="segments must be 2 to 1000"):
        scope.set_segmented(segments)
    assert resource.written == []


def test_fewer_segments_than_asked_for_raises() -> None:
    scope, _ = scope_answering(":ACQuire:SEGMented:COUNt", "+250")
    with pytest.raises(ScpiError, match="segments: expected 500, read \\+250"):
        scope.set_segmented(500)


def test_set_real_time_sets_and_reads_back() -> None:
    scope, resource = opened()
    scope.set_real_time()
    assert commands(resource) == [":ACQuire:MODE RTIMe"]
    assert resource.answers[":ACQuire:MODE?"] == "RTIM"


def test_memory_left_segmented_raises() -> None:
    scope, _ = scope_answering(":ACQuire:MODE", "SEGM")
    with pytest.raises(ScpiError, match="acquisition mode: expected RTIMe, read SEGM"):
        scope.set_real_time()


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
    assert scope.segment_time_tag() == 1.25e-3


@pytest.mark.parametrize("index", [0, 1001])
def test_no_such_segment_raises_before_sending(index: int) -> None:
    scope, resource = opened()
    with pytest.raises(ValueError, match="no segment"):
        scope.select_segment(index)
    assert resource.written == []


def test_a_segment_not_selected_raises() -> None:
    scope, _ = scope_answering(":ACQuire:SEGMented:INDex", "+1")
    with pytest.raises(ScpiError, match="segment: expected 2, read \\+1"):
        scope.select_segment(2)
