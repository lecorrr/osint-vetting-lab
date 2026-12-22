import pytest
from hypothesis import given
from hypothesis import strategies as st

from vetlab.core.imagehash import (
    average_hash,
    changed_blocks,
    difference_hash,
    from_hex,
    hamming,
    perceptual_hash,
    to_hex,
)
from vetlab.errors import InvalidInputError


def grid(width: int, height: int, value: int = 0) -> list[list[int]]:
    return [[value] * width for _ in range(height)]


def pixels(width: int, height: int, high: int = 255) -> st.SearchStrategy[list[list[int]]]:
    """A gray image drawn as one byte string. Drawing a thousand integers one by one was
    slow enough under coverage on a two-core machine to fail Hypothesis's health check."""
    size = width * height

    def image(data: bytes) -> list[list[int]]:
        return [
            [byte * high // 255 for byte in data[row * width : (row + 1) * width]]
            for row in range(height)
        ]

    return st.binary(min_size=size, max_size=size).map(image)


def shifted(image: list[list[int]], by: int) -> list[list[int]]:
    return [[value + by for value in row] for row in image]


def test_flat_images_hash_the_same_everywhere() -> None:
    assert average_hash(grid(8, 8, 128)) == 0
    assert difference_hash(grid(9, 8, 128)) == 0
    # Only the zero-frequency coefficient is above the median of a flat image's transform.
    assert to_hex(perceptual_hash(grid(32, 32, 128))) == "8000000000000000"
    assert perceptual_hash(grid(32, 32, 0)) == 0


@pytest.mark.parametrize(
    ("hasher", "bad"),
    [
        (average_hash, grid(8, 7)),
        (average_hash, grid(9, 8)),
        (difference_hash, grid(8, 8)),
        (perceptual_hash, grid(32, 31)),
        (perceptual_hash, [*grid(32, 31), [0] * 31]),
    ],
)
def test_a_grid_of_the_wrong_size_is_refused(hasher: object, bad: list[list[int]]) -> None:
    with pytest.raises(ValueError, match=r"expected \d+ rows of \d+ gray values"):
        hasher(bad)  # type: ignore[operator]


@pytest.mark.parametrize("value", [-1, 256])
def test_gray_values_must_be_bytes(value: int) -> None:
    image = grid(8, 8)
    image[3][3] = value
    with pytest.raises(ValueError, match="0 to 255"):
        average_hash(image)


@given(pixels(8, 8, high=200), st.integers(1, 55))
def test_the_average_hash_ignores_a_change_of_brightness(image: list[list[int]], by: int) -> None:
    assert average_hash(shifted(image, by)) == average_hash(image)


@given(pixels(9, 8, high=200), st.integers(1, 55))
def test_the_difference_hash_ignores_a_change_of_brightness(
    image: list[list[int]], by: int
) -> None:
    assert difference_hash(shifted(image, by)) == difference_hash(image)


@given(pixels(32, 32, high=200).filter(lambda image: any(map(any, image))), st.integers(1, 55))
def test_the_perceptual_hash_ignores_a_change_of_brightness(
    image: list[list[int]], by: int
) -> None:
    # Brightness moves only the zero-frequency coefficient, which stays above the median
    # once the image is not black all over.
    assert perceptual_hash(shifted(image, by)) == perceptual_hash(image)


def test_a_negative_flips_almost_every_perceptual_bit() -> None:
    image = [[(x * 7 + y * 13) % 256 for x in range(32)] for y in range(32)]
    negative = [[255 - value for value in row] for row in image]
    assert hamming(perceptual_hash(image), perceptual_hash(negative)) > 48


@given(st.integers(0, 2**64 - 1), st.integers(0, 2**64 - 1))
def test_hamming_distance_is_a_distance(a: int, b: int) -> None:
    assert hamming(a, a) == 0
    assert hamming(a, b) == hamming(b, a)
    assert 0 <= hamming(a, b) <= 64


@given(st.integers(0, 2**64 - 1))
def test_hex_round_trips(value: int) -> None:
    assert from_hex(to_hex(value)) == value
    assert len(to_hex(value)) == 16


@pytest.mark.parametrize("text", ["", "123", "ABCDEF0123456789", "g000000000000000", "0" * 17])
def test_hex_from_outside_is_checked(text: str) -> None:
    with pytest.raises(InvalidInputError, match="16-digit lowercase hex"):
        from_hex(text)


@pytest.mark.parametrize("value", [-1, 2**64])
def test_only_64_bit_values_are_hashes(value: int) -> None:
    with pytest.raises(ValueError, match="64-bit"):
        to_hex(value)


def test_changed_blocks_counts_blocks_that_differ_clearly() -> None:
    a = grid(32, 16, 200)
    assert changed_blocks(a, a) == 0.0
    b = [row[:] for row in a]
    for y in range(8):
        for x in range(8):
            b[y][x] = 20  # one block of eight changed completely
    assert changed_blocks(a, b) == pytest.approx(12.5)
    noisy = [[value - 5 for value in row] for row in a]  # recompression-sized drift
    assert changed_blocks(a, noisy) == 0.0


@pytest.mark.parametrize(
    ("a", "b", "message"),
    [
        (grid(16, 16), grid(16, 8), "same size"),
        (grid(16, 16), grid(8, 16), "same size"),
        (grid(4, 4), grid(4, 4), "at least 8 pixels"),
    ],
)
def test_changed_blocks_needs_two_images_of_one_usable_size(
    a: list[list[int]], b: list[list[int]], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        changed_blocks(a, b)
