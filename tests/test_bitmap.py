"""A bitmap read, and written as a PNG."""

import io
import struct

import matplotlib.image
import numpy as np
import pytest
from fake_siglent_ssa3000x import bitmap_file

from ee_instruments import bitmap

# Rows from the top, each pixel red, green, blue; 3 wide, so a row is padded.
PICTURE = [
    [(255, 0, 0), (0, 255, 0), (0, 0, 255)],
    [(10, 13, 0), (1, 2, 3), (255, 255, 255)],
]


def altered(offset: int, value: bytes) -> bytes:
    file = bytearray(bitmap_file(PICTURE))
    file[offset : offset + len(value)] = value
    return bytes(file)


def decoded(png: bytes) -> list[list[tuple[int, ...]]]:
    image = matplotlib.image.imread(io.BytesIO(png), format="png")
    return [
        [tuple(int(sample) for sample in pixel[:3]) for pixel in row]
        for row in np.rint(image * 255)
    ]


def test_a_bitmap_becomes_the_same_picture_as_a_png() -> None:
    assert decoded(bitmap.png(bitmap_file(PICTURE))) == PICTURE


def test_a_bitmap_with_a_negative_height_has_its_top_row_first() -> None:
    top_first = altered(22, struct.pack("<i", -len(PICTURE)))
    assert decoded(bitmap.png(top_first)) == PICTURE[::-1]


def test_the_size_is_the_files() -> None:
    file = bitmap_file(PICTURE)
    assert bitmap.file_size(file[: bitmap.HEADERS_SIZE]) == len(file)


@pytest.mark.parametrize(
    ("file", "match"),
    [
        (altered(0, b"PK"), "not a bitmap"),
        (altered(2, struct.pack("<I", 10)), "not a bitmap"),
        (bitmap_file(PICTURE)[:-1], "not a whole bitmap"),
        (b"BM", "not a whole bitmap"),
        (altered(28, struct.pack("<H", 32)), "32 bits a pixel"),
        (altered(30, struct.pack("<I", 1)), "compression 1"),
        (altered(18, struct.pack("<i", 300)), "300 x 2"),
        (altered(18, struct.pack("<i", 0)), "0 x 2"),
    ],
)
def test_what_is_not_read_is_refused(file: bytes, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        bitmap.png(file)
