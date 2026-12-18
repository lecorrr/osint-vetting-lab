"""Perceptual hashes: 64-bit fingerprints that stay close when an image is resized,
recompressed or lightly retouched, and move apart when what it shows changes.

Each hash is computed from a small grayscale copy of the image, which the caller makes:

- average hash, from 8x8 pixels: a bit per pixel, set when it is brighter than the mean;
- difference hash, from 9x8 pixels: a bit per pixel pair, set when the right one is brighter;
- perceptual hash, from 32x32 pixels: the 8x8 lowest frequencies of the discrete cosine
  transform, a bit each, set when the coefficient is above their median.

The Hamming distance between two hashes counts the bits that differ: 0 for the same
picture, a few for a resized or recompressed copy, around 32 for unrelated pictures.
"""

import math
import statistics
from collections.abc import Iterable, Sequence
from functools import cache

from vetlab.errors import InvalidInputError

type Pixels = Sequence[Sequence[int]]  # rows of gray values, 0 to 255

HASH_BITS = 64
AVERAGE_SIZE = (8, 8)  # width, height
DIFFERENCE_SIZE = (9, 8)
PERCEPTUAL_SIZE = (32, 32)
_LOW_FREQUENCIES = 8


def average_hash(pixels: Pixels) -> int:
    values = _flat(pixels, AVERAGE_SIZE)
    mean = sum(values) / len(values)
    return _bits(value > mean for value in values)


def difference_hash(pixels: Pixels) -> int:
    _flat(pixels, DIFFERENCE_SIZE)
    return _bits(row[x + 1] > row[x] for row in pixels for x in range(len(row) - 1))


def perceptual_hash(pixels: Pixels) -> int:
    size = PERCEPTUAL_SIZE[0]
    _flat(pixels, PERCEPTUAL_SIZE)
    basis = _cosines(size, _LOW_FREQUENCIES)
    # The transform is separable: along each row first, then down each column.
    rows = [
        [sum(b * p for b, p in zip(wave, row, strict=True)) for wave in basis] for row in pixels
    ]
    # Rounded, so that coefficients which are zero in exact arithmetic compare as zero.
    low = [
        round(sum(wave[y] * rows[y][u] for y in range(size)), 6)
        for wave in basis
        for u in range(_LOW_FREQUENCIES)
    ]
    median = statistics.median(low)
    return _bits(value > median for value in low)


def changed_blocks(a: Pixels, b: Pixels, block: int = 8, level: int = 24) -> float:
    """The share, in percent, of `block` x `block` squares whose mean brightness differs by
    more than `level` between two images of the same size. Recompression moves block means
    by a few levels; a pasted stamp or a rewritten line moves them by tens."""
    height, width = len(a), len(a[0]) if a else 0
    if len(b) != height or any(len(row) != width for row in (*a, *b)):
        raise ValueError("both images must have the same size")
    if height < block or width < block:
        raise ValueError(f"images must be at least {block} pixels each way")
    blocks = changed = 0
    for top in range(0, height - block + 1, block):
        for left in range(0, width - block + 1, block):
            total = 0
            for y in range(top, top + block):
                total += sum(a[y][left : left + block]) - sum(b[y][left : left + block])
            blocks += 1
            changed += abs(total) > level * block * block
    return 100.0 * changed / blocks


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def to_hex(value: int) -> str:
    if not 0 <= value < 1 << HASH_BITS:
        raise ValueError(f"{value} is not a {HASH_BITS}-bit hash")
    return f"{value:016x}"


def from_hex(text: str) -> int:
    """A hash read back from storage or from another process."""
    if len(text) != 16 or any(c not in "0123456789abcdef" for c in text):
        raise InvalidInputError(f"{text[:40]!r} is not a 16-digit lowercase hex hash")
    return int(text, 16)


@cache
def _cosines(samples: int, frequencies: int) -> tuple[tuple[float, ...], ...]:
    """DCT-II basis without normalisation: scaling does not move a median comparison."""
    return tuple(
        tuple(math.cos(math.pi * (2 * x + 1) * u / (2 * samples)) for x in range(samples))
        for u in range(frequencies)
    )


def _flat(pixels: Pixels, size: tuple[int, int]) -> list[int]:
    width, height = size
    if len(pixels) != height or any(len(row) != width for row in pixels):
        raise ValueError(f"expected {height} rows of {width} gray values")
    values = [value for row in pixels for value in row]
    if any(not 0 <= value <= 255 for value in values):
        raise ValueError("gray values must be 0 to 255")
    return values


def _bits(flags: Iterable[bool]) -> int:
    value = 0
    for flag in flags:
        value = (value << 1) | flag
    return value
