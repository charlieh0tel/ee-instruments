"""A Windows bitmap (BMP) as an instrument sends its screen, and the same
picture as a PNG.

Only what the instruments here send is read: 24 bits a pixel, not compressed,
behind the 40-byte information header or a longer one.  Anything else raises
ValueError.
"""

import struct
import zlib

# The file header and the information header: signature, file size, two
# reserved words, the pixels' offset; the information header's own size,
# width, height (negative with the top row first), planes, bits a pixel and
# compression; the rest is not read.
_HEADERS = struct.Struct("<2sI4xIIiiHHI20x")
HEADERS_SIZE = _HEADERS.size
_SIGNATURE = b"BM"
_INFORMATION_SIZE = 40
_BITS_PER_PIXEL = 24
_BYTES_PER_PIXEL = _BITS_PER_PIXEL // 8
_NOT_COMPRESSED = 0
# A row of a bitmap is filled up to a multiple of this many bytes.
_ROW_ALIGNMENT = 4

_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# A PNG's image header: width, height, bits a sample, color type (RGB),
# compression, filter method, interlace.
_IMAGE_HEADER = struct.Struct(">IIBBBBB")
_BITS_PER_SAMPLE = 8
_RGB = 2
# The filter type before each row: none.
_NO_FILTER = b"\0"


def file_size(headers: bytes) -> int:
    """The size of a bitmap file, in bytes, from its first HEADERS_SIZE."""
    signature, size, *_ = _HEADERS.unpack(headers)
    if signature != _SIGNATURE or size < HEADERS_SIZE:
        raise ValueError(f"not a bitmap: begins {headers[:16]!r}")
    return int(size)


def _chunk(kind: bytes, data: bytes) -> bytes:
    checksum = zlib.crc32(kind + data)
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", checksum)


def png(bitmap: bytes) -> bytes:
    """A bitmap file's picture as a PNG file."""
    if len(bitmap) < HEADERS_SIZE or len(bitmap) != file_size(bitmap[:HEADERS_SIZE]):
        raise ValueError(f"not a whole bitmap: {len(bitmap)} bytes")
    _, _, offset, information, width, height, _, bits, compression = (
        _HEADERS.unpack_from(bitmap)
    )
    if (
        information < _INFORMATION_SIZE
        or bits != _BITS_PER_PIXEL
        or compression != _NOT_COMPRESSED
    ):
        raise ValueError(
            f"bitmap of {bits} bits a pixel, compression {compression}: only"
            f" {_BITS_PER_PIXEL}, not compressed, is read"
        )
    used = width * _BYTES_PER_PIXEL
    stride = -(-used // _ROW_ALIGNMENT) * _ROW_ALIGNMENT
    rows = abs(height)
    if width <= 0 or rows == 0 or offset + stride * rows > len(bitmap):
        raise ValueError(f"bitmap of {width} x {rows} in {len(bitmap)} bytes")
    pixels = bytearray()
    # The bottom row is first, unless the height is negative.
    for row in range(rows) if height < 0 else reversed(range(rows)):
        start = offset + row * stride
        line = bytearray(bitmap[start : start + used])
        # Blue, green, red to red, green, blue.
        line[0::3], line[2::3] = line[2::3], line[0::3]
        pixels += _NO_FILTER + line
    header = _IMAGE_HEADER.pack(width, rows, _BITS_PER_SAMPLE, _RGB, 0, 0, 0)
    return b"".join(
        (
            _PNG_SIGNATURE,
            _chunk(b"IHDR", header),
            _chunk(b"IDAT", zlib.compress(bytes(pixels))),
            _chunk(b"IEND", b""),
        )
    )
