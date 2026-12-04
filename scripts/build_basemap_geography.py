"""Prepare the public-domain Natural Earth reference layers used by Navigator."""

import argparse
import json
import subprocess
import tempfile
import unicodedata
from pathlib import Path


RECOGNIZED_BOUNDARIES = {
    1746708787: ("Admin-1 boundary", "administrative"),
    1746708837: ("International boundary (verify)", "international"),
}


def rounded_coordinates(value):
    if isinstance(value, list):
        return [rounded_coordinates(item) for item in value]
    return round(value, 4) or 0


def feature(geometry, **properties):
    return {
        "type": "Feature",
        "properties": properties,
        "geometry": {
            "type": geometry["type"],
            "coordinates": rounded_coordinates(geometry["coordinates"]),
        },
    }


def render_geography(source):
    def read(name):
        return json.loads((source / f"ne_{name}.geojson").read_bytes())["features"]

    geographic_features = []
    for kind in ("land", "lakes"):
        geographic_features.extend(
            feature(item["geometry"], kind=kind) for item in read(f"50m_{kind}")
        )

    for item in read("50m_admin_0_boundary_lines_land"):
        boundary_kind = item["properties"]["FEATURECLA"]
        kind = "border" if boundary_kind.startswith("International boundary") else "disputed-border"
        geographic_features.append(feature(item["geometry"], kind=kind))

    for item in read("50m_admin_0_countries"):
        props = item["properties"]
        longitude, latitude = props["LABEL_X"], props["LABEL_Y"]
        if not (-180 <= longitude <= 180 and -90 <= latitude <= 90):
            continue
        geographic_features.append(feature(
            {"type": "Point", "coordinates": [longitude, latitude]},
            kind="country",
            name=props["NAME_EN"] or props["NAME"],
            minzoom=props["MIN_LABEL"],
            maxzoom=props["MAX_LABEL"],
        ))

    for item in read("10m_populated_places_simple"):
        props = item["properties"]
        name = props["name"] or props["nameascii"]
        if not name or props["pop_max"] <= 0:
            continue
        geographic_features.append(feature(
            item["geometry"],
            kind="city",
            name=unicodedata.normalize("NFC", name),
            minzoom=props["min_zoom"],
            population=props["pop_max"],
        ))

    return {"type": "FeatureCollection", "features": geographic_features}


def render_recognized_boundaries(source):
    dataset = json.loads((source / "ne_10m_admin_0_boundary_lines_land.geojson").read_bytes())
    available = {item["properties"].get("ne_id", item["properties"].get("NE_ID")): item
                 for item in dataset["features"]}
    features = []
    for identifier, (classification, kind) in RECOGNIZED_BOUNDARIES.items():
        item = available[identifier]
        if item["properties"]["FCLASS_UA"] != classification:
            raise ValueError(f"Unexpected Natural Earth boundary classification for {identifier}")
        features.append(feature(item["geometry"], kind=kind))
    features.append(feature({"type": "Point", "coordinates": [34.22, 45.31]},
                            kind="region", name="Crimea, Ukraine"))
    return {"type": "FeatureCollection", "features": features}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Natural Earth input directory, or the generated geography GeoJSON with --overview")
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--overview", action="store_true", help="generalize geometry and retain overview labels using ogr2ogr")
    mode.add_argument("--recognized-boundaries", action="store_true", help="prepare corrected administrative linework")
    args = parser.parse_args()
    if args.overview:
        with tempfile.TemporaryDirectory() as temporary:
            simplified = Path(temporary) / "overview.geojson"
            subprocess.run([
                "ogr2ogr", "-f", "GeoJSON", str(simplified), str(args.source),
                "-simplify", "0.08", "-lco", "COORDINATE_PRECISION=3",
                "-where", "kind <> 'city' OR minzoom <= 5",
            ], check=True)
            data = {"type": "FeatureCollection", "features": json.loads(simplified.read_bytes())["features"]}
    elif args.recognized_boundaries:
        data = render_recognized_boundaries(args.source)
    else:
        data = render_geography(args.source)
    args.output.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
