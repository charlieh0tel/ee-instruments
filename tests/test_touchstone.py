import pytest

from ee_instruments.touchstone import TWO_PORT_ORDER, ports_of, touchstone

FREQUENCIES_HZ = [1e6, 2e6]
# Every file's first line.
REVISION = "! revision: abc1234"


def test_a_one_port_file() -> None:
    text = touchstone(FREQUENCIES_HZ, [[0.5 - 0.25j, -1.0]])
    assert (
        text
        == REVISION + "\n# HZ S RI R 50.0\n1000000.0 0.5 -0.25\n2000000.0 -1.0 0.0\n"
    )


def test_a_two_port_file_is_s11_s21_s12_s22() -> None:
    assert TWO_PORT_ORDER == ("S11", "S21", "S12", "S22")
    s11, s21, s12, s22 = ([n + 0.5j, n + 10 + 0j] for n in (11, 21, 12, 22))
    text = touchstone(FREQUENCIES_HZ, [s11, s21, s12, s22])
    assert text.splitlines() == [
        REVISION,
        "# HZ S RI R 50.0",
        "1000000.0 11.0 0.5 21.0 0.5 12.0 0.5 22.0 0.5",
        "2000000.0 21.0 0.0 31.0 0.0 22.0 0.0 32.0 0.0",
    ]


def test_comments_come_after_the_revision_and_the_reference_is_given() -> None:
    text = touchstone(
        [3e9], [[1j]], comments=["HP 8753A", "", "0 dBm"], reference_ohm=75
    )
    assert text.splitlines() == [
        REVISION,
        "! HP 8753A",
        "!",
        "! 0 dBm",
        "# HZ S RI R 75.0",
        "3000000000.0 0.0 1.0",
    ]


def test_numbers_read_back_as_they_were() -> None:
    value = complex(0.1 + 0.2, -1.2345678901234567e-7)
    line = touchstone([123456789.125], [[value]]).splitlines()[-1]
    frequency, real, imag = map(float, line.split())
    assert (frequency, complex(real, imag)) == (123456789.125, value)


def test_no_points_is_a_file_of_its_option_line() -> None:
    assert touchstone([], [[]]) == REVISION + "\n# HZ S RI R 50.0\n"


@pytest.mark.parametrize(
    ("frequencies_hz", "parameters", "match"),
    [
        (FREQUENCIES_HZ, [], "S-parameters"),
        (FREQUENCIES_HZ, [[0j, 0j]] * 2, "S-parameters"),
        (FREQUENCIES_HZ, [[0j]], "1 values for 2 frequencies"),
        (FREQUENCIES_HZ, [[0j, 0j]] * 3 + [[0j]], "1 values for 2 frequencies"),
        ([2e6, 1e6], [[0j, 0j]], "not rising"),
        ([1e6, 1e6], [[0j, 0j]], "not rising"),
        ([1e6], [[complex("nan")]], "not a finite number"),
        ([float("inf")], [[0j]], "not a finite number"),
    ],
)
def test_what_is_not_a_file_raises(
    frequencies_hz: list[float], parameters: list[list[complex]], match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        touchstone(frequencies_hz, parameters)


def test_a_comment_of_two_lines_raises() -> None:
    with pytest.raises(ValueError, match="more than one line"):
        touchstone([1e6], [[0j]], comments=["one\n# HZ"])


@pytest.mark.parametrize(("suffix", "ports"), [(".s1p", 1), (".s2p", 2), (".S2P", 2)])
def test_ports_of_a_suffix(suffix: str, ports: int) -> None:
    assert ports_of(suffix) == ports


@pytest.mark.parametrize("suffix", ["", ".s3p", ".txt"])
def test_another_suffix_raises(suffix: str) -> None:
    with pytest.raises(ValueError, match="not one of"):
        ports_of(suffix)
