"""The built-in measurements of an SSA3000X Plus."""

import pytest
import pyvisa
from fake_scpi import FakeManager
from fake_siglent_ssa3000x import RESOURCE, FakeSSA

from ee_instruments import siglent_ssa3000x
from ee_instruments.siglent_ssa3000x import (
    AdjacentChannelPower,
    AverageType,
    CarrierToNoise,
    ChannelPower,
    Measurement,
    OccupiedBandwidth,
    Reflection,
    SiglentSSA3000X,
    check_channel,
)

# The commands' instruments are at the example settings' resources.
pytestmark = pytest.mark.usefixtures("site_settings")

RESULTS = {
    ":MEASure:CHPower:CHPower?": "-10.5",
    ":MEASure:CHPower:DENSity?": "-70.5",
    ":MEASure:ACPRatio:MAIN?": "-10",
    ":MEASure:ACPRatio:LOWer:POWer?": "-60",
    ":MEASure:ACPRatio:LOWer?": "-50",
    ":MEASure:ACPRatio:UPPer:POWer?": "-61",
    ":MEASure:ACPRatio:UPPer?": "-51",
    ":MEASure:OBWidth:OBWidth?": "980000",
    ":MEASure:OBWidth:CENTroid?": "100001000",
    ":MEASure:OBWidth:OBWidth:FERRor?": "1000",
    ":MEASure:TPOWer?": "-12.5",
    ":MEASure:TOI:IP3?": "21.5",
    ":MEASure:CNRatio?": "60",
    ":MEASure:CNRatio:CARRier?": "-10",
    ":MEASure:CNRatio:NOISe?": "-70",
    ":MEASure:REFLction1:RETUrnloss?": "20",
    ":MEASure:REFLction1:COEFficient?": "0.1",
    ":MEASure:REFLction1:VSWR?": "1.22",
}
# What occupied-bandwidth prints of RESULTS.
OCCUPIED = (
    "occupied bandwidth 980000.0 Hz\n"
    "centroid 100001000.0 Hz\n"
    "frequency error 1000.0 Hz\n"
)
SWEEP = ["--center", "100M", "--span", "10M"]


def measuring() -> FakeSSA:
    """An analyzer with a result of each measurement."""
    resource = FakeSSA()
    resource.answers.update(RESULTS)
    return resource


def analyzer(resource: FakeSSA) -> SiglentSSA3000X:
    return SiglentSSA3000X(FakeManager(resource), RESOURCE).open()


def cli(
    monkeypatch: pytest.MonkeyPatch, resource: FakeSSA, *argv: str
) -> SiglentSSA3000X:
    monkeypatch.setattr(
        pyvisa, "ResourceManager", lambda backend: FakeManager(resource)
    )
    assert siglent_ssa3000x.main(list(argv)) == 0
    return analyzer(resource)


def test_each_result_is_its_own_query() -> None:
    driver = analyzer(measuring())
    assert driver.channel_power() == ChannelPower(power_dBm=-10.5, density_dBm_Hz=-70.5)
    assert driver.adjacent_channel_power() == AdjacentChannelPower(
        main_dBm=-10.0,
        lower_dBm=-60.0,
        upper_dBm=-61.0,
        lower_ratio_dB=-50.0,
        upper_ratio_dB=-51.0,
    )
    assert driver.occupied_bandwidth() == OccupiedBandwidth(
        bandwidth_hz=980e3, centroid_hz=100.001e6, frequency_error_hz=1e3
    )
    assert driver.time_power_dBm() == -12.5
    assert driver.intercept_dBm() == 21.5
    assert driver.carrier_to_noise() == CarrierToNoise(
        ratio_dB=60.0, carrier_dBm=-10.0, noise_dBm=-70.0
    )
    assert driver.reflection() == Reflection(
        return_loss_dB=20.0, coefficient=0.1, vswr=1.22
    )


@pytest.mark.parametrize("answer", ["--", "", "nan", "-inf", "1,2"])
def test_an_answer_that_is_no_number_is_refused(answer: str) -> None:
    resource = measuring()
    resource.answers[":MEASure:TPOWer?"] = answer
    with pytest.raises(ValueError, match="TPOWer"):
        analyzer(resource).time_power_dBm()


@pytest.mark.parametrize("measurement", list(Measurement))
def test_a_measurement_is_selected_and_read_back(measurement: Measurement) -> None:
    resource = measuring()
    driver = analyzer(resource)
    driver.select_measurement(measurement=measurement)
    assert f":INSTrument:MEASure {measurement.value}" in resource.written
    assert driver.measurement() is measurement


def test_the_parameters_are_refused_before_any_is_sent() -> None:
    resource = measuring()
    driver = analyzer(resource)
    with pytest.raises(ValueError, match="channel 99"):
        driver.set_channel_power(bandwidth_hz=99)
    with pytest.raises(ValueError, match="channel spacing"):
        driver.set_adjacent_channel_power(main_hz=1e6, adjacent_hz=1e6, spacing_hz=9e9)
    with pytest.raises(ValueError, match="share"):
        driver.set_occupied_bandwidth_percent(percent=100)
    with pytest.raises(ValueError, match="level down"):
        driver.set_occupied_bandwidth_level(down_dB=0)
    with pytest.raises(ValueError, match="center"):
        driver.set_time_power(center_hz=9e9, start_s=0, stop_s=1)
    with pytest.raises(ValueError, match="not above start"):
        driver.set_time_power(center_hz=1e9, start_s=1, stop_s=1)
    with pytest.raises(ValueError, match="noise offset"):
        driver.set_carrier_to_noise(carrier_hz=1e6, noise_hz=1e6, offset_hz=-9e9)
    assert not [
        sent for sent in resource.written if " " in sent and not sent.startswith("*")
    ]


def test_a_channel_reaches_the_edge_of_the_span_and_no_farther() -> None:
    check_channel("channel", width_hz=10e6, span_hz=10e6)
    check_channel("channel", width_hz=2e6, span_hz=10e6, offset_hz=-4e6)
    with pytest.raises(ValueError, match="not within the span"):
        check_channel("channel", width_hz=2.1e6, span_hz=10e6, offset_hz=-4e6)
    with pytest.raises(ValueError, match="below 100"):
        check_channel("channel", width_hz=99, span_hz=10e6)


@pytest.mark.parametrize(
    ("argv", "commands", "printed"),
    [
        (
            ["channel-power", *SWEEP, "--bandwidth", "1M"],
            [":INSTrument:MEASure CHPower", ":CHPower:BWIDth:INTegration 1000000.0 Hz"],
            "channel power -10.5 dBm\ndensity -70.5 dBm/Hz\n",
        ),
        (
            [
                *["adjacent-channel-power", *SWEEP],
                *["--main", "1M", "--adjacent", "1M", "--spacing", "2M"],
            ],
            [":INSTrument:MEASure ACPR", ":ACPRatio:OFFSet 2000000.0 Hz"],
            "main -10.0 dBm\nlower -60.0 dBm, -50.0 dB\nupper -61.0 dBm, -51.0 dB\n",
        ),
        (
            ["occupied-bandwidth", *SWEEP],
            [
                ":INSTrument:MEASure OBW",
                ":OBWidth:METHod PERCent",
                ":OBWidth:PERCent 99.0",
            ],
            OCCUPIED,
        ),
        (
            ["occupied-bandwidth", *SWEEP, "--down", "26"],
            [":OBWidth:METHod DBC", ":OBWidth:XDB 26.0"],
            OCCUPIED,
        ),
        (
            [
                *["time-power", "--center", "100M", "--span", "0"],
                *["--sweep-time", "20m", "--from", "5m", "--to", "20m"],
            ],
            [
                ":INSTrument:MEASure TPOWer",
                ":TPOWer:FREQuency:CENTer 100000000.0 Hz",
                ":TPOWer:LLIMit 0.005",
                ":TPOWer:RLIMit 0.02",
            ],
            "power -12.5 dBm\n",
        ),
        (
            ["intercept", *SWEEP],
            [":INSTrument:MEASure TOI"],
            "third-order intercept 21.5 dBm\n",
        ),
        (
            [
                *["carrier-to-noise", *SWEEP, "--carrier", "1M"],
                *["--noise", "1M", "--offset", "-2M", "--average-type", "power"],
            ],
            [
                ":INSTrument:MEASure CNR",
                ":AVERage:TYPE POWer",
                ":CNRatio:OFFSet -2000000.0 Hz",
            ],
            "carrier to noise 60.0 dB\ncarrier -10.0 dBm\nnoise -70.0 dBm\n",
        ),
    ],
)
def test_a_verb_selects_sets_sweeps_and_prints(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    commands: list[str],
    printed: str,
) -> None:
    resource = measuring()
    cli(monkeypatch, resource, *argv)
    assert capsys.readouterr().out == printed
    written = resource.written
    at = [written.index(command) for command in commands]
    assert at == sorted(at)
    selected = next(
        i for i, sent in enumerate(written) if sent.startswith(":INSTrument:MEASure ")
    )
    # Selecting changes the span, so it is set after; then the sweep is
    # taken, and only then is a result read.
    span = next(
        i for i, sent in enumerate(written) if sent.startswith(":FREQuency:SPAN ")
    )
    swept = written.index(":INITiate:IMMediate")
    read = next(i for i, sent in enumerate(written) if sent in RESULTS)
    assert selected < span < swept < read
    assert at[-1] < swept


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["channel-power", *SWEEP, "--bandwidth", "11M"], "not within the span"),
        (
            [
                *["adjacent-channel-power", *SWEEP],
                *["--main", "1M", "--adjacent", "3M", "--spacing", "4M"],
            ],
            "adjacent channel",
        ),
        (["occupied-bandwidth", *SWEEP, "--percent", "5"], "--percent"),
        (["occupied-bandwidth", *SWEEP, "--down", "101"], "--down"),
        (["time-power", *SWEEP, "--to", "1m"], "give --span 0"),
        (
            ["time-power", "--center", "1M", "--span", "0", "--to", "1m"],
            "give --sweep-time",
        ),
        (
            [
                *["time-power", "--center", "1M", "--span", "0"],
                *["--sweep-time", "1m", "--to", "2m"],
            ],
            "after the sweep's end",
        ),
        (
            [
                *["carrier-to-noise", *SWEEP, "--carrier", "1M"],
                *["--noise", "1M", "--offset", "5M"],
            ],
            "noise bandwidth",
        ),
        (["intercept", "--center", "9G", "--span", "1M"], "Hz"),
    ],
)
def test_a_verb_refused_sets_nothing(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], message: str
) -> None:
    resource = measuring()
    with pytest.raises(ValueError, match=message):
        cli(monkeypatch, resource, *argv)
    assert not [sent for sent in resource.written if " " in sent]


def test_reflection_reads_marker_1_and_does_not_select(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = measuring()
    resource.answers[":INSTrument:MEASure?"] = "REFL"
    cli(monkeypatch, resource, "reflection", "400M")
    assert capsys.readouterr().out == (
        "frequency 400000000.0 Hz\nreturn loss 20.0 dB\n"
        "reflection coefficient 0.1\nVSWR 1.22\n"
    )
    assert not any(
        sent.startswith((":INSTrument:MEASure ", ":CAT", ":OUTPut "))
        for sent in resource.written
    )


def test_reflection_is_refused_unless_it_is_on(monkeypatch: pytest.MonkeyPatch) -> None:
    resource = measuring()
    with pytest.raises(ValueError, match="not on \\(off is\\)"):
        cli(monkeypatch, resource, "reflection", "400M")
    assert ":INITiate:IMMediate" not in resource.written


def test_measurement_prints_and_turns_off(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resource = measuring()
    resource.answers[":INSTrument:MEASure?"] = "CHP"
    cli(monkeypatch, resource, "measurement")
    assert capsys.readouterr().out == "channel-power\n"
    driver = cli(monkeypatch, resource, "measurement", "off")
    assert driver.measurement() is Measurement.OFF


def test_the_average_type_is_set() -> None:
    resource = measuring()
    analyzer(resource).set_average_type(average_type=AverageType.POWER)
    assert ":AVERage:TYPE POWer" in resource.written
