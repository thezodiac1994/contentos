"""Where places are, from Natural Earth (public domain) kept in the repository. Never from a model.

Rebuild the data with `python -m contentos.pipeline.gazetteer DIR`, where DIR holds the two GeoJSON files
named in SOURCES.
"""
from __future__ import annotations

import hashlib
import json
import sys
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).with_name("gazetteer_data")
PLACES = DATA / "places.json"
PROVENANCE = DATA / "places.provenance.json"
TAG = "v5.1.2"
SOURCES = ("ne_10m_populated_places_simple.geojson", "ne_10m_geography_regions_points.geojson")
# A bare name shared by several places means the largest only when it dwarfs the rest.
DOMINANCE = 10


@dataclass(frozen=True)
class Place:
    name: str
    country: str
    region: str
    lon: float
    lat: float
    population: int

    @property
    def at(self) -> list[float]:
        return [self.lon, self.lat]

    def describe(self) -> str:
        return ", ".join(p for p in (self.name, self.region, self.country) if p)


class UnknownPlace(ValueError):
    pass


def _fold(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return " ".join(plain.casefold().replace("’", "'").split()) or text.casefold()


class Gazetteer:
    def __init__(self, places: list[Place]):
        self.by_name: dict[str, list[Place]] = {}
        for p in places:
            self.by_name.setdefault(_fold(p.name), []).append(p)

    def find(self, query: str) -> Place:
        """"Town, Country" or "Town, Region, Country".

        The country is always required: the gazetteer is small, and a bare name would silently land on
        the only Oban it knows, which is in New Zealand.
        """
        name, *qualifiers = [part.strip() for part in query.split(",")]
        found = self.by_name.get(_fold(name), [])
        if found and not qualifiers:
            options = "; ".join(p.describe() for p in sorted(found, key=lambda p: -p.population)[:4])
            raise UnknownPlace(f"'{query}' needs its country or region: {options}")
        for q in map(_fold, qualifiers):
            found = [p for p in found if q in (_fold(p.country), _fold(p.region))]
        if not found:
            raise UnknownPlace(f"'{query}' is not in the gazetteer; use a place that is, or drop the map")
        ranked = sorted(found, key=lambda p: -p.population)
        if len(ranked) > 1 and ranked[0].population < DOMINANCE * max(1, ranked[1].population):
            options = "; ".join(p.describe() for p in ranked[:4])
            raise UnknownPlace(f"'{query}' could be any of: {options}. Name it as 'Town, Region or Country'")
        return ranked[0]

    def has_point(self, name: str, at: list[float]) -> bool:
        return any(p.at == at for p in self.by_name.get(_fold(name), []))

    def has_coordinates(self, at: list[float]) -> bool:
        return tuple(at) in self._points

    @property
    def _points(self) -> set[tuple[float, float]]:
        if not hasattr(self, "_cache"):
            self._cache = {(p.lon, p.lat) for found in self.by_name.values() for p in found}
        return self._cache


def record() -> dict:
    """The ledger columns for the data file, verified only if it is the file the record describes."""
    data = json.loads(PROVENANCE.read_text(encoding="utf-8"))
    intact = hashlib.sha256(PLACES.read_bytes()).hexdigest() == data["sha256"]
    data.pop("source_files", None)
    data["status"] = "verified" if intact else "pending"
    return data


@lru_cache(maxsize=1)
def natural_earth() -> Gazetteer:
    if record()["status"] != "verified":
        raise RuntimeError("the gazetteer file does not match its provenance record")
    return Gazetteer([Place(*row) for row in json.loads(PLACES.read_text(encoding="utf-8"))["places"]])


def build(source_dir: Path) -> None:
    rows = []
    towns, features = (json.loads((source_dir / n).read_text(encoding="utf-8"))["features"] for n in SOURCES)
    for f in towns:
        p = f["properties"]
        rows.append([p["name"], p.get("adm0name") or "", p.get("adm1name") or "", round(p["longitude"], 4),
                     round(p["latitude"], 4), max(0, int(p.get("pop_max") or 0))])
    for f in features:
        p = f["properties"]
        if p.get("name"):
            rows.append([p["name"], "", p.get("region") or "", round(p["long_x"], 4), round(p["lat_y"], 4), 0])
    DATA.mkdir(exist_ok=True)
    body = json.dumps({"columns": ["name", "country", "region", "lon", "lat", "population"],
                       "places": sorted(rows)}, ensure_ascii=False, separators=(",", ":"))
    PLACES.write_text(body.replace("],[", "],\n["), encoding="utf-8")
    PROVENANCE.write_text(json.dumps({
        "source_type": "cc0_verified",
        "title": f"Natural Earth 1:10m populated places and geography points ({TAG}), reduced",
        "object_key": PLACES.relative_to(Path(__file__).resolve().parents[3]).as_posix(),
        "sha256": hashlib.sha256(PLACES.read_bytes()).hexdigest(),
        "license_url": "https://www.naturalearthdata.com/about/terms-of-use/",
        "receipt_object_key": "packages/remotion/src/mapdata/world.license.txt",
        "attribution_text": "Made with Natural Earth.",
        "source_files": [
            {"url": f"https://raw.githubusercontent.com/nvkelso/natural-earth-vector/{TAG}/geojson/{n}",
             "sha256": hashlib.sha256((source_dir / n).read_bytes()).hexdigest()} for n in SOURCES],
    }, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    build(Path(sys.argv[1]))
