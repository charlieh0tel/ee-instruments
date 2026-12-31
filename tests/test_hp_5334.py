import logging
import re
from collections import deque

import pytest
import pyvisa
from fake_scpi import FakeManager, FakeResource

from ee_instruments import hp_5334
from ee_instruments.config import Config
from ee_instruments.hp_5334 import (
    DATA_READY,
    HP5334A,
    HP5334B,
    LOCAL,
    NO_OSCILLATOR,
    READ_TERMINATION,
    WRITE_TERMINATION,
    Arming,
    Channel,
    Function,
    Gate,
    Inputs,
    Kind,
    Levels,
    Peaks,
    Reading,
    Setup,
    Status,
    _parse_error,
    _parse_peaks,
    _parse_reading,
    commands,
    describe,
    input_commands,
    parse_levels,
)
from ee_instruments.scpi import InstrumentError
from ee_instruments.tic import Attenuation, Coupling, Slope
from ee_instruments.units import MS_PER_S

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

RESOURCE = "TCPIP::gateway::gpib0,3::INSTR"
# What a setter sends after its codes: nothing, the error being looked for
# by a serial poll.
CHECKED: list[str] = []
# The first of the failures (Table 3-3), which set the failure bit.
FIRST_FAILURE = 6.0
# The manual's example of a frequency A measurement of 458.341265 kHz (3-338).
FREQUENCY = "F   +4.58341265E+05"
# Its overflow (3-339).
OVERFLOW = "O+9.99999999999E+99"
ONE_SECOND = "S   +1.00000002E+00"
# What separates codes in a message (3-307).
SEPARATORS = re.compile("[ ,;]+")
# The errors of Table 3-3 the fake raises.
UNRECOGNIZED = "4.0"
DISALLOWED = "1.0"
# The 1 PPS setup: 50 ohm lines, levels of 1 V.
PPS = Inputs(
    a=Channel(level_v=1.0, impedance_ohm=50.0),
    b=Channel(level_v=1.0, impedance_ohm=50.0),
)
# What input_commands() sends for PPS, in order.
PPS_COMMANDS = [
    "CO0",
    "AA0",
    "AS0",
    "AZ1",
    "BA0",
    "BS0",
    "BZ1",
    "FI0",
    "AU0",
    "SE0",
    "AX0",
    "BX0",
    "AT+1.00",
    "BT+1.00",
    "TR1",
]
# What open() sends when the counter is in no error.
OPENED: list[str] = []
# What configure() sends after its codes.
RESTARTED = ["RE"]
# What every setup's gate and arming send when neither is given.
PRESETS = ["GS0", "GV0", "XA2", "XO2"]


class Fake5334(FakeResource):
    """A 5334: TE answers the error it is in, 0.0 for none; ID answers the
    model.  A code whose mnemonic is in `refused` is not recognized, and one
    in `disallowed` is disallowed.  In an error it takes only IN, TE and
    ID, until IN or a device clear, which do not clear `kept` errors.  A
    read with no answer waiting takes the next of `readings`."""

    def __init__(self) -> None:
        super().__init__(idn="HP5334A")
        self.error = "0.0"
        # Measurements, in the order read.
        self.readings: deque[str] = deque()
        # Every code taken, in order.
        self.taken: list[str] = []
        self.disallowed: set[str] = set()
        # The resource's timeout, ms, at each read.
        self.read_timeouts: list[float] = []

    def _clear_error(self) -> None:
        if float(self.error) < hp_5334.FIRST_KEPT_ERROR:
            self.error = "0.0"

    def _write(self, message: str) -> None:
        self.written.append(message)
        for code in SEPARATORS.split(message.strip()):
            if code in self.silent:
                continue
            if code == "IN":
                self._clear_error()
            elif code == "ID":
                self.output.append(self.idn)
            elif code == "TE":
                self.output.append(self.error)
            elif float(self.error):
                continue
            elif code[:2] in self.refused:
                self.error = UNRECOGNIZED
            elif code in self.disallowed:
                self.error = DISALLOWED
            else:
                self.taken.append(code)

    def read(self) -> str:
        self.read_timeouts.append(self.timeout)
        if not self.output and self.readings:
            self.output.append(self.readings.popleft())
        return super().read()

    def clear(self) -> None:
        super().clear()
        self._clear_error()

    def read_stb(self) -> int:
        """`status_byte`, and the error or the failure bit for the error."""
        try:
            error = float(self.error)
        except ValueError:
            return self.status_byte | hp_5334.ERROR_BIT
        if error >= FIRST_FAILURE:
            return self.status_byte | hp_5334.FAILURE
        return self.status_byte | (hp_5334.ERROR_BIT if error else 0)


def counter(
    cls: type[HP5334A] = HP5334A,
) -> tuple[HP5334A, Fake5334]:
    resource = Fake5334()
    return cls(FakeManager(resource), RESOURCE).open(), resource


def test_open_sends_a_device_clear_and_reads_the_error_but_no_output() -> None:
    _, resource = counter()
    assert resource.clears == 1
    assert resource.written == OPENED
    assert resource.write_termination == WRITE_TERMINATION
    assert resource.read_termination == READ_TERMINATION
    assert resource.timeout == HP5334A.TIMEOUT_S * MS_PER_S


def test_connect_sets_the_terminations_and_sends_nothing() -> None:
    resource = Fake5334()
    HP5334A(FakeManager(resource), RESOURCE).connect()
    assert resource.write_termination == WRITE_TERMINATION
    assert resource.read_termination == READ_TERMINATION
    assert (resource.clears, resource.written) == (0, [])


def test_open_leaves_measurements_unread() -> None:
    resource = Fake5334()
    resource.readings.extend([FREQUENCY, FREQUENCY])
    HP5334A(FakeManager(resource), RESOURCE).open()
    assert len(resource.readings) == 2


def test_open_logs_a_failure_left_from_before(
    caplog: pytest.LogCaptureFixture,
) -> None:
    resource = Fake5334()
    resource.error = "7.0"
    with caplog.at_level(logging.INFO):
        HP5334A(FakeManager(resource), RESOURCE).open()
    assert "7.0 internal ROM (U29) or RAM (U29) failure" in caplog.text


def test_initialize_and_restart_send_their_codes_and_check() -> None:
    universal, resource = counter()
    sent = len(resource.written)
    universal.initialize()
    universal.restart()
    assert resource.written[sent:] == ["IN", *CHECKED, "RE", *CHECKED]


def test_identity_is_what_id_answers() -> None:
    universal, resource = counter()
    assert universal.identity() == resource.idn
    assert resource.written[-1] == "ID"


def test_configure_sends_the_function_first_and_reads_nothing_back() -> None:
    universal, resource = counter()
    sent = len(resource.written)
    universal.configure(Setup(function=Function.TIME_INTERVAL, inputs=PPS))
    assert resource.written[sent:] == ["FN5", *PPS_COMMANDS, *PRESETS, *RESTARTED]


def test_each_function_has_its_number() -> None:
    assert [commands(Setup(function=function))[0] for function in Function] == [
        f"FN{n}" for n in range(1, 16)
    ]


def test_without_inputs_none_are_sent() -> None:
    assert commands(Setup(function=Function.FREQUENCY_C)) == ["FN3", *PRESETS]


def test_a_channel_goes_as_its_codes() -> None:
    inputs = Inputs(
        a=Channel(
            level_v=-2.34,
            slope=Slope.NEGATIVE,
            coupling=Coupling.AC,
            impedance_ohm=1e6,
            attenuation=Attenuation.X10,
        ),
        b=Channel(level_v=1.56, slope=Slope.NEGATIVE, coupling=Coupling.AC),
        low_pass_a=True,
    )
    assert input_commands(inputs) == [
        "CO0",
        "AA1",
        "AS1",
        "AZ0",
        "BA1",
        "BS1",
        "BZ0",
        "FI1",
        "AU0",
        "SE0",
        "AX1",
        "BX0",
        "AT-2.34",
        "BT+1.56",
        "TR1",
    ]


def test_auto_trigger_sends_no_attenuation_or_level() -> None:
    inputs = Inputs(auto_trigger=True)
    assert input_commands(inputs)[-2:] == ["FI0", "AU1"]
    assert not any(
        c[:2] in ("AX", "BX", "AT", "BT", "TR") for c in input_commands(inputs)
    )


def test_common_inputs_send_input_b_its_slope_alone() -> None:
    codes = input_commands(Inputs(common=True, b=Channel(slope=Slope.NEGATIVE)))
    assert codes[0] == "CO1"
    assert [c for c in codes if c[0] == "B" and c[1] in "ASZ"] == ["BS1"]


def test_rise_time_sends_input_b_nothing_of_its_own() -> None:
    setup = Setup(
        function=Function.RISE_FALL_TIME_A,
        inputs=Inputs(auto_trigger=True, common=True),
    )
    assert commands(setup) == [
        "FN11",
        "CO1",
        "AA0",
        "AS0",
        "AZ0",
        "FI0",
        "AU1",
        *PRESETS,
    ]


def test_gate_and_arming_go_after_the_inputs() -> None:
    setup = Setup(
        function=Function.TIME_INTERVAL_DELAY,
        gate=Gate(time_s=0.4, single_cycle=True, average_100=True),
        arming=Arming(start=Slope.POSITIVE, stop=Slope.NEGATIVE),
    )
    assert commands(setup) == ["FN6", "GA0.400", "GS1", "GV1", "XA1", "XO3"]


def test_a_totalize_is_armed_after_it_starts() -> None:
    setup = Setup(function=Function.TOTALIZE_START, arming=Arming(start=Slope.NEGATIVE))
    codes = commands(setup)
    assert codes.index("FN9") < codes.index("XA3")


@pytest.mark.parametrize(
    ("setup", "refused"),
    [
        (
            Setup(function=Function.PULSE_WIDTH_A, inputs=Inputs()),
            "auto trigger off",
        ),
        (
            Setup(function=Function.TOTALIZE_START, inputs=Inputs(auto_trigger=True)),
            "auto trigger",
        ),
        (
            Setup(function=Function.RISE_FALL_TIME_A, inputs=Inputs(auto_trigger=True)),
            "separate inputs",
        ),
        (
            Setup(
                function=Function.RISE_FALL_TIME_A,
                inputs=Inputs(auto_trigger=True, common=True, low_pass_a=True),
            ),
            "the filter",
        ),
        (Setup(function=Function.PEAKS_A, gate=Gate(time_s=1.0)), "a gate time"),
        (
            Setup(function=Function.TRIGGER_LEVELS, gate=Gate(average_100=True)),
            "a 100-gate average",
        ),
        (
            Setup(function=Function.TOTALIZE_STOP, gate=Gate(single_cycle=True)),
            "single cycle",
        ),
        (
            Setup(function=Function.VOLTAGE, arming=Arming(stop=Slope.POSITIVE)),
            "external arming",
        ),
    ],
)
def test_what_a_function_disallows_is_refused_before_sending(
    setup: Setup, refused: str
) -> None:
    universal, resource = counter()
    sent = len(resource.written)
    with pytest.raises(ValueError, match=f"does not take {refused}$"):
        universal.configure(setup)
    assert resource.written[sent:] == []


@pytest.mark.parametrize(
    ("inputs", "message"),
    [
        (Inputs(a=Channel(level_v=5.12)), "input A level"),
        (Inputs(b=Channel(level_v=-5.12)), "input B level"),
        (Inputs(a=Channel(impedance_ohm=75.0)), "input A impedance 75 ohm"),
    ],
)
def test_an_input_out_of_range_is_refused_before_sending(
    inputs: Inputs, message: str
) -> None:
    universal, resource = counter()
    sent = len(resource.written)
    with pytest.raises(ValueError, match=message):
        universal.set_inputs(inputs)
    with pytest.raises(ValueError, match=message):
        universal.configure(Setup(function=Function.FREQUENCY_A, inputs=inputs))
    assert resource.written[sent:] == []


def test_a_level_is_not_checked_under_auto_trigger() -> None:
    universal, _ = counter()
    universal.set_inputs(Inputs(a=Channel(level_v=40.0), auto_trigger=True))


@pytest.mark.parametrize("time_s", [0.0009, 100.0])
def test_a_gate_time_out_of_range_is_refused_before_sending(time_s: float) -> None:
    universal, resource = counter()
    sent = len(resource.written)
    with pytest.raises(ValueError, match="gate time"):
        universal.set_gate(Gate(time_s=time_s))
    assert resource.written[sent:] == []


def test_the_groups_go_alone() -> None:
    universal, resource = counter()
    sent = len(resource.written)
    universal.set_inputs(PPS)
    universal.set_gate(Gate(time_s=99.999))
    universal.set_arming(Arming(start=Slope.POSITIVE))
    assert resource.written[sent:] == [
        *PPS_COMMANDS,
        *CHECKED,
        "GA99.999",
        "GS0",
        "GV0",
        *CHECKED,
        "XA1",
        "XO2",
        *CHECKED,
    ]


def test_a_refused_code_raises_and_a_device_clear_ends_the_error() -> None:
    universal, resource = counter()
    resource.refused.add("TR")
    clears = resource.clears
    with pytest.raises(InstrumentError, match="4.0 mnemonic not recognizable$"):
        universal.set_inputs(PPS)
    assert resource.clears == clears + 1
    assert universal.errors() == []


def test_a_disallowed_code_raises() -> None:
    universal, resource = counter()
    resource.disallowed.add("AU1")
    with pytest.raises(InstrumentError, match="1.0 parameter disallowed"):
        universal.set_inputs(Inputs(auto_trigger=True))


def test_a_failure_is_listed_until_the_key_is_pressed() -> None:
    universal, resource = counter()
    resource.error = "9.4"
    expected = [
        "9.4 inter-processor handshake failure; cleared only by the RESET/LOCAL key"
    ]
    assert universal.errors() == expected
    assert universal.errors() == expected
    with pytest.raises(InstrumentError):
        universal.restart()


@pytest.mark.parametrize(
    ("answer", "error"),
    [("0.0", "0.0"), ("4", "4.0"), ("Error 4.3", "4.3"), (" 5.07\r", "5.07")],
)
def test_the_error_is_the_first_number_te_answers(answer: str, error: str) -> None:
    assert _parse_error(answer) == error


@pytest.mark.parametrize(
    "answer",
    [
        FREQUENCY,
        ONE_SECOND,
        OVERFLOW,
        "F             0E+00",
        "A +2.30,B -2.00",
        "H +40.4,L +2.1",
    ],
)
def test_a_measurement_is_no_error_number(answer: str) -> None:
    """Its first number would be error 4.58, 1.0, 9.9 or none."""
    with pytest.raises(ValueError, match="a measurement, not an error number"):
        _parse_error(answer)


def test_a_measurement_read_in_the_error_s_place_is_dropped() -> None:
    universal, resource = counter()
    clears = resource.clears
    resource.output.append(ONE_SECOND)
    # No error, so TE is not sent and nothing is read.
    universal.set_hold(True)
    assert resource.output
    assert resource.clears == clears
    # One that waited to be read when TE was sent.
    resource.refused.add("WA")
    with pytest.raises(InstrumentError, match="4.0 mnemonic not recognizable"):
        universal.set_hold(False)


def test_two_measurements_in_the_error_s_place_raise() -> None:
    universal, resource = counter()
    resource.output.extend([ONE_SECOND, ONE_SECOND])
    resource.refused.add("WA")
    with pytest.raises(ValueError, match="a measurement, not an error number"):
        universal.set_hold(True)


@pytest.mark.parametrize("function", [Function.TOTALIZE_START, Function.TOTALIZE_STOP])
def test_configure_does_not_restart_a_totalize(function: Function) -> None:
    """A restart would zero the count TOTALIZE_STOP holds."""
    universal, resource = counter()
    sent = len(resource.written)
    universal.configure(Setup(function=function))
    # Any code after the function zeroes the count, TE among them.
    assert resource.written[sent:] == [f"FN{hp_5334.FUNCTION_NUMBERS[function]}"]


def test_te_answering_no_number_raises() -> None:
    universal, resource = counter()
    resource.error = "?"
    with pytest.raises(ValueError, match="not an error number"):
        universal.errors()


def test_a_memory_error_is_described_by_its_kind() -> None:
    assert describe("5.07") == (
        "5.07 store instrument setup operation failed;"
        " cleared only by the RESET/LOCAL key"
    )
    assert describe("3.9") == "3.9 unknown error"


@pytest.mark.parametrize(
    ("answer", "reading"),
    [
        (FREQUENCY, Reading(kind=Kind.FREQUENCY, value=458341.265)),
        (OVERFLOW, Reading(kind=Kind.OVERFLOW, value=9.99999999999e99)),
        ("S 0E+00", Reading(kind=Kind.TIME, value=0.0)),
        ("S      -1.0E-09", Reading(kind=Kind.TIME, value=-1e-9)),
        ("R   +1.00000000E+00", Reading(kind=Kind.RATIO, value=1.0)),
        ("V        +1.234E+00", Reading(kind=Kind.VOLTAGE, value=1.234)),
        ("t            +12E+00", Reading(kind=Kind.TOTALIZE_INTERIM, value=12.0)),
        ("T            +15E+00", Reading(kind=Kind.TOTALIZE_FINAL, value=15.0)),
    ],
)
def test_a_reading_is_a_letter_and_a_number(answer: str, reading: Reading) -> None:
    assert _parse_reading(answer) == reading


@pytest.mark.parametrize("answer", ["", "X +1E+00", "F", "F one", "HP5334A"])
def test_what_is_no_measurement_raises(answer: str) -> None:
    with pytest.raises(ValueError, match="not a measurement"):
        _parse_reading(answer)


def test_reading_reads_the_next_measurement_within_its_bound() -> None:
    universal, resource = counter()
    resource.readings.append(FREQUENCY)
    sent = len(resource.written)
    assert universal.reading(timeout_s=2.5).kind is Kind.FREQUENCY
    assert resource.written[sent:] == []
    assert resource.read_timeouts[-1] == 2.5 * MS_PER_S
    assert resource.timeout == HP5334A.TIMEOUT_S * MS_PER_S


def test_no_measurement_in_time_raises_after_a_device_clear() -> None:
    universal, resource = counter()
    clears = resource.clears
    with pytest.raises(TimeoutError):
        universal.reading(timeout_s=0.1)
    assert resource.clears == clears + 1
    assert resource.timeout == HP5334A.TIMEOUT_S * MS_PER_S


def test_reading_through_a_gateway_that_stalls_after_a_timeout() -> None:
    universal, resource = counter()
    resource.stalls = True
    with pytest.raises(TimeoutError):
        universal.reading()
    resource.readings.append(ONE_SECOND)
    assert universal.read_ti() == pytest.approx(1.00000002)


def test_read_ti_is_seconds() -> None:
    universal, resource = counter()
    resource.readings.append(ONE_SECOND)
    assert universal.read_ti() == pytest.approx(1.00000002)


@pytest.mark.parametrize("readings", [[], [OVERFLOW]])
def test_read_ti_is_none_for_no_measurement_or_an_overflow(
    readings: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    universal, resource = counter()
    resource.readings.extend(readings)
    assert universal.read_ti(timeout_s=0.1) is None
    assert caplog.records


def test_read_ti_refuses_a_reading_that_is_no_time() -> None:
    universal, resource = counter()
    resource.readings.append(FREQUENCY)
    with pytest.raises(ValueError, match="not a time"):
        universal.read_ti()


def test_levels_selects_the_function_and_reads_both() -> None:
    universal, resource = counter()
    resource.readings.append("A +2.30,B -2.00")
    sent = len(resource.written)
    assert universal.levels() == Levels(a_v=2.3, b_v=-2.0)
    assert resource.written[sent:] == ["FN13", *CHECKED]


@pytest.mark.parametrize(
    "answer", ["H +40.4,L +2.1", "A +2.30", "A +2.30,B", FREQUENCY]
)
def test_what_is_no_trigger_levels_raises(answer: str) -> None:
    with pytest.raises(ValueError, match="not"):
        parse_levels(answer)


@pytest.mark.parametrize(
    ("function", "code"), [("PEAKS_A", "FN14"), ("PEAKS_B", "FN15")]
)
def test_peaks_selects_the_function_and_reads_both(function: str, code: str) -> None:
    universal, resource = counter()
    resource.readings.append("H +40.4,L +2.1")
    sent = len(resource.written)
    peaks = universal.peaks(Function[function])
    assert peaks == Peaks(upper_v=40.4, lower_v=2.1, overflow=False)
    assert resource.written[sent:] == [code, *CHECKED]


def test_peaks_that_overflow_say_so() -> None:
    assert _parse_peaks("O+9999999,O+9999999") == Peaks(
        upper_v=9999999.0, lower_v=9999999.0, overflow=True
    )
    with pytest.raises(ValueError, match="not peaks"):
        _parse_peaks("A +2.30,B -2.00")


def test_peaks_takes_a_peaks_function_only() -> None:
    universal, resource = counter()
    sent = len(resource.written)
    with pytest.raises(ValueError, match="not a peaks function"):
        universal.peaks(Function.FREQUENCY_A)
    assert resource.written[sent:] == []


def test_status_is_the_status_byte_by_a_serial_poll() -> None:
    universal, resource = counter()
    resource.status_byte = DATA_READY | LOCAL | NO_OSCILLATOR
    sent = len(resource.written)
    assert universal.status() == Status(
        data_ready=True,
        error=False,
        failure=False,
        local=True,
        no_oscillator=True,
        service_request=False,
    )
    assert resource.written[sent:] == []


def test_math_sets_its_constants_then_enables() -> None:
    universal, resource = counter()
    sent = len(resource.written)
    universal.set_math(normalize=5.55, offset=-2.0)
    universal.disable_math()
    assert resource.written[sent:] == [
        "MN+5.550000000E+00",
        "MO-2.000000000E+00",
        "MD0",
        *CHECKED,
        "MD1",
        *CHECKED,
    ]


@pytest.mark.parametrize(
    "constants",
    [{"normalize": 0.0}, {"normalize": 1e10}, {"offset": 1e-11}, {"offset": -1e10}],
)
def test_a_math_constant_out_of_range_is_refused_before_sending(
    constants: dict[str, float],
) -> None:
    universal, resource = counter()
    sent = len(resource.written)
    with pytest.raises(ValueError, match="magnitude"):
        universal.set_math(**constants)
    assert resource.written[sent:] == []


def test_hold_is_the_wait_to_be_addressed_mode() -> None:
    universal, resource = counter()
    sent = len(resource.written)
    universal.set_hold(True)
    universal.set_hold(False)
    assert resource.written[sent:] == ["WA1", *CHECKED, "WA0", *CHECKED]


def test_the_5334a_stores_and_recalls_a_register() -> None:
    universal, resource = counter()
    sent = len(resource.written)
    universal.store(9)
    universal.recall(0)
    assert resource.written[sent:] == ["MS9", *CHECKED, "MR0", *CHECKED]
    with pytest.raises(ValueError, match="register 10"):
        universal.store(10)


def test_the_5334b_has_no_memory_and_no_voltmeter() -> None:
    universal, resource = counter(HP5334B)
    sent = len(resource.written)
    with pytest.raises(ValueError, match="the 5334B has 0 registers"):
        universal.store(0)
    with pytest.raises(ValueError, match="the 5334B has 0 registers"):
        universal.recall(0)
    with pytest.raises(ValueError, match="the 5334B has no such function"):
        universal.configure(Setup(function=Function.VOLTAGE))
    assert resource.written[sent:] == []


def test_the_5334b_sets_trigger_levels_as_the_5334a_does() -> None:
    universal, resource = counter(HP5334B)
    sent = len(resource.written)
    universal.configure(Setup(function=Function.TIME_INTERVAL, inputs=PPS))
    assert resource.written[sent:] == ["FN5", *PPS_COMMANDS, *PRESETS, *RESTARTED]


@pytest.mark.parametrize(
    "function",
    [
        Function.VOLTAGE,
        Function.TRIGGER_LEVELS,
        Function.PEAKS_A,
        Function.PEAKS_B,
    ],
)
def test_no_arming_code_goes_to_a_function_that_disallows_them_all(
    function: Function,
) -> None:
    """Table 3-13 disallows XA2 and XO2 too in these (page 3-90)."""
    universal, resource = counter()
    resource.disallowed |= {"XA1", "XA2", "XA3", "XO1", "XO2", "XO3"}
    universal.configure(Setup(function=function))
    assert not any(code.startswith(("XA", "XO")) for code in resource.written)
    assert commands(Setup(function=function))[1:] == ["GS0", "GV0"]


def test_the_5334a_takes_the_voltmeter_function() -> None:
    universal, resource = counter()
    universal.configure(Setup(function=Function.VOLTAGE))
    assert "FN12" in resource.taken


def cli(
    monkeypatch: pytest.MonkeyPatch, *argv: str, readings: tuple[str, ...] = ()
) -> Fake5334:
    """Run the command against a fake; returns the fake, its codes sent
    after open in `written`."""
    resource = Fake5334()
    resource.readings.extend(readings)
    manager = FakeManager(resource)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    assert hp_5334.main(list(argv)) == 0
    assert resource.closed
    assert resource.written[: len(OPENED)] == OPENED
    del resource.written[: len(OPENED)]
    return resource


def test_cli_opens_the_settings_counter_unless_given_one(
    monkeypatch: pytest.MonkeyPatch, site_settings: Config
) -> None:
    manager = FakeManager(Fake5334())
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    assert hp_5334.main(["restart"]) == 0
    assert hp_5334.main(["--resource", RESOURCE, "restart"]) == 0
    assert [name for name, _ in manager.opened] == [
        site_settings.resource(hp_5334.CONFIG_SECTION),
        RESOURCE,
    ]


def test_cli_identify_and_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = cli(monkeypatch, "identify")
    assert capsys.readouterr().out == f"{resource.idn}\n"
    cli(monkeypatch, "status")
    assert capsys.readouterr().out.splitlines() == [
        "data_ready: False",
        "error: False",
        "failure: False",
        "local: False",
        "no_oscillator: False",
        "service_request: False",
    ]


def test_cli_initialize_restart_and_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli(monkeypatch, "initialize").written == ["IN", *CHECKED]
    assert cli(monkeypatch, "restart").written == ["RE", *CHECKED]
    assert cli(monkeypatch, "hold", "on").written == ["WA1", *CHECKED]
    assert cli(monkeypatch, "hold", "off").written == ["WA0", *CHECKED]


def test_cli_configure_a_time_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = cli(
        monkeypatch,
        "configure",
        "time-interval",
        "--level-a",
        "1",
        "--level-b",
        "1",
        "--impedance-a",
        "50",
        "--impedance-b",
        "50",
    )
    assert resource.written == ["FN5", *PPS_COMMANDS, *PRESETS, *RESTARTED]


def test_cli_configure_takes_si_prefixes(monkeypatch: pytest.MonkeyPatch) -> None:
    prefixed, plain = (
        cli(
            monkeypatch,
            *("configure", "time-interval", "--level-a", level),
            *("--impedance-b", impedance, "--gate-time", gate_time),
        ).written
        for level, impedance, gate_time in (
            ("500m", "1M", "100m"),
            ("0.5", "1e6", "0.1"),
        )
    )
    assert prefixed == plain


def test_cli_configure_every_option(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = cli(
        monkeypatch,
        "--model",
        "5334B",
        "configure",
        "frequency-a",
        "--auto-trigger",
        "--common",
        "--filter",
        "--slope-a",
        "negative",
        "--coupling-a",
        "ac",
        "--slope-b",
        "negative",
        "--gate-time",
        "1.5",
        "--single-cycle",
        "--average",
        "--start-arm",
        "positive",
        "--stop-arm",
        "negative",
    )
    assert resource.written == [
        "FN1",
        "CO1",
        "AA1",
        "AS1",
        "AZ0",
        "BS1",
        "FI1",
        "AU1",
        "GA1.500",
        "GS1",
        "GV1",
        "XA1",
        "XO3",
        *RESTARTED,
    ]


def test_cli_configure_attenuation(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = cli(monkeypatch, "configure", "period-a", "--attenuation-a", "10")
    assert "AX1" in resource.written
    assert "BX0" in resource.written


def test_cli_configure_channel_c_sends_no_inputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resource = cli(monkeypatch, "configure", "frequency-c")
    assert resource.written == ["FN3", *PRESETS, *RESTARTED]


def test_cli_configure_refuses_what_the_model_has_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError, match="the 5334B has no such function"):
        cli(monkeypatch, "--model", "5334B", "configure", "voltage")


def test_cli_read_prints_a_reading_a_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = cli(
        monkeypatch,
        "read",
        "--count",
        "3",
        "--timeout",
        "2",
        readings=(ONE_SECOND, OVERFLOW, FREQUENCY),
    )
    assert capsys.readouterr().out == "1.00000002\noverflow\n458341.265\n"
    assert resource.written == []
    assert resource.read_timeouts[-1] == 2 * MS_PER_S


def test_cli_read_with_no_measurement_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(TimeoutError):
        cli(monkeypatch, "read", "--timeout", "0.1")


def test_cli_levels_and_peaks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = cli(monkeypatch, "levels", readings=("A +2.30,B -2.00",))
    assert capsys.readouterr().out == "2.3 -2.0\n"
    assert resource.written == ["FN13", *CHECKED]
    resource = cli(monkeypatch, "peaks", "peaks-b", readings=("H +40.4,L +2.1",))
    assert capsys.readouterr().out == "40.4 2.1\n"
    assert resource.written == ["FN15", *CHECKED]
    cli(monkeypatch, "peaks", "peaks-a", readings=("O+9999999,O+9999999",))
    assert capsys.readouterr().out == "overflow\n"


def test_cli_errors_prints_the_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = Fake5334()
    resource.error = "9.0"
    manager = FakeManager(resource)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    assert hp_5334.main(["errors"]) == 0
    assert capsys.readouterr().out.startswith("9.0 executive processor")


def test_cli_errors_prints_an_error_that_opening_cleared(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Opening's device clear clears errors 1.0 to 4.4."""
    resource = Fake5334()
    resource.error = "4.0"
    manager = FakeManager(resource)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    assert hp_5334.main(["errors"]) == 0
    assert capsys.readouterr().out == "4.0 mnemonic not recognizable\n"
    assert resource.error == "0.0"


def test_cli_errors_prints_a_kept_error_once(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = Fake5334()
    resource.error = "9.0"
    manager = FakeManager(resource)
    monkeypatch.setattr(pyvisa, "ResourceManager", lambda backend: manager)
    assert hp_5334.main(["errors"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 1


def test_open_keeps_the_error_the_counter_was_in() -> None:
    resource = Fake5334()
    resource.error = "1.0"
    universal = HP5334A(FakeManager(resource), RESOURCE).open()
    assert universal.errors_at_open == ["1.0 parameter disallowed in present mode"]
    assert counter()[0].errors_at_open == []


def test_open_takes_an_answer_left_unread_for_no_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """ID's answer, which the counter waits to have read (3-323)."""
    resource = Fake5334()
    resource.output.append("HP 5334A")
    resource.error = "4.0"
    with caplog.at_level(logging.WARNING):
        universal = HP5334A(FakeManager(resource), RESOURCE).open()
    assert universal.errors_at_open == []
    assert "not an error number: 'HP 5334A'" in caplog.text
    assert resource.clears == 1
    assert not resource.output


@pytest.mark.parametrize("answer", ["HP 5334A", "HP5334B", "C 123,045,067,089", "12.0"])
def test_a_number_of_more_than_one_digit_is_no_error_number(answer: str) -> None:
    with pytest.raises(ValueError, match="not an error number"):
        _parse_error(answer)


@pytest.mark.parametrize("level_v", [0.005, 0.01, 1.501, -0.03])
def test_a_level_off_the_20_mv_step_raises_before_sending(level_v: float) -> None:
    universal, resource = counter()
    sent = len(resource.written)
    with pytest.raises(ValueError, match="level .* not a multiple of 0.02 V"):
        universal.set_inputs(Inputs(a=Channel(level_v=level_v)))
    with pytest.raises(ValueError, match="input B level"):
        universal.configure(
            Setup(
                function=Function.TIME_INTERVAL,
                inputs=Inputs(b=Channel(level_v=level_v)),
            )
        )
    assert len(resource.written) == sent


@pytest.mark.parametrize("level_v", [0.0, 0.02, 0.3, 1.5, -2.34, 5.1, -5.1])
def test_a_level_on_the_20_mv_step_is_taken(level_v: float) -> None:
    universal, resource = counter()
    universal.set_inputs(Inputs(a=Channel(level_v=level_v)))
    assert f"AT{level_v:+.2f}" in resource.written


def test_a_level_off_the_step_is_taken_with_auto_trigger() -> None:
    universal, _ = counter()
    universal.set_inputs(Inputs(a=Channel(level_v=0.005), auto_trigger=True))


@pytest.mark.parametrize("time_s", [0.0014, 1.0005, 99.9985])
def test_a_gate_time_off_the_millisecond_raises_before_sending(time_s: float) -> None:
    universal, resource = counter()
    sent = len(resource.written)
    with pytest.raises(ValueError, match="gate time .* not a multiple of 0.001 s"):
        universal.set_gate(Gate(time_s=time_s))
    assert len(resource.written) == sent


@pytest.mark.parametrize("time_s", [0.001, 0.3, 1.1, 99.999])
def test_a_gate_time_on_the_millisecond_is_taken(time_s: float) -> None:
    universal, resource = counter()
    universal.set_gate(Gate(time_s=time_s))
    assert f"GA{time_s:.3f}" in resource.written


def test_cli_help_says_what_opening_does(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        hp_5334.main(["--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "aborts the measurement in progress and zeroes a totalize count" in text


def test_cli_store_and_recall(monkeypatch: pytest.MonkeyPatch) -> None:
    assert cli(monkeypatch, "store", "3").written == ["MS3", *CHECKED]
    assert cli(monkeypatch, "recall", "3").written == ["MR3", *CHECKED]
    with pytest.raises(ValueError, match="0 registers"):
        cli(monkeypatch, "--model", "5334B", "store", "3")


def test_cli_has_no_confirm_or_dry_run_switch() -> None:
    for switch in ("--confirm", "--dry-run"):
        with pytest.raises(SystemExit):
            hp_5334.main(["initialize", switch])


def test_a_setter_asks_for_the_error_only_when_the_status_byte_has_one() -> None:
    """TE restarts the measurement, which zeroes a totalize count."""
    universal, resource = counter()
    sent = len(resource.written)
    universal.set_hold(True)
    assert resource.written[sent:] == ["WA1"]
    resource.refused.add("WA")
    with pytest.raises(InstrumentError, match="4.0"):
        universal.set_hold(False)
    assert resource.written[sent:] == ["WA1", "WA0", "TE"]
