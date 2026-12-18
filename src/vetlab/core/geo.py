"""Which country a point lies in, from country outlines.

The outlines are given as polygons of [longitude, latitude] rings, the outer ring first and
holes after it. A point is inside a polygon when a ray from it crosses the rings an odd
number of times, which handles holes without telling them apart. Each polygon's bounding
box is checked first, so a lookup tests only a handful of outlines.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from vetlab.errors import InvalidInputError

type Ring = Sequence[Sequence[float]]
type Polygon = Sequence[Ring]

KM_PER_DEGREE = 111.32
NEAR_KM = 5.0  # about the error of 1:50m outlines at a border or a coast
_COMPASS = ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1))


@dataclass(frozen=True)
class Coordinates:
    lat: float
    lon: float

    def __post_init__(self) -> None:
        if not (math.isfinite(self.lat) and math.isfinite(self.lon)):
            raise InvalidInputError("coordinates must be finite numbers")
        if not (-90 <= self.lat <= 90 and -180 <= self.lon <= 180):
            raise InvalidInputError(f"{self.lat}, {self.lon} is not a place on Earth")

    def text(self) -> str:
        return f"{self.lat:.5f}, {self.lon:.5f}"

    def moved(self, north_km: float, east_km: float) -> "Coordinates":
        """A point the given distance away, close enough for a few kilometres."""
        lat = max(-90.0, min(90.0, self.lat + north_km / KM_PER_DEGREE))
        scale = KM_PER_DEGREE * max(math.cos(math.radians(lat)), 1e-6)
        lon = (self.lon + east_km / scale + 180) % 360 - 180
        return Coordinates(lat, lon)


def in_polygon(point: Coordinates, polygon: Polygon) -> bool:
    inside = False
    x, y = point.lon, point.lat
    for ring in polygon:
        previous = ring[-1]
        for current in ring:
            (x1, y1), (x2, y2) = current, previous
            if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
                inside = not inside
            previous = current
    return inside


@dataclass(frozen=True)
class Place:
    country: str | None
    nearby: frozenset[str]  # other countries within NEAR_KM
    on_coast: bool = False  # the outline put the point just offshore; country is the land's


@dataclass(frozen=True)
class _Outline:
    country: str
    polygon: Polygon
    west: float
    south: float
    east: float
    north: float

    def holds(self, point: Coordinates) -> bool:
        return (
            self.west <= point.lon <= self.east
            and self.south <= point.lat <= self.north
            and in_polygon(point, self.polygon)
        )


class CountryIndex:
    def __init__(
        self,
        outlines: Mapping[str, Sequence[Polygon]],
        names: Mapping[str, tuple[str, str]],
    ) -> None:
        self._outlines = [
            _Outline(code, polygon, *_box(polygon))
            for code, polygons in outlines.items()
            for polygon in polygons
            if polygon and polygon[0]
        ]
        self._names = dict(names)

    def country_at(self, point: Coordinates) -> str | None:
        """ISO 3166-1 alpha-2 code, or None at sea and where outlines leave a gap."""
        return next((o.country for o in self._outlines if o.holds(point)), None)

    def locate(self, point: Coordinates, km: float = NEAR_KM) -> Place:
        """The country a point lies in and the other countries within about `km`. A point
        on the coast can fall just outside a generalised outline; when exactly one country
        is that close, it is taken as the point's country."""
        country = self.country_at(point)
        near = self.countries_near(point, km)
        if country is None and len(near) == 1:
            return Place(next(iter(near)), frozenset(), on_coast=True)
        return Place(country, near - {country} if country else near)

    def countries_near(self, point: Coordinates, km: float) -> frozenset[str]:
        """Countries found about `km` away in any of 8 directions, the point's own included.
        Outlines are generalised, so near a border the country found may be the wrong one."""
        diagonal = km / math.sqrt(2)
        found = set()
        for north, east in _COMPASS:
            step = diagonal if north and east else km
            country = self.country_at(point.moved(north * step, east * step))
            if country is not None:
                found.add(country)
        return frozenset(found)

    def name(self, code: str) -> tuple[str, str]:
        """The country's name in Ukrainian and English; the code itself if unknown."""
        return self._names.get(code, (code, code))


def _box(polygon: Polygon) -> tuple[float, float, float, float]:
    outer = polygon[0]
    lons = [point[0] for point in outer]
    lats = [point[1] for point in outer]
    return min(lons), min(lats), max(lons), max(lats)
