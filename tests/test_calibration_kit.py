from pathlib import Path

import pytest

from ee_instruments.calibration_kit import Kit, Standard, StandardType, parse

EXAMPLE = Path(__file__).parent.parent / "cal_kits" / "example.toml"
# A kit of a short and an open.
KIT = """
label = "MYKIT"
base = "n50"

[standard.1]
type = "short"
offset_delay_s = 60.208e-12
offset_loss_ohm_per_s = 1e9
offset_z0_ohm = 50
min_frequency_hz = 0
max_frequency_hz = 3e9
label = "SHORT (M)"

[standard.2]
type = "open"
c0 = 79.4
c1 = 0.0
c2 = 40.0
c3 = -1.5
offset_delay_s = 0.0
offset_loss_ohm_per_s = 0.0
offset_z0_ohm = 50.0
min_frequency_hz = 0.0
max_frequency_hz = 3e9
"""


def test_parse_reads_each_standard_by_its_number() -> None:
    assert parse(KIT) == Kit(
        label="MYKIT",
        base="n50",
        standards={
            1: Standard(
                type=StandardType.SHORT,
                offset_delay_s=60.208e-12,
                offset_loss_ohm_per_s=1e9,
                offset_z0_ohm=50.0,
                min_frequency_hz=0.0,
                max_frequency_hz=3e9,
                label="SHORT (M)",
            ),
            2: Standard(
                type=StandardType.OPEN,
                offset_delay_s=0.0,
                offset_loss_ohm_per_s=0.0,
                offset_z0_ohm=50.0,
                min_frequency_hz=0.0,
                max_frequency_hz=3e9,
                capacitance=(79.4, 0.0, 40.0, -1.5),
            ),
        },
    )


def test_the_example_kit_is_a_kit_of_placeholders() -> None:
    text = EXAMPLE.read_text(encoding="ascii")
    kit = parse(text)
    assert sorted(kit.standards) == [1, 2, 3, 4, 7, 8]
    assert [kit.standards[n].type for n in (1, 2, 3, 4, 7, 8)] == [
        StandardType.SHORT,
        StandardType.OPEN,
        StandardType.LOAD,
        StandardType.THRU,
        StandardType.SHORT,
        StandardType.OPEN,
    ]
    numbers = [line for line in text.splitlines() if " = " in line and '"' not in line]
    assert numbers
    assert all("PLACEHOLDER" in line for line in numbers)


@pytest.mark.parametrize(
    ("old", "new", "match"),
    [
        ('label = "MYKIT"', "", "kit: label is not a string"),
        ('base = "n50"', "base = 50", "kit: base is not a string"),
        ('base = "n50"', 'base = "n50"\nmaker = "x"', "kit: unknown maker"),
        ("[standard.1]", "[standard.one]", "standard one: not a positive integer"),
        ("[standard.1]", "[standard.0]", "standard 0: not a positive integer"),
        ("[standard.1]", "[standard.01]", "standard 01: written with a leading zero"),
        ("[standard.2]", "[standard.01]", "standard 01: written with a leading zero"),
        ('type = "short"', 'type = "sliding"', "standard 1: type is not one of"),
        ('type = "short"', "", "standard 1: type is not a string"),
        ("offset_z0_ohm = 50\n", "", "standard 1: offset_z0_ohm is not a number"),
        ("offset_z0_ohm = 50\n", "offset_z0_ohm = true\n", "not a number"),
        ("offset_z0_ohm = 50\n", "offset_z0_ohm = inf\n", "not finite"),
        ("offset_z0_ohm = 50\n", 'offset_z0_ohm = "50"\n', "not a number"),
        ("c3 = -1.5\n", "", "standard 2: c3 is not a number"),
        ("c2 = 40.0", "c2 = nan", "standard 2: c2 is not finite"),
        ('type = "short"', 'type = "short"\nc0 = 1.0', "a short has no c0"),
        ("offset_z0_ohm = 50\n", "offset_z0 = 50\n", "a short has no offset_z0"),
        ("min_frequency_hz = 0\n", "min_frequency_hz = 4e9\n", "above max"),
        ('label = "SHORT (M)"', "label = 1", "standard 1: label is not a string"),
        ("[standard.1]", "[standard.1", "not TOML"),
    ],
)
def test_a_file_not_of_the_form_raises(old: str, new: str, match: str) -> None:
    assert old in KIT
    with pytest.raises(ValueError, match=match):
        parse(KIT.replace(old, new, 1))


@pytest.mark.parametrize("text", ['label = "A"\nbase = "n50"\n', "standard = 1\n"])
def test_a_kit_with_no_standards_raises(text: str) -> None:
    with pytest.raises(ValueError, match="no standards"):
        parse(text)


def test_a_standard_that_is_not_a_table_raises() -> None:
    with pytest.raises(ValueError, match="standard 1: not a table"):
        parse('label = "A"\nbase = "n50"\n[standard]\n1 = 2\n')
