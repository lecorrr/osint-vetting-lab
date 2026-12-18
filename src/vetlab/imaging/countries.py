"""Country outlines and names for placing a GPS position.

countries.json.gz is built by scripts/build_countries.py from Natural Earth's 1:50m
admin-0 countries (public domain, through the world-atlas package) and the country names
of the i18n-iso-countries package. Crimea is shown as part of Ukraine.
"""

import gzip
import json
from functools import cache
from importlib.resources import files

from vetlab.core.geo import CountryIndex, Polygon
from vetlab.errors import ConfigError

DATA_FILE = "countries.json.gz"


@cache
def country_index() -> CountryIndex:
    try:
        raw = files("vetlab.imaging").joinpath(DATA_FILE).read_bytes()
        document = json.loads(gzip.decompress(raw))
        outlines: dict[str, list[Polygon]] = document["countries"]
        names = {code: (uk, en) for code, (uk, en) in document["names"].items()}
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ConfigError(f"the country outlines in {DATA_FILE} cannot be read: {error}") from error
    if "UA" not in outlines or not names:
        raise ConfigError(f"{DATA_FILE} has no outline for Ukraine")
    return CountryIndex(outlines, names)
