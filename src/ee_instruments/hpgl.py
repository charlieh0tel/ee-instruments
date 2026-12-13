"""HP-GL plotter instructions as an SVG picture.

`svg()` draws what a pen plotter would: lines by pen and line type, and
labels.  Lengths are plotter units, 0.025 mm; the picture is cropped to
what is drawn.

Instructions taken: IN DF (defaults), IP SC (scaling), SP (pen), PU PD PA
PR (lines), LT (line type), LB DT (labels), SI SR (character size), DI DR
(label direction), CP (character plot).  VS PG AF NR change no picture.
Any other is skipped and logged, once a mnemonic, whatever its
parameters: BL and WD with their text, SM with its character, and a
device control instruction (ESC . and a character, with parameters as far
as a colon if it has any).  A number has no exponent, as in HP-GL.

`add_grab_arguments()` and `grab()` are an instrument's `grab` verb: the
plot as SVG to a file or standard output, and the HP-GL as read too if
asked.

Not from an instrument's manual, so to check against a real plot: the
plotter's default P1 and P2 and character size (an HP 7475A's, A-size
paper),
the dash patterns of line types 1 to 6, the pens' colors, and the
typeface, which is the viewer's monospace font fitted to each label's
length, not a plotter's stroked characters.
"""

import argparse
import logging
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

logger = logging.getLogger(__name__)

UNITS_PER_MM = 40
UNITS_PER_CM = 10 * UNITS_PER_MM
# The scaling points P1 and P2 a plotter starts with, as (x, y).
DEFAULT_P1 = (250.0, 596.0)
DEFAULT_P2 = (10250.0, 7796.0)
# The character width and height a plotter starts with, cm.
DEFAULT_CHARACTER_CM = (0.19, 0.27)
# The same, plotter units.
DEFAULT_CHARACTER = (
    DEFAULT_CHARACTER_CM[0] * UNITS_PER_CM,
    DEFAULT_CHARACTER_CM[1] * UNITS_PER_CM,
)
# What SR with no parameters gives it, percent of P2 - P1 in x and y.
DEFAULT_CHARACTER_PCT = (0.75, 1.5)
# From one character to the next, in character widths, and from one line
# to the next, in character heights.
CHARACTER_PITCH = 1.5
LINE_PITCH = 2.0
# A capital's height in a monospace font, in font sizes.
CAP_HEIGHT_EM = 0.7
# What ends a label until DT gives another: ETX.
DEFAULT_TERMINATOR = "\x03"
# A line type's pattern length, percent of the distance from P1 to P2.
PATTERN_PCT = 4.0
# Line type -> its pattern, percent of the pattern length drawn and
# skipped in turn.  A zero is a dot.  Type 0 is dots at the points given;
# a type not here, or none, is a solid line.
PATTERNS: Final = {
    1: (0, 100),
    2: (50, 50),
    3: (70, 30),
    4: (80, 10, 0, 10),
    5: (70, 10, 10, 10),
    6: (50, 10, 10, 10, 10, 10),
}
DOTS = 0
# Pen -> its color; a higher pen starts again at the first.  Pen 0 is no
# pen: nothing is drawn.
PEN_COLORS = ("black", "red", "green", "blue", "darkorange", "purple", "teal", "brown")
NO_PEN = 0
# A pen's line, plotter units: 0.3 mm.
PEN_WIDTH = 12
# Around what is drawn, plotter units.
MARGIN = 200
# Instructions that change nothing in a picture.
NO_EFFECT = frozenset({"VS", "PG", "AF", "NR"})
# Instructions that set the defaults.
RESETS = ("IN", "DF")
SEPARATORS = " ,\t\r\n"
LABEL = "LB"
# Instructions whose parameter is text as far as the label terminator.
TEXT = frozenset({LABEL, "BL", "WD"})
# The instruction whose parameter is one character, or none.
SYMBOL_MODE = "SM"
# What a device control instruction starts with, and what it is logged as.
ESCAPE = "\x1b"
DEVICE_CONTROL = ESCAPE + "."
DEVICE_CONTROL_NAME = "ESC ."
# Those with no parameters; any other's end with a colon.
BARE_DEVICE_CONTROLS = frozenset("()YZJKLOEBR")
DEVICE_CONTROL_END = ":"
# Instructions with numbers for parameters that svg() takes.
DRAWN = frozenset(
    {*RESETS, *NO_EFFECT, "IP", "SC", "SP", "LT", "PU", "PD", "PA", "PR"}
    | {"SI", "SR", "DI", "DR", "CP"}
)

Point = tuple[float, float]


@dataclass(frozen=True)
class Line:
    """Points joined by a pen, or with line type DOTS marked by it."""

    pen: int
    line_type: int | None
    # The line type's pattern length, plotter units.
    pattern: float
    points: tuple[Point, ...]


@dataclass(frozen=True)
class Label:
    """Text from `origin`, its first character's lower left, along
    `direction`, a unit vector."""

    pen: int
    origin: Point
    direction: Point
    # One character's, plotter units.
    width: float
    height: float
    text: str

    @property
    def length(self) -> float:
        return len(self.text) * CHARACTER_PITCH * self.width

    def corners(self) -> list[Point]:
        (x, y), (run, rise) = self.origin, self.direction
        along = (run * self.length, rise * self.length)
        up = (-rise * self.height, run * self.height)
        return [
            (x, y),
            (x + along[0], y + along[1]),
            (x + up[0], y + up[1]),
            (x + along[0] + up[0], y + along[1] + up[1]),
        ]


@dataclass
class _Plotter:
    """A plotter's state, and what it has drawn."""

    p1: Point = DEFAULT_P1
    p2: Point = DEFAULT_P2
    # User units at P1 and P2, as SC gives them: (x1, x2, y1, y2).
    scale: tuple[float, float, float, float] | None = None
    position: Point = (0.0, 0.0)
    down: bool = False
    # PR, not PA, was the last of the two.
    relative: bool = False
    pen: int = 1
    line_type: int | None = None
    pattern_pct: float = PATTERN_PCT
    # One character's width and height, plotter units.
    character: Point = DEFAULT_CHARACTER
    direction: Point = (1.0, 0.0)
    # The line being drawn.
    points: list[Point] = field(default_factory=list)
    drawn: list[Line | Label] = field(default_factory=list)
    skipped: set[str] = field(default_factory=set)

    def extent(self) -> Point:
        return (self.p2[0] - self.p1[0], self.p2[1] - self.p1[1])

    def defaults(self) -> None:
        """DF: all but P1, P2, the pen and its position."""
        self.end_line()
        self.scale = None
        self.relative = False
        self.line_type = None
        self.pattern_pct = PATTERN_PCT
        self.character = DEFAULT_CHARACTER
        self.direction = (1.0, 0.0)

    def end_line(self, dot: bool = False) -> None:
        """What a change of pen or line type, a label or pen up does.  A
        pen that went down and did not move leaves a dot, when it goes
        up."""
        if len(self.points) > (0 if dot else 1) and self.pen != NO_PEN:
            pattern = math.hypot(*self.extent()) * self.pattern_pct / 100
            self.drawn.append(
                Line(self.pen, self.line_type, pattern, tuple(self.points))
            )
        self.points = [self.position] if self.down else []

    def set_down(self, down: bool) -> None:
        if down and not self.down:
            self.points = [self.position]
        self.down = down
        if not down:
            self.end_line(dot=True)

    def move(self, values: list[float], mnemonic: str) -> None:
        if len(values) % 2:
            raise ValueError(f"{mnemonic}: an odd number of coordinates")
        for x, y in zip(values[::2], values[1::2], strict=True):
            self.position = self.plotter_units(x, y)
            if self.down:
                self.points.append(self.position)

    def plotter_units(self, x: float, y: float) -> Point:
        """Where a coordinate pair is, by the scaling and PA or PR."""
        factor, origin = (1.0, 1.0), (0.0, 0.0)
        if self.scale is not None:
            x1, x2, y1, y2 = self.scale
            width, height = self.extent()
            factor = (width / (x2 - x1), height / (y2 - y1))
            origin = (self.p1[0] - x1 * factor[0], self.p1[1] - y1 * factor[1])
        if self.relative:
            origin = self.position
        return (origin[0] + x * factor[0], origin[1] + y * factor[1])

    def character_plot(self, spaces: float, lines: float) -> None:
        """CP: the pen moved by characters along the label direction and
        lines up from it, drawing nothing."""
        (run, rise), (width, height) = self.direction, self.character
        along, up = spaces * CHARACTER_PITCH * width, lines * LINE_PITCH * height
        x, y = self.position
        self.position = (x + run * along - rise * up, y + rise * along + run * up)
        self.end_line()

    def label(self, text: str) -> None:
        """LB: each line of the text, the pen left after the last
        character.  A carriage return goes back to where the label began,
        a line feed down a line; other control characters are dropped."""
        self.end_line()
        start = self.position
        run = ""

        def flush() -> None:
            if run and self.pen != NO_PEN:
                self.drawn.append(
                    Label(self.pen, self.position, self.direction, *self.character, run)
                )
            self.character_plot(len(run), 0)

        for character in text:
            if character == "\n":
                flush()
                run = ""
                self.character_plot(0, -1)
                (x, y), (dx, dy) = start, self.direction
                start = (
                    x + dy * LINE_PITCH * self.character[1],
                    y - dx * LINE_PITCH * self.character[1],
                )
            elif character == "\r":
                flush()
                run = ""
                self.position = start
            elif character.isprintable():
                run += character
        flush()


def _instructions(hpgl: str) -> list[tuple[str, str]]:
    """Each instruction's mnemonic, in capitals, and its parameters as
    written, or for LB, BL and WD its text; DT is taken here and not
    given, and a device control instruction is given as
    DEVICE_CONTROL_NAME.  Raises ValueError for what is not an
    instruction."""
    found = []
    terminator = DEFAULT_TERMINATOR
    index = 0
    while index < len(hpgl):
        if hpgl[index] in SEPARATORS + ";":
            index += 1
            continue
        if hpgl.startswith(DEVICE_CONTROL, index) and index + 2 < len(hpgl):
            index += len(DEVICE_CONTROL) + 1
            if hpgl[index - 1] not in BARE_DEVICE_CONTROLS:
                end = hpgl.find(DEVICE_CONTROL_END, index)
                index = len(hpgl) if end < 0 else end + 1
            found.append((DEVICE_CONTROL_NAME, ""))
            continue
        mnemonic = hpgl[index : index + 2].upper()
        if len(mnemonic) != 2 or not mnemonic.isalpha():
            raise ValueError(f"not an instruction: {hpgl[index : index + 10]!r}")
        index += 2
        if mnemonic in TEXT:
            end = hpgl.find(terminator, index)
            end = len(hpgl) if end < 0 else end
            found.append((mnemonic, hpgl[index:end]))
            index = end + 1
        elif mnemonic == SYMBOL_MODE:
            end = index + (hpgl[index : index + 1] not in ("", ";"))
            found.append((mnemonic, hpgl[index:end]))
            index = end
        elif mnemonic == "DT":
            # No character, a semicolon straight away, is ETX again.
            terminator = hpgl[index : index + 1].replace(";", "") or DEFAULT_TERMINATOR
            index += 1
        else:
            if mnemonic in RESETS:
                terminator = DEFAULT_TERMINATOR
            end = index
            while end < len(hpgl) and hpgl[end] != ";" and not hpgl[end].isalpha():
                end += 1
            found.append((mnemonic, hpgl[index:end]))
            index = end
    return found


def _numbers(mnemonic: str, parameters: str) -> list[float]:
    fields = parameters.replace(",", " ").split()
    try:
        return [float(f) for f in fields]
    except ValueError as error:
        raise ValueError(f"{mnemonic}: not numbers: {parameters!r}") from error


def _pair(mnemonic: str, values: list[float], default: Point) -> Point:
    """Two parameters, or the default for none."""
    if not values:
        return default
    if len(values) != 2:
        raise ValueError(f"{mnemonic}: {len(values)} parameters, not 2")
    return (values[0], values[1])


def _unit(mnemonic: str, run: float, rise: float) -> Point:
    length = math.hypot(run, rise)
    if length == 0:
        raise ValueError(f"{mnemonic}: no direction")
    return (run / length, rise / length)


def _act(plotter: _Plotter, mnemonic: str, parameters: str) -> None:
    """Do one instruction; one svg() does not take is skipped, and
    logged the first time, without its parameters being read."""
    if mnemonic == LABEL:
        plotter.label(parameters)
        return
    if mnemonic not in DRAWN:
        if mnemonic not in plotter.skipped:
            plotter.skipped.add(mnemonic)
            logger.warning("HP-GL instruction %s skipped", mnemonic)
        return
    values = _numbers(mnemonic, parameters)
    width, height = plotter.extent()
    if mnemonic in RESETS:
        plotter.defaults()
        if mnemonic == "IN":
            plotter.set_down(False)
            plotter.p1, plotter.p2 = DEFAULT_P1, DEFAULT_P2
    elif mnemonic == "IP":
        if len(values) not in (0, 4):
            raise ValueError(f"IP: {len(values)} parameters, not 4")
        corners = values or [*DEFAULT_P1, *DEFAULT_P2]
        plotter.p1, plotter.p2 = (corners[0], corners[1]), (corners[2], corners[3])
    elif mnemonic == "SC":
        if len(values) not in (0, 4):
            raise ValueError(f"SC: {len(values)} parameters, not 4")
        if values and (values[0] == values[1] or values[2] == values[3]):
            raise ValueError(f"SC: no range: {parameters!r}")
        plotter.scale = (values[0], values[1], values[2], values[3]) if values else None
    elif mnemonic == "SP":
        plotter.end_line()
        plotter.pen = int(values[0]) if values else NO_PEN
    elif mnemonic == "LT":
        plotter.end_line()
        plotter.line_type = int(values[0]) if values else None
        plotter.pattern_pct = values[1] if len(values) > 1 else PATTERN_PCT
    elif mnemonic in ("PU", "PD"):
        plotter.set_down(mnemonic == "PD")
        plotter.move(values, mnemonic)
    elif mnemonic in ("PA", "PR"):
        plotter.relative = mnemonic == "PR"
        plotter.move(values, mnemonic)
    elif mnemonic == "SI":
        w, h = _pair(mnemonic, values, DEFAULT_CHARACTER_CM)
        plotter.character = (w * UNITS_PER_CM, h * UNITS_PER_CM)
    elif mnemonic == "SR":
        w, h = _pair(mnemonic, values, DEFAULT_CHARACTER_PCT)
        plotter.character = (w * width / 100, h * height / 100)
    elif mnemonic == "DI":
        plotter.direction = _unit(mnemonic, *_pair(mnemonic, values, (1.0, 0.0)))
    elif mnemonic == "DR":
        run, rise = _pair(mnemonic, values, (1.0, 0.0))
        plotter.direction = _unit(mnemonic, run * width, rise * height)
    elif mnemonic == "CP":
        # None is a carriage return and line feed, which here is a line
        # down: where the line began is not kept.
        plotter.character_plot(*_pair(mnemonic, values, (0.0, -1.0)))


def _number(value: float) -> str:
    """To a hundredth of a plotter unit, without trailing zeros."""
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def _escaped(text: str) -> str:
    """Text for XML, in ASCII."""
    entities = {"&": "&amp;", "<": "&lt;", ">": "&gt;"}
    return "".join(entities.get(c, c if c.isascii() else f"&#{ord(c)};") for c in text)


def _color(pen: int) -> str:
    return PEN_COLORS[(pen - 1) % len(PEN_COLORS)]


def _line_svg(line: Line, flip: float) -> str:
    points = [(x, flip - y) for x, y in line.points]
    stroke = f'stroke="{_color(line.pen)}"'
    if line.line_type == DOTS or len(set(points)) == 1:
        dots = " ".join(f"M{_number(x)},{_number(y)}h0" for x, y in points)
        return f'<path d="{dots}" {stroke}/>'
    dashes = ""
    if line.line_type in PATTERNS:
        pattern = PATTERNS[line.line_type]
        lengths = " ".join(_number(part * line.pattern / 100) for part in pattern)
        dashes = f' stroke-dasharray="{lengths}"'
    joined = " ".join(f"{_number(x)},{_number(y)}" for x, y in points)
    return f'<polyline points="{joined}" {stroke}{dashes}/>'


def _label_svg(label: Label, flip: float) -> str:
    x, y = _number(label.origin[0]), _number(flip - label.origin[1])
    degrees = math.degrees(math.atan2(label.direction[1], label.direction[0]))
    turned = f' transform="rotate({_number(-degrees)} {x} {y})"' if degrees else ""
    return (
        f'<text x="{x}" y="{y}" font-size="{_number(label.height / CAP_HEIGHT_EM)}"'
        f' textLength="{_number(label.length)}" lengthAdjust="spacingAndGlyphs"'
        f' fill="{_color(label.pen)}"{turned}>'
        f"{_escaped(label.text)}</text>"
    )


def svg(hpgl: str) -> str:
    """The plot as an SVG document, in ASCII, its size that of the plot on
    paper.  Raises ValueError for what is not HP-GL, an instruction with
    parameters it does not take, or a plot that draws nothing."""
    plotter = _Plotter()
    for mnemonic, parameters in _instructions(hpgl):
        _act(plotter, mnemonic, parameters)
    plotter.set_down(False)
    corners = [
        point
        for item in plotter.drawn
        for point in (item.points if isinstance(item, Line) else item.corners())
    ]
    if not corners:
        raise ValueError("the plot draws nothing")
    left = min(x for x, _ in corners) - MARGIN
    bottom = min(y for _, y in corners) - MARGIN
    width = max(x for x, _ in corners) + MARGIN - left
    height = max(y for _, y in corners) + MARGIN - bottom
    # Plotter y is up, SVG y is down.
    flip = bottom + height
    head = (
        '<svg xmlns="http://www.w3.org/2000/svg"'
        f' width="{_number(width / UNITS_PER_MM)}mm"'
        f' height="{_number(height / UNITS_PER_MM)}mm"'
        f' viewBox="{_number(left)} 0 {_number(width)} {_number(height)}">'
    )
    paper = (
        f'<rect x="{_number(left)}" y="0" width="{_number(width)}"'
        f' height="{_number(height)}" fill="white"/>'
    )
    pens = (
        f'<g fill="none" stroke-width="{PEN_WIDTH}" stroke-linecap="round"'
        ' stroke-linejoin="round">'
    )
    lines = [
        '<?xml version="1.0" encoding="US-ASCII"?>',
        head,
        paper,
        pens,
        *(_line_svg(d, flip) for d in plotter.drawn if isinstance(d, Line)),
        "</g>",
        '<g font-family="monospace" xml:space="preserve">',
        *(_label_svg(d, flip) for d in plotter.drawn if isinstance(d, Label)),
        "</g>",
        "</svg>",
    ]
    return "\n".join(lines) + "\n"


def add_grab_arguments(verb: argparse.ArgumentParser) -> None:
    """A `grab` verb's arguments: `file` and `hpgl`, for `grab()`."""
    verb.add_argument("file", nargs="?", type=Path, help="default: standard output")
    verb.add_argument("--hpgl", type=Path, metavar="FILE", help="the plot as read")


def grab(hpgl: str, *, file: Path | None, raw: Path | None) -> None:
    """Write `hpgl` as read to `raw`, if given, then its picture to `file`,
    or standard output.  Raises SystemExit for a plot `svg()` refuses."""
    if raw is not None:
        raw.write_text(hpgl, encoding="ascii")
    try:
        picture = svg(hpgl)
    except ValueError as error:
        raise SystemExit(f"grab: the plot cannot be drawn ({error})") from error
    if file is None:
        sys.stdout.write(picture)
    else:
        file.write_text(picture, encoding="ascii")
