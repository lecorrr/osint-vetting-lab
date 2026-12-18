"""Build src/vetlab/imaging/countries.json.gz from world-atlas's countries-50m.json.

world-atlas (ISC licence, Mike Bostock) is Natural Earth's 1:50m admin-0 countries
(public domain) as TopoJSON. This decodes it to plain rings, keyed by ISO 3166-1 alpha-2,
with coordinates rounded to 0.001 degrees (about 100 m), which is finer than the source.

    npm pack world-atlas@2.0.2 i18n-iso-countries@7.14.0
    python scripts/build_countries.py world-atlas/countries-50m.json i18n-iso-countries/

The second argument is the unpacked i18n-iso-countries package (MIT licence, widdix GmbH):
its codes.json maps the numeric codes world-atlas uses to alpha-2, and its langs/ give the
Ukrainian and English country names.

Natural Earth's default shows Crimea as Russia, the situation on the ground. This file
shows it as Ukraine, the internationally recognised border (UN General Assembly resolution
68/262), as Natural Earth's own Ukrainian point-of-view files do. Otherwise a photo taken
in Sevastopol in 2012 would be reported as taken in Russia.
"""

import gzip
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "src/vetlab/imaging/countries.json.gz"


def decode_arcs(topology: dict) -> list[list[tuple[float, float]]]:
    (sx, sy), (tx, ty) = topology["transform"]["scale"], topology["transform"]["translate"]
    arcs = []
    for arc in topology["arcs"]:
        x = y = 0
        points = []
        for dx, dy in arc:
            x += dx
            y += dy
            points.append((round(x * sx + tx, 3), round(y * sy + ty, 3)))
        arcs.append(points)
    return arcs


def ring(indices: list[int], arcs: list[list[tuple[float, float]]]) -> list[list[float]]:
    points: list[tuple[float, float]] = []
    for index in indices:
        arc = arcs[index] if index >= 0 else list(reversed(arcs[~index]))
        points.extend(arc if not points else arc[1:])
    return [[x, y] for x, y in points]


# Where the package's first name is the formal one, the name people use instead.
NAMES_EN = {
    "RU": "Russia",
    "IR": "Iran",
    "MD": "Moldova",
    "KR": "South Korea",
    "SY": "Syria",
    "VE": "Venezuela",
    "BO": "Bolivia",
    "TZ": "Tanzania",
    "LA": "Laos",
    "VN": "Vietnam",
    "CN": "China",
    "US": "United States",
    "GB": "United Kingdom",
    "TR": "Türkiye",
}
NAMES_UK = {"KP": "КНДР", "GB": "Велика Британія"}
CRIMEA = (32.0, 44.0, 37.0, 46.5)  # lon/lat box holding the peninsula and nothing else


def within(polygon: list[list[list[float]]], box: tuple[float, float, float, float]) -> bool:
    xs = [x for ring in polygon for x, _ in ring]
    ys = [y for ring in polygon for _, y in ring]
    return box[0] <= min(xs) and max(xs) <= box[2] and box[1] <= min(ys) and max(ys) <= box[3]


def names(package: Path, language: str, overrides: dict[str, str]) -> dict[str, str]:
    found = json.loads((package / "langs" / f"{language}.json").read_text())["countries"]
    first = {code: name if isinstance(name, str) else name[0] for code, name in found.items()}
    return first | overrides


def main(topojson: str, package_dir: str) -> None:
    topology = json.loads(Path(topojson).read_text())
    package = Path(package_dir)
    codes = json.loads((package / "codes.json").read_text())
    alpha2 = {numeric: a2 for a2, _a3, numeric, _sub in codes}
    arcs = decode_arcs(topology)
    countries: dict[str, list[list[list[list[float]]]]] = {}
    for geometry in topology["objects"]["countries"]["geometries"]:
        code = alpha2.get(str(geometry.get("id", "")))
        if code is None or geometry["type"] not in ("Polygon", "MultiPolygon"):
            print("skipped", geometry.get("id"), geometry.get("properties", {}).get("name"))
            continue
        polygons = geometry["arcs"] if geometry["type"] == "MultiPolygon" else [geometry["arcs"]]
        countries.setdefault(code, []).extend(
            [ring(r, arcs) for r in polygon] for polygon in polygons
        )
    names_uk, names_en = names(package, "uk", NAMES_UK), names(package, "en", NAMES_EN)
    crimea = [p for p in countries["RU"] if within(p, CRIMEA)]
    if len(crimea) != 1:
        raise SystemExit(f"expected one Crimean polygon in RU, found {len(crimea)}")
    countries["RU"] = [p for p in countries["RU"] if p not in crimea]
    countries["UA"].extend(crimea)
    document = {
        "source": "Natural Earth 1:50m admin-0 countries (public domain) via world-atlas 2.0.2; "
        "Crimea as Ukraine",
        "countries": countries,
        "names": {
            code: [names_uk[code], names_en[code]] for code in sorted(set(names_uk) & set(names_en))
        },
    }
    OUT.write_bytes(gzip.compress(json.dumps(document, separators=(",", ":")).encode(), 9, mtime=0))
    print(f"{len(countries)} countries, {OUT.stat().st_size} bytes")


if __name__ == "__main__":
    main(*sys.argv[1:])
