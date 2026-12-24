"""A fake Siglent SSA3000X Plus behind a fake pyvisa resource, for tests."""

from collections import deque

from fake_scpi import FakeManager, FakeResource

from ee_instruments.siglent_ssa3000x import (
    EVENT_STATUS,
    OPERATION_COMPLETE,
    TRACE_DATA,
    TRACE_POINTS,
    SiglentSSA3000X,
)

RESOURCE = "TCPIP::analyzer::INSTR"
# The identity of an SSA3021X Plus, its serial number made up.
IDN = "Siglent Technologies,SSA3021X Plus,SSA3XXXX0X00000,3.2.2.6.3R16"
# The standard event status register's execution and command error bits.
EXECUTION_ERROR = 1 << 4
COMMAND_ERROR = 1 << 5
REFERENCE_LEVEL = ":DISPlay:WINDow:TRACe:Y:RLEVel"
MARKER_X = ":CALCulate:MARKer1:X"
MARKER_FUNCTION = ":CALCulate:MARKer1:FUNCtion"
DETECTOR = ":DETector:TRACe1"
# The units a number is sent with.
UNITS = (" Hz", " DBM", " dB", " s")
# What the queries of the settings answer after a preset.
PRESET = {
    ":FREQuency:STARt?": "0",
    ":FREQuency:STOP?": "2100000000",
    ":DISPlay:WINDow:TRACe:Y:RLEVel?": "0.00",
    ":UNIT:POWer?": "DBM",
    ":DETector:TRACe1?": "POS",
    ":POWer:ATTenuation?": "20",
    ":POWer:ATTenuation:AUTO?": "1",
    ":POWer:GAIN?": "0",
    ":BWIDth?": "1000000",
    ":BWIDth:AUTO?": "1",
    ":BWIDth:VIDeo?": "1000000",
    ":BWIDth:VIDeo:AUTO?": "1",
    ":SWEep:TIME?": "0.312416",
    ":SWEep:TIME:AUTO?": "1",
    ":SWEep:COUNt?": "1",
    ":INITiate:CONTinuous?": "1",
    ":DISPlay:WINDow:TRACe:Y:PDIVision?": "10",
    ":TRACe1:MODE?": "WRITE",
    ":AVERage:TYPE?": "LOGPower",
    ":AVERage:TRACe1:COUNt?": "1",
    ":CALCulate:MARKer1:X?": "300000000",
    ":CALCulate:MARKer1:Y?": "-10.67",
    ":OUTPut?": "0",
    ":SOURce:POWer?": "-2.000000000E+01",
    ":SOURce:CORRection:OFFSet?": "0.000000000E+00",
    ":CALCulate:NTData?": "0",
    ":DISPlay:WINDow:TRACe:Y:NRLevel?": "0.000000000E+00",
    ":DISPlay:WINDow:TRACe:Y:NRPosition?": "100",
    TRACE_DATA: ",".join(["-50.00"] * TRACE_POINTS) + ",",
}


def like_an_ssa(header: str, value: str) -> str:
    """A number answered without its unit, ON and OFF as 1 and 0."""
    if value in ("ON", "OFF"):
        return str(int(value == "ON"))
    for unit in UNITS:
        if value.endswith(unit):
            return value.removesuffix(unit)
    return value


class FakeSSA(FakeResource):
    """An SSA3000X Plus: no error queue query; `*ESR?` answers the command
    error bit if a header in `refused` was sent since it was last read, and
    clears it; `*OPC?` answers `completions` in turn, then 1.

    As an SSA3021X Plus did: the marker's X sent with the frequency the
    marker has sets the execution error bit, and is taken; with `snaps`,
    the marker goes to the nearest trace point.  The marker's noise
    function selects the average detector, and off leaves it.  The marker
    reads `noise_readings` in turn, one for each sweep taken with the
    noise function on; before a sweep with it on, the reading is the old
    trace's.  The trace held is normalized or not (`trace_normalized`) as
    normalization was when it was swept.  A reference level above the
    attenuation less 20 dB, less 20 more with the preamplifier on, is set
    to that with no error, the attenuation taken for 50 dB when coupled;
    the preamplifier turned on lowers the level likewise, or raises a
    coupled attenuation."""

    def __init__(self, idn: str = IDN) -> None:
        super().__init__(idn=idn, echo=like_an_ssa)
        self.answers.update(PRESET)
        # What *OPC? answers, in turn, before it answers 1.
        self.completions: deque[str] = deque()
        # The resource's timeout, ms, when each *OPC? was written.
        self.complete_timeouts: list[float] = []
        # Error bits set since *ESR? was last read.
        self.register = 0
        self.snaps = False
        # The noise marker's reading after each sweep with it on.
        self.noise_readings: deque[str] = deque()
        # Whether the trace held was taken with normalization on: it
        # changes only with a sweep.
        self.trace_normalized = False

    def _write(self, message: str) -> None:
        header, _, value = message.partition(" ")
        if header == MARKER_X:
            if self.snaps:
                start, stop = (
                    float(self.answers[f":FREQuency:{end}?"])
                    for end in ("STARt", "STOP")
                )
                step = (stop - start) / (TRACE_POINTS - 1)
                point = round((float(value.removesuffix(" Hz")) - start) / step)
                value = f"{start + point * step!r} Hz"
                message = f"{header} {value}"
            present = float(self.answers[f"{MARKER_X}?"])
            if float(value.removesuffix(" Hz")) == present:
                self.register |= EXECUTION_ERROR
        if header == REFERENCE_LEVEL:
            level = min(float(value.removesuffix(" DBM")), self._highest())
            message = f"{header} {level!r} DBM"
        if message == ":INITiate:IMMediate":
            self.trace_normalized = self.answers[":CALCulate:NTData?"] == "1"
        if message == f"{MARKER_FUNCTION} NOISe":
            self.answers[f"{DETECTOR}?"] = "AVER"
        elif (
            message == ":INITiate:IMMediate"
            and self.answers.get(f"{MARKER_FUNCTION}?") == "NOISe"
            and self.noise_readings
        ):
            self.answers[":CALCulate:MARKer1:Y?"] = self.noise_readings.popleft()
        super()._write(message)
        if header in (":POWer:GAIN", ":POWer:ATTenuation"):
            self._fit()

    def _gain(self) -> float:
        return 20.0 if self.answers[":POWer:GAIN?"] == "1" else 0.0

    def _highest(self) -> float:
        """The highest reference level at the attenuation and the
        preamplifier's state, or with the attenuation coupled at 50 dB."""
        coupled = self.answers[":POWer:ATTenuation:AUTO?"] == "1"
        attenuation = 50.0 if coupled else float(self.answers[":POWer:ATTenuation?"])
        return attenuation - self._gain() - 20.0

    def _fit(self) -> None:
        """After the preamplifier or the attenuation changed: a coupled
        attenuation follows the reference level, and one set lowers a
        reference level it no longer allows."""
        level = float(self.answers[f"{REFERENCE_LEVEL}?"])
        if self.answers[":POWer:ATTenuation:AUTO?"] == "1":
            attenuation = min(max(level + 20.0 + self._gain(), 0.0), 50.0)
            self.answers[":POWer:ATTenuation?"] = str(int(attenuation))
        self.answers[f"{REFERENCE_LEVEL}?"] = repr(min(level, self._highest()))

    def _answer(self, query: str) -> str:
        assert query != "SYST:ERR?", "not in the programming guide"
        if query == EVENT_STATUS:
            register = self.register | (COMMAND_ERROR if self.errors else 0)
            self.register = 0
            self.errors.clear()
            return str(register)
        if query == OPERATION_COMPLETE:
            self.complete_timeouts.append(self.timeout)
            return self.completions.popleft() if self.completions else "1"
        return super()._answer(query)


def analyzer(idn: str = IDN) -> tuple[SiglentSSA3000X, FakeSSA]:
    """An analyzer opened, and its resource, what opening wrote dropped."""
    resource = FakeSSA(idn)
    opened = SiglentSSA3000X(FakeManager(resource), RESOURCE).open()
    resource.written.clear()
    resource.complete_timeouts.clear()
    return opened, resource
