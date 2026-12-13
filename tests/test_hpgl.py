import logging
import re
from pathlib import Path

import pytest

from ee_instruments.hpgl import DEFAULT_P1, DEFAULT_P2, grab, svg

# A frame, a dashed trace in pen 2 and a label, as a plot might be.
PLOT = (
    "IN;SP1;PU;PA1000,1000;PD;PA5000,1000,5000,4000,1000,4000,1000,1000;PU;"
    "SP2;LT2;PA1000,2000;PD;PR2000,1000,2000,-500;PU;LT;"
    "SP1;PA1000,4200;SI0.2,0.3;LBCH1 S21\x03;"
)


def elements(text: str, tag: str) -> list[str]:
    return re.findall(rf"<{tag}\b[^>]*>(?:[^<]*</{tag}>)?", text)


def test_a_plot_becomes_lines_and_a_label() -> None:
    text = svg(PLOT)
    assert text.isascii()
    assert text.startswith('<?xml version="1.0" encoding="US-ASCII"?>\n<svg ')
    assert text.endswith("</svg>\n")
    # Cropped to the frame and the label, 200 units around; y runs down.
    assert 'viewBox="800 0 4400 3720"' in text
    assert 'width="110mm" height="93mm"' in text
    frame, trace = elements(text, "polyline")
    assert frame == (
        '<polyline points="1000,3520 5000,3520 5000,520 1000,520 1000,3520"'
        ' stroke="black"/>'
    )
    # Short dashes: half of 4% of the distance from P1 to P2 each.
    assert trace == (
        '<polyline points="1000,2520 3000,1520 5000,2020" stroke="red"'
        ' stroke-dasharray="246.45 246.45"/>'
    )
    assert elements(text, "text") == [
        (
            '<text x="1000" y="320" font-size="171.43" textLength="840"'
            ' lengthAdjust="spacingAndGlyphs" fill="black">CH1 S21</text>'
        )
    ]


def test_pen_up_moves_draw_nothing() -> None:
    assert elements(svg("PU0,0;PA100,100;PD200,100;PU;PA900,900;"), "polyline") == [
        '<polyline points="100,200 200,200" stroke="black"/>'
    ]


def test_a_pen_put_down_and_lifted_leaves_a_dot() -> None:
    assert elements(svg("PA10,20;PD;PU;"), "path") == [
        '<path d="M10,200h0" stroke="black"/>'
    ]


def test_line_type_0_is_dots_at_the_points() -> None:
    assert elements(svg("LT0;PA0,0;PD;PA100,0,200,0;PU;"), "path") == [
        '<path d="M0,200h0 M100,200h0 M200,200h0" stroke="black"/>'
    ]


@pytest.mark.parametrize("line_type", ["LT;", "LT7;", "LT10;", ""])
def test_no_line_type_or_one_from_7_is_solid(line_type: str) -> None:
    text = svg(f"{line_type}PA0,0;PD;PA100,0;PU;")
    assert "stroke-dasharray" not in text


def test_a_line_types_pattern_length_is_a_percentage_of_p1_to_p2() -> None:
    text = svg("IP0,0,3000,4000;LT3,10;PA0,0;PD;PA3000,0;PU;")
    # 10% of 5000, 70% drawn and 30% not.
    assert 'stroke-dasharray="350 150"' in text


def test_pen_0_draws_nothing_and_a_pen_past_the_last_color_starts_again() -> None:
    text = svg("SP0;PA0,0;PD;PA50,50;PU;LBno\x03;SP9;PA0,0;PD;PA100,0;PU;")
    assert elements(text, "polyline") == [
        '<polyline points="0,200 100,200" stroke="black"/>'
    ]
    assert elements(text, "text") == []


def test_separators_and_case_do_not_matter() -> None:
    spaced = svg("pa 0 0\n PD\r\nPA100,0 100,50;;PU")
    assert spaced == svg("PA0,0;PD;PA100,0,100,50;PU;")


def test_a_label_ends_at_etx_or_what_dt_gives_and_may_hold_instructions() -> None:
    assert elements(svg("PA0,0;LBPA1,2;PD\x03PA0,0;"), "text")[0].endswith(
        ">PA1,2;PD</text>"
    )
    assert elements(svg("PA0,0;DT#;LBa;b#PA0,0;"), "text")[0].endswith(">a;b</text>")
    # DF gives ETX back.
    assert elements(svg("DT#;DF;PA0,0;LBa#b\x03"), "text")[0].endswith(">a#b</text>")


def test_a_label_is_escaped_and_stays_ascii() -> None:
    text = svg("PA0,0;LBa<b>&c \xb5\x03")
    assert ">a&lt;b&gt;&amp;c &#181;</text>" in text
    assert text.isascii()


def test_a_label_moves_the_pen_past_it() -> None:
    # 0.2 cm wide characters are 80 units, 120 apart.
    text = svg("SI0.2,0.3;PA0,0;LBab\x03LBc\x03")
    assert [re.search(r'x="([^"]*)"', e)[1] for e in elements(text, "text")] == [  # type: ignore[index]
        "0",
        "240",
    ]


def test_a_carriage_return_and_line_feed_start_a_line_below() -> None:
    text = svg("SI0.2,0.3;PA1000,1000;LBab\r\ncd\x03")
    first, second = elements(text, "text")
    assert 'x="1000" y="320"' in first
    # Two character heights lower: 240 units.
    assert 'x="1000" y="560"' in second


def test_a_label_direction_turns_the_text() -> None:
    text = svg("PA1000,1000;DI0,1;SI0.2,0.3;LBup\x03")
    assert 'transform="rotate(-90 1000 440)"' in text
    # The label runs up the page: 240 long, 120 high to its left.
    assert 'viewBox="680 0 520 640"' in text


def test_character_size_relative_to_p1_and_p2() -> None:
    text = svg("IP0,0,10000,5000;SR1,2;PA0,0;LBab\x03")
    # 1% of 10000 wide, 2% of 5000 high.
    assert 'textLength="300"' in text
    assert f'font-size="{100 / 0.7:.2f}"' in text


def test_scaling_maps_user_units_onto_p1_and_p2() -> None:
    scaled = svg("IP1000,1000,5000,3000;SC0,100,0,10;PA0,0;PD;PA100,10;PR-50,0;PU;")
    plain = svg("PA1000,1000;PD;PA5000,3000;PR-2000,0;PU;")
    assert elements(scaled, "polyline") == elements(plain, "polyline")


def test_the_default_scaling_points_are_a_plotters() -> None:
    (x1, y1), (x2, y2) = DEFAULT_P1, DEFAULT_P2
    scaled = svg("IN;SC0,1,0,1;PA0,0;PD;PA1,1;PU;")
    plain = svg(f"PA{x1},{y1};PD;PA{x2},{y2};PU;")
    assert elements(scaled, "polyline") == elements(plain, "polyline")


def test_character_plot_moves_by_characters_and_lines() -> None:
    text = svg("SI0.2,0.3;PA0,0;CP2,1;LBa\x03")
    # Two characters right (240), one line up (240).
    assert elements(text, "text")[0].startswith('<text x="240" y="320"')


def test_an_unknown_instruction_is_skipped_and_logged_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        text = svg("IW0,0,100,100;VS10;PA0,0;PD;PA100,0;PU;IW;PG;")
    assert len(elements(text, "polyline")) == 1
    assert [r.getMessage() for r in caplog.records] == ["HP-GL instruction IW skipped"]


LINE = "SP1;PA0,0;PD;PA100,0;PU;"


@pytest.mark.parametrize(
    ("hpgl", "skipped"),
    [
        ("SM*;" + LINE, "SM"),
        ("SM;" + LINE + "SMA" + LINE, "SM"),
        ("BLabc;PA9\x03" + LINE, "BL"),
        ("WDsweeping\x03" + LINE, "WD"),
        ("\x1b.(" + LINE, "ESC ."),
        ("\x1b.I81;;17:" + LINE + "\x1b.Z", "ESC ."),
        ("IW0,*;" + LINE, "IW"),
    ],
)
def test_an_instruction_not_taken_is_skipped_whatever_its_parameters(
    caplog: pytest.LogCaptureFixture, hpgl: str, skipped: str
) -> None:
    with caplog.at_level(logging.WARNING):
        text = svg(hpgl)
    assert elements(text, "polyline") == [
        '<polyline points="0,200 100,200" stroke="black"/>'
    ] * hpgl.count(LINE)
    assert [r.getMessage() for r in caplog.records] == [
        f"HP-GL instruction {skipped} skipped"
    ]


@pytest.mark.parametrize(
    ("hpgl", "match"),
    [
        ("", "draws nothing"),
        ("PA0,0;PD1E3,100;", "not an instruction"),
        ("\x1bE" + LINE, "not an instruction"),
        ("IN;SP1;PA0,0;PU;", "draws nothing"),
        ("PA0,0;PD;PA1;", "odd number"),
        ("PA0,0;P1;", "not an instruction"),
        ("12;", "not an instruction"),
        ("PA0,0,1..2,3;", "not numbers"),
        ("SI1;", "parameters, not 2"),
        ("IP0,0;", "parameters, not 4"),
        ("SC0,0,0,1;", "no range"),
        ("DI0,0;", "no direction"),
    ],
)
def test_what_is_not_a_plot_raises(hpgl: str, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        svg(hpgl)


def test_grab_writes_the_picture_and_the_plot_as_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    plot = "IN;SP1;PU0,0;PD100,100;"
    picture, raw = tmp_path / "p.svg", tmp_path / "p.hpgl"
    grab(plot, file=picture, raw=raw)
    assert picture.read_text(encoding="ascii") == svg(plot)
    assert raw.read_text(encoding="ascii") == plot
    grab(plot, file=None, raw=None)
    assert capsys.readouterr().out == svg(plot)


def test_grab_refuses_a_plot_it_cannot_draw(tmp_path: Path) -> None:
    picture, raw = tmp_path / "p.svg", tmp_path / "p.hpgl"
    with pytest.raises(SystemExit, match="cannot be drawn .the plot draws nothing.$"):
        grab("IN;SP1;PU;", file=picture, raw=raw)
    assert raw.read_text(encoding="ascii") == "IN;SP1;PU;"
    assert not picture.exists()
