"""Rebuild src/data/world.json and its provenance record from Natural Earth. Standard library only."""

import hashlib
import json
import urllib.request
from pathlib import Path

TAG = "v5.1.2"
BASE = f"https://raw.githubusercontent.com/nvkelso/natural-earth-vector/{TAG}"
LICENSE_URL = "https://www.naturalearthdata.com/about/terms-of-use/"
SOURCES = {"countries": "ne_50m_admin_0_countries", "lakes": "ne_50m_lakes"}
DATA = Path(__file__).resolve().parent.parent / "src" / "mapdata"


def fetch(path: str) -> bytes:
    with urllib.request.urlopen(f"{BASE}/{path}", timeout=60) as response:
        return response.read()


def rings(geometry: dict) -> list:
    polygons = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    out = []
    for polygon in polygons:
        ring = []
        for lon, lat in polygon[0]:
            point = [round(lon, 2), round(lat, 2)]
            if not ring or point != ring[-1]:
                ring.append(point)
        if len(ring) > 3:
            out.append(ring)
    return out


def main() -> None:
    raw = {key: fetch(f"geojson/{name}.geojson") for key, name in SOURCES.items()}
    countries = [
        {"name": f["properties"]["NAME"], "rings": rings(f["geometry"])}
        for f in json.loads(raw["countries"])["features"]
    ]
    lakes = [
        ring
        for f in json.loads(raw["lakes"])["features"]
        if f["properties"]["scalerank"] <= 2
        for ring in rings(f["geometry"])
    ]
    DATA.mkdir(parents=True, exist_ok=True)
    world = json.dumps({"countries": countries, "lakes": lakes}, separators=(",", ":"), ensure_ascii=False).encode()
    (DATA / "world.json").write_bytes(world)
    receipt = (
        f"Natural Earth {TAG}, LICENSE.md from the source repository:\n\n{fetch('LICENSE.md').decode()}\n"
        f"Terms of use ({LICENSE_URL}), read 2026-12-22:\n"
        '"All versions of Natural Earth raster + vector map data found on this website are in the public domain. '
        'You may use the maps in any manner, including modifying the content and design, electronic dissemination, '
        'and offset printing."\n"No permission is needed to use Natural Earth. Crediting the authors is unnecessary."\n'
    )
    (DATA / "world.license.txt").write_text(receipt, encoding="utf-8")
    # Columns of the asset_provenance table; verification is left to the pipeline.
    record = {
        "source_type": "cc0_verified",
        "title": f"Natural Earth 1:50m countries and lakes ({TAG}), simplified",
        "object_key": "packages/remotion/src/mapdata/world.json",
        "sha256": hashlib.sha256(world).hexdigest(),
        "license_url": LICENSE_URL,
        "receipt_object_key": "packages/remotion/src/mapdata/world.license.txt",
        "attribution_text": "Made with Natural Earth.",
        "status": "pending",
        "source_files": [
            {"url": f"{BASE}/geojson/{name}.geojson", "sha256": hashlib.sha256(raw[key]).hexdigest()}
            for key, name in SOURCES.items()
        ],
    }
    (DATA / "world.provenance.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
