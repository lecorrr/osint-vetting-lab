import gzip
import json
import math

import pytest

from vetlab.core.geo import Coordinates, CountryIndex, Place, in_polygon
from vetlab.errors import ConfigError, InvalidInputError
from vetlab.imaging.countries import country_index

SQUARE = [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0], [0.0, 0.0]]
HOLE = [[4.0, 4.0], [6.0, 4.0], [6.0, 6.0], [4.0, 6.0], [4.0, 4.0]]


@pytest.mark.parametrize(
    ("lat", "lon"),
    [(math.nan, 0.0), (0.0, math.inf), (90.5, 0.0), (-91.0, 0.0), (0.0, 180.1), (0.0, -181.0)],
)
def test_coordinates_must_be_a_place_on_earth(lat: float, lon: float) -> None:
    with pytest.raises(InvalidInputError):
        Coordinates(lat, lon)


def test_coordinates_move_by_kilometres_and_wrap_at_the_date_line() -> None:
    start = Coordinates(50.0, 179.99)
    moved = start.moved(north_km=11.132, east_km=10)
    assert moved.lat == pytest.approx(50.1)
    assert -180 < moved.lon < -179.8
    assert Coordinates(89.99, 0).moved(50, 0).lat == 90
    assert Coordinates(50.12345, 36.5).text() == "50.12345, 36.50000"


def test_a_hole_is_outside_its_polygon() -> None:
    polygon = [SQUARE, HOLE]
    assert in_polygon(Coordinates(2, 2), polygon)
    assert not in_polygon(Coordinates(5, 5), polygon)
    assert not in_polygon(Coordinates(12, 5), polygon)


def index() -> CountryIndex:
    """Two countries that touch at longitude 10, with a sea to the east of the second."""
    west = [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0], [0.0, 0.0]]
    east = [[10.0, 0.0], [20.0, 0.0], [20.0, 10.0], [10.0, 10.0], [10.0, 0.0]]
    return CountryIndex({"AA": [[west]], "BB": [[east]], "ZZ": [[]]}, {"AA": ("Аа", "Aa")})


def test_points_are_placed_in_their_country() -> None:
    countries = index()
    assert countries.country_at(Coordinates(5, 5)) == "AA"
    assert countries.country_at(Coordinates(5, 15)) == "BB"
    assert countries.country_at(Coordinates(5, 25)) is None
    assert countries.name("AA") == ("Аа", "Aa")
    assert countries.name("BB") == ("BB", "BB")


@pytest.mark.parametrize(
    ("lat", "lon", "place"),
    [
        (5, 5, Place("AA", frozenset())),
        (5, 9.98, Place("AA", frozenset({"BB"}))),  # two kilometres from the border
        (5, 20.02, Place("BB", frozenset(), on_coast=True)),  # just offshore
        (5, 40, Place(None, frozenset())),  # open sea
    ],
)
def test_a_place_says_which_countries_are_close(lat: float, lon: float, place: Place) -> None:
    assert index().locate(Coordinates(lat, lon)) == place


@pytest.mark.parametrize(
    ("lat", "lon", "country"),
    [
        (50.4501, 30.5234, "UA"),  # Kyiv
        (49.9935, 36.2304, "UA"),  # Kharkiv
        (44.9521, 34.1024, "UA"),  # Simferopol: Crimea is Ukraine
        (50.5958, 36.5873, "RU"),  # Belgorod
        (53.9006, 27.5590, "BY"),  # Minsk
        (51.5072, -0.1276, "GB"),  # London
        (43.0, 34.0, None),  # the Black Sea
    ],
)
def test_the_bundled_outlines_place_known_cities(
    lat: float, lon: float, country: str | None
) -> None:
    assert country_index().country_at(Coordinates(lat, lon)) == country


def test_the_bundled_names_are_in_both_languages() -> None:
    assert country_index().name("UA") == ("Україна", "Ukraine")
    assert country_index().name("RU") == ("Росія", "Russia")
    coast = country_index().locate(Coordinates(46.45, 30.77))  # Odesa's beach
    assert coast == Place("UA", frozenset(), on_coast=True)


class _Packaged:
    def __init__(self, data: bytes) -> None:
        self.data = data

    def joinpath(self, name: str) -> "_Packaged":
        return self

    def read_bytes(self) -> bytes:
        return self.data


@pytest.mark.parametrize(
    ("document", "message"),
    [
        (b"not gzip", "cannot be read"),
        (gzip.compress(b"{}"), "cannot be read"),
        (gzip.compress(json.dumps({"countries": {}, "names": {}}).encode()), "no outline for"),
    ],
)
def test_a_damaged_outline_file_is_a_config_error(
    monkeypatch: pytest.MonkeyPatch, document: bytes, message: str
) -> None:
    monkeypatch.setattr("vetlab.imaging.countries.files", lambda package: _Packaged(document))
    with pytest.raises(ConfigError, match=message):
        country_index.__wrapped__()
