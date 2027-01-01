"""A fake Siglent SSA3000X Plus behind a fake pyvisa resource, for tests."""

import math
import struct
import time
from collections import deque
from collections.abc import Callable

import pytest
from fake_scpi import FakeManager, FakeResource

from ee_instruments.siglent_ssa3000x import (
    LIMIT_TEST_START,
    LIMIT_TEST_STATE,
    LIMIT_TEST_STOP,
    TRACE_DATA,
    TRACE_POINTS,
    SiglentSSA3000X,
)
from ee_instruments.siglent_ssa3000x_base import (
    EVENT_STATUS,
    OPERATION_COMPLETE,
    OPERATION_COMPLETE_BIT,
    SCREEN,
    SCREEN_END,
    TRIGGER_SOURCE,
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
UNITS = (" Hz", " DBM", " DBUV", " dB", " s")
# What the queries of the settings answer after a preset.
PRESET = {
    ":INSTrument?": "SA",
    # As the SSA3021X Plus answered.
    ":SYSTem:OPTions?": "Meas,EMI,TG,REFL,DM,AM,WDMA,,,,",
    TRIGGER_SOURCE: "IMM",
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
    ":INSTrument:MEASure?": "OFF",
    ":CALCulate:LLINe1:STATe?": "0",
    ":CALCulate:LLINe2:STATe?": "0",
    ":CALCulate:LLINe:TEST:STATe?": "0",
    ":CALCulate:LLINe:CONTrol:DOMain?": "FREQ",
    ":DISPlay:WINDow:TRACe:Y:NRLevel?": "0.000000000E+00",
    ":DISPlay:WINDow:TRACe:Y:NRPosition?": "100",
    TRACE_DATA: ",".join(["-50.00"] * TRACE_POINTS) + ",",
}


class Clock:
    """A clock that sleeping advances, in place of the time module's."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 0.0
        # Each sleep's length, in order.
        self.slept: list[float] = []
        monkeypatch.setattr(time, "monotonic", lambda: self.now)
        monkeypatch.setattr(time, "sleep", self.sleep)

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def bitmap_file(rows: list[list[tuple[int, int, int]]]) -> bytes:
    """A bitmap of 24 bits a pixel from rows of (red, green, blue), the top
    one first."""
    width, height = len(rows[0]), len(rows)
    padding = bytes(-3 * width % 4)
    pixels = b"".join(
        b"".join(bytes(reversed(pixel)) for pixel in row) + padding
        for row in reversed(rows)
    )
    file = struct.pack("<2sI4xI", b"BM", 54 + len(pixels), 54)
    information = struct.pack("<IiiHHI20x", 40, width, height, 1, 24, 0)
    return file + information + pixels


def like_an_ssa(header: str, value: str) -> str:
    """A number answered without its unit, ON and OFF as 1 and 0, but a
    measurement's OFF as it is (guide, p. 69)."""
    if value in ("ON", "OFF") and header != ":INSTrument:MEASure":
        return str(int(value == "ON"))
    for unit in UNITS:
        if value.endswith(unit):
            return value.removesuffix(unit)
    return value


class FakeSSA(FakeResource):
    """An SSA3000X Plus: no error queue query; `*ESR?` answers the command
    error bit if a header in `refused` was sent since it was last read, and
    clears it.  `*OPC` sets its bit 0, after `polls_until_done` readings
    without it, and with the trigger not in free run never; `*OPC?`, which
    hangs the analyzer then, fails the test.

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
        # The *ESR? answered without bit 0 after each *OPC.
        self.polls_until_done = 0
        # Those still to come; None with no *OPC pending.
        self.polls_left: int | None = None
        # Bits set since *ESR? was last read.
        self.register = 0
        self.snaps = False
        # What the screen's query answers.
        self.screen = bitmap_file([[(1, 2, 3), (10, 10, 10)]]) + SCREEN_END
        # The noise marker's reading after each sweep with it on.
        self.noise_readings: deque[str] = deque()
        # Whether the trace held was taken with normalization on: it
        # changes only with a sweep.
        self.trace_normalized = False

    def _write(self, message: str) -> None:
        header, _, value = message.partition(" ")
        if message == SCREEN and message not in self.silent:
            self.written.append(message)
            self.raw.extend(self.screen)
            return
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
        if message in (LIMIT_TEST_START, LIMIT_TEST_STOP):
            self.answers[LIMIT_TEST_STATE] = str(int(message == LIMIT_TEST_START))
        if message == OPERATION_COMPLETE:
            self.polls_left = self.polls_until_done
        elif message == "*CLS":
            self.polls_left = None
            self.register = 0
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
        assert query != "*OPC?", "hangs the analyzer waiting for a trigger"
        if query == EVENT_STATUS:
            if self.polls_left == 0 and self.answers[TRIGGER_SOURCE] == "IMM":
                self.register |= 1 << OPERATION_COMPLETE_BIT
                self.polls_left = None
            elif self.polls_left:
                self.polls_left -= 1
            register = self.register | (COMMAND_ERROR if self.errors else 0)
            self.register = 0
            self.errors.clear()
            return str(register)
        return super()._answer(query)


# What a Gaussian filter's noise bandwidth is over its 3 dB bandwidth, dB,
# and how low noise reads on the log display.
GAUSSIAN_NOISE_BANDWIDTH_DB = 0.2718
LOG_LOW_DB = 2.5


class FakeNoiseSSA(FakeSSA):
    """An SSA3000X Plus with a carrier at its input, or none, and noise of
    `density_dBm_Hz` at a frequency: a sweep with the sample or the average
    detector leaves the noise as the display reads it in the resolution
    bandwidth set, one with another the carrier at its frequency; a peak
    search finds the carrier.  The marker's noise function reads, after a
    sweep, the trace point less 10 log of the resolution bandwidth, plus
    2.5 dB (user manual, 2.3.3.2, p. 45)."""

    def __init__(
        self,
        density_dBm_Hz: Callable[[float], float],
        *,
        carrier: tuple[float, float] | None = None,
        idn: str = IDN,
    ) -> None:
        super().__init__(idn)
        self.density_dBm_Hz = density_dBm_Hz
        # Its frequency, Hz, and level, dBm.
        self.carrier = carrier

    def _number(self, header: str) -> float:
        return float(self.answers[f"{header}?"])

    def _display_dBm(self, frequency_hz: float) -> float:
        over = 10 * math.log10(self._number(":BWIDth")) + GAUSSIAN_NOISE_BANDWIDTH_DB
        return self.density_dBm_Hz(frequency_hz) + over - LOG_LOW_DB

    def _swept(self) -> list[float]:
        start, stop = self._number(":FREQuency:STARt"), self._number(":FREQuency:STOP")
        step = (stop - start) / (TRACE_POINTS - 1)
        frequencies = [start + at * step for at in range(TRACE_POINTS)]
        if self.answers[f"{DETECTOR}?"].upper()[:4] in ("SAMP", "AVER"):
            return [self._display_dBm(max(f, 1.0)) for f in frequencies]
        levels = [-90.0] * TRACE_POINTS
        if self.carrier is not None and start <= self.carrier[0] <= stop:
            levels[round((self.carrier[0] - start) / step)] = self.carrier[1]
        return levels

    def _write(self, message: str) -> None:
        super()._write(message)
        header, _, _ = message.partition(" ")
        if header in (":FREQuency:CENTer", ":FREQuency:SPAN") and {
            ":FREQuency:CENTer?",
            ":FREQuency:SPAN?",
        } <= set(self.answers):
            center = self._number(":FREQuency:CENTer")
            half = self._number(":FREQuency:SPAN") / 2
            self.answers[":FREQuency:STARt?"] = repr(center - half)
            self.answers[":FREQuency:STOP?"] = repr(center + half)
        if message == ":CALCulate:MARKer1:MAXimum" and self.carrier is not None:
            self.answers[f"{MARKER_X}?"] = repr(self.carrier[0])
            self.answers[":CALCulate:MARKer1:Y?"] = repr(self.carrier[1])
        if message == ":INITiate:IMMediate":
            self.answers[TRACE_DATA] = ",".join(f"{p:.4f}" for p in self._swept())
            if self.answers.get(f"{MARKER_FUNCTION}?") == "NOISe":
                bandwidth_dB = 10 * math.log10(self._number(":BWIDth"))
                reading = self._display_dBm(self._number(MARKER_X))
                self.answers[":CALCulate:MARKer1:Y?"] = repr(
                    reading - bandwidth_dB + LOG_LOW_DB
                )


# A limit line's header in the EMI measurement mode, and the settings of it
# that take a bare number.
EMI_LIMIT_LINE = ":CALCulate:FSCan:LLINe"
EMI_BARE_NUMBERS = ("Y", "MARGin")
# What the EMI measurement mode's settings answer after a preset (user
# manual, table 8-7, p. 152; guide, chapter 9).
EMI_PRESET = {
    ":INSTrument?": "EMI",
    ":UNIT:POWer?": "DBUV",
    ":FREQuency:CENTer?": "165000000",
    ":FREQuency:STARt?": "30000000",
    ":FREQuency:STOP?": "300000000",
    ":DISPlay:FSCan:VIEW:WINDow:TRACe:Y:RLEVel?": "0.00",
    ":FSCan:SCAN:BWIDth?": "120000",
    ":FSCan:SCAN:BWIDth:AUTO?": "1",
    ":FSCan:SCAN:PRBW?": "1",
    ":FSCan:SCAN:PRBW:AUTO?": "1",
    # With its unit, as the SSA3021X Plus answered.
    ":FSCan:SCAN:TIME?": "1.000000000E-03s",
    ":FSCan:SEQuence?": "SCAN",
    ":INITiate2:CONTinuous?": "1",
    ":BWIDth?": "9000",
    ":BWIDth:AUTO?": "1",
    ":CALCulate:LLINe:TEST?": "0",
    # A level for each meter, on or off.
    ":CALCulate:METer:POWer?": "85.3,81.9,84.8",
    ":CALCulate:METer:PHOLd:POWer?": "85.5,82.0,85.0",
    **{
        query: answer
        for number, detector, shown in (
            (1, "POS", "WRIT"),
            (2, "QPE", "BLAN"),
            (3, "EAV", "BLAN"),
        )
        for query, answer in (
            (f":TRACe{number}:FSCan:TYPE?", shown),
            (f":DETector:TRACe{number}?", detector),
            (f":METer{number}:DETector?", detector),
            (f":METer{number}:DETector:DWELl?", "0.01"),
            (f":DISPlay:METer{number}?", "1"),
            # 60 dBuV, in dBm to 0.01.
            (f":CALCulate:METer{number}:LIMit?", "-4.699000000E+01"),
            (f":CALCulate:METer{number}:LIMit:STATe?", "0"),
            (f"{EMI_LIMIT_LINE}{number}:DISPlay?", "0"),
            (f"{EMI_LIMIT_LINE}{number}:DATA?", ""),
        )
    },
}
# Each CISPR band's ends, Hz (user manual, p. 119).
EMI_BANDS = {
    "CISA": (9e3, 150e3),
    "CISB": (150e3, 30e6),
    "CISC": (30e6, 300e6),
    "CISBC": (150e3, 300e6),
    "CISD": (300e6, 1e9),
}
# What a trace reads where there is no tone, dBuV.
EMI_FLOOR = 20.0
SCAN_DATA = ":TRACe{}:FSCan:DATA?"


def is_number(text: str) -> bool:
    try:
        float(text)
    except ValueError:
        return False
    return True


class FakeEmiSSA(FakeSSA):
    """An SSA3000X Plus in the EMI measurement mode, as the guide's chapter 9
    has it: a band sets the ends, the scan has the span over the bandwidth by
    the points in each, rounded up as an SSA3021X Plus did, and one, and a
    scan started leaves each trace shown
    with a tone of `tone`, its trace's number less 1 lower for each.  The
    limit lines as an SSA3021X Plus has them: refused with a unit, or under
    the spectrum analyzer's header; the points set and the command error bit
    with them; the test ignored with no line on, and off with the last."""

    def __init__(self, idn: str = IDN) -> None:
        super().__init__(idn)
        self.answers.update(EMI_PRESET)
        # Its frequency, Hz, and level, dBuV.
        self.tone = (100e6, 87.0)
        # Whether a limit line takes the points sent.
        self.takes_points = True

    def _number(self, header: str) -> float:
        return float(self.answers[f"{header}?"])

    def _points(self) -> int:
        span = self._number(":FREQuency:STOP") - self._number(":FREQuency:STARt")
        step = self._number(":FSCan:SCAN:BWIDth") / self._number(":FSCan:SCAN:PRBW")
        return math.ceil(span / step) + 1

    def _line_on(self) -> bool:
        return any(
            self.answers[f"{EMI_LIMIT_LINE}{line}:DISPlay?"] == "1"
            for line in (1, 2, 3)
        )

    def _refuses(self, header: str, value: str) -> int:
        """The error bit a limit line's command sets, or 0."""
        if header.startswith(":CALCulate:LLINe") and header[16:17].isdigit():
            return COMMAND_ERROR
        if not header.startswith(EMI_LIMIT_LINE):
            return 0
        name = header.partition(":LLINe")[2][2:]
        if name in EMI_BARE_NUMBERS and not is_number(value):
            return EXECUTION_ERROR
        if name == "DATA" and not all(map(is_number, value.split(","))):
            return COMMAND_ERROR
        return 0

    def _write(self, message: str) -> None:
        header, _, value = message.partition(" ")
        if value and (error := self._refuses(header, value)):
            self.written.append(message)
            self.register |= error
            return
        if header.startswith(EMI_LIMIT_LINE) and header.endswith(":DATA"):
            self.written.append(message)
            self.register |= COMMAND_ERROR
            if self.takes_points:
                self.answers[f"{header}?"] = ",".join(
                    f"{float(number):.9E}" for number in value.split(",")
                )
            return
        if message == ":CALCulate:LLINe:TEST ON" and not self._line_on():
            self.written.append(message)
            return
        super()._write(message)
        if header.startswith(EMI_LIMIT_LINE) and not self._line_on():
            self.answers[":CALCulate:LLINe:TEST?"] = "0"
        if header.startswith(":CALCulate:METer") and header.endswith(":LIMit"):
            level_dBm = float(value.removesuffix(" DBUV")) - 106.9897
            self.answers[f"{header}?"] = f"{round(level_dBm, 2):.9E}"
        if header == ":FSCan:SCAN:TIME":
            seconds = float(value.removesuffix(" s"))
            self.answers[f"{header}?"] = f"{seconds:.9E}s"
        elif header == ":FSCan:RANGe":
            start, stop = EMI_BANDS[value]
            self.answers[":FREQuency:STARt?"] = repr(start)
            self.answers[":FREQuency:STOP?"] = repr(stop)
        elif message == ":INITiate:IMMediate":
            self._scan()

    def _scan(self) -> None:
        start, stop = (self._number(f":FREQuency:{end}") for end in ("STARt", "STOP"))
        frequency, level = self.tone
        points = self._points()
        for trace in (1, 2, 3):
            if self.answers[f":TRACe{trace}:FSCan:TYPE?"].upper().startswith("BLAN"):
                continue
            amplitudes = [EMI_FLOOR] * points
            if start <= frequency <= stop:
                at = round((frequency - start) / (stop - start) * (points - 1))
                amplitudes[at] = level - (trace - 1)
            self.answers[SCAN_DATA.format(trace)] = ",".join(
                f"{amplitude:.2f}" for amplitude in amplitudes
            )

    def _answer(self, query: str) -> str:
        if query == ":FSCan:SCAN:POINts?":
            return str(self._points())
        return super()._answer(query)


# What the modulation analyzer's settings answer after a preset, AM selected
# (user manual, table 8-6, p. 150; guide, chapter 7).
MODULATION_PRESET = {
    ":INSTrument?": "MA",
    ":ADEMod:STYLe?": "AM",
    ":FREQuency:CENTer?": "100000000",
    ":FREQuency:SPAN?": "13080830",
    ":BWIDth?": "100000",
    # 1.2 MHz and that over 6, as the SSA3021X Plus answered.
    ":CALCulate:IFBW:INDEx?": "8",
    ":CALCulate:EQLPf:INDEx?": "6",
    # Carrier power, rate, depth, its "SINAD", carrier offset.
    ":READ:ADEMod:AVG?": "-10.01,1000.1,50.1,41.7,-38.5",
    ":AVERage?": "0",
    ":AVERage:COUNt?": "10",
    ":TRACe1:MARKer1:X?": "0",
    ":TRACe1:MARKer1:Y?": "49.5",
    ":TRACe2:MARKer1:X?": "0",
    ":TRACe2:MARKer1:Y?": "-10.5",
}


# The marker of the demodulated waveform.
WAVEFORM_X = ":TRACe1:MARKer1:X"
WAVEFORM_Y = ":TRACe1:MARKer1:Y?"


class FakeModulationSSA(FakeSSA):
    """An SSA3000X Plus in the modulation analyzer mode, as an SSA3021X Plus
    did: while it measures, each capture gives a new result, here a "SINAD"
    0.001 dB higher; the mode has a continuous setting of its own, and entered
    with that off, or stopped, it repeats the last until entered with it on.
    With its trigger not in free run there is no new result either.
    What stops it fails the test.

    With a `waveform`, marker 1 of trace 1 reads it, at its end if put past
    it; while captures go on the phase changes with each reading.  The place
    the marker has sets the execution error bit, as in the spectrum
    analyzer."""

    def __init__(self, idn: str = IDN) -> None:
        super().__init__(idn)
        self.answers.update(MODULATION_PRESET)
        self.measuring = True
        # Whether each mode is continuous, but for the present one's.
        self.continuous = {"SA": "1", "MA": "1", "EMI": "1"}
        # The readings of the result to a capture.
        self.reads_per_capture = 1
        # The amount each capture finds, in turn; the last one repeats.
        self.amounts = deque(["50.2"])
        self._reads = 0
        self._result = ""
        # The demodulated value against time, s, and the trace's length.
        self.waveform: Callable[[float], float] | None = None
        self.trace_s = 0.01958
        # The length at an index of the low-pass filter, where it is another.
        self.trace_s_by_low_pass: dict[str, float] = {}
        # How far the capture read is into the waveform.
        self._start_s = 0.0

    def _write(self, message: str) -> None:
        if self.answers[":INSTrument?"] == "MA":
            assert message not in (":INITiate:CONTinuous OFF", ":INITiate:IMMediate")
        left = self.answers[":INSTrument?"]
        header, _, value = message.partition(" ")
        if self.waveform is not None and header == WAVEFORM_X:
            if float(value) == float(self.answers[f"{WAVEFORM_X}?"]):
                self.register |= EXECUTION_ERROR
            length_s = self.trace_s_by_low_pass.get(
                self.answers[":CALCulate:EQLPf:INDEx?"], self.trace_s
            )
            message = f"{header} {min(float(value), length_s)!r}"
        super()._write(message)
        if message.startswith(":INSTrument "):
            entered = self.answers[":INSTrument?"]
            self.continuous[left] = self.answers[":INITiate:CONTinuous?"]
            self.answers[":INITiate:CONTinuous?"] = self.continuous[entered]
            self.measuring = entered == "MA" and self.continuous["MA"] == "1"

    def _answer(self, query: str) -> str:
        free_run = self.answers[":TRIGger:SOURce?"].startswith("IMM")
        if self.waveform is not None and query == WAVEFORM_Y:
            # An odd part of any period.
            self._start_s += 0.000317 if free_run else 0.0
            self.written.append(query)
            return repr(
                self.waveform(self._start_s + float(self.answers[f"{WAVEFORM_X}?"]))
            )
        if query != ":READ:ADEMod?" or query in self.answers | self.sequences:
            return super()._answer(query)
        if (self.measuring and free_run) or not self._result:
            if self._reads % self.reads_per_capture == 0:
                many = len(self.amounts) > 1
                amount = self.amounts.popleft() if many else self.amounts[0]
                sinad = 41.5 + self._reads / 1000
                self._result = f"-10.02,999.8,{amount},{sinad:.3f},-38.6"
            self._reads += 1
        return self._result


def analyzer(idn: str = IDN) -> tuple[SiglentSSA3000X, FakeSSA]:
    """An analyzer opened, and its resource, what opening wrote dropped."""
    resource = FakeSSA(idn)
    opened = SiglentSSA3000X(FakeManager(resource), RESOURCE).open()
    resource.written.clear()
    return opened, resource
