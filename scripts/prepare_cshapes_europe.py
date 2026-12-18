#!/usr/bin/env python3
"""Prepare dated CShapes-Europe outlines from the pinned ETH Zurich edition."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

from shapely import make_valid, orient_polygons, set_precision
from shapely.geometry import MultiPolygon, Polygon, mapping, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from navigator_app.historical_europe_states import (  # noqa: E402
    CREDIT, FIRST_YEAR, LAST_YEAR, SOURCE_SHA256, SOURCE_URL, VERSION,
)
from navigator_app.historical_geography import BOUNDARY_MAX_GZIP, BOUNDARY_MAX_JSON  # noqa: E402


def polygons(geometry):
    if isinstance(geometry, Polygon):
        return [] if geometry.is_empty else [geometry]
    if hasattr(geometry, "geoms"):
        return [part for item in geometry.geoms for part in polygons(item)]
    return []


def source_features(path):
    contents = path.read_bytes()
    if hashlib.sha256(contents).hexdigest() != SOURCE_SHA256:
        raise ValueError("CShapes-Europe download differs from the verified October 2026 file")
    for row in json.loads(contents)["features"]:
        fields = row["properties"]
        begin, end = fields["From"], fields["To"]
        if begin > LAST_YEAR or end < FIRST_YEAR:
            continue
        original = make_valid(shape(row["geometry"]))
        simplified = set_precision(original.simplify(0.06, preserve_topology=True), 0.0001)
        parts = polygons(simplified) or polygons(original)
        if not parts:
            raise ValueError(f"No polygon for source record {fields['Id']} ({begin}–{end})")
        geometry = orient_polygons(parts[0] if len(parts) == 1 else MultiPolygon(parts))
        if not geometry.is_valid:
            raise ValueError(f"Invalid prepared polygon for source record {fields['Id']}")
        properties = {
            "id": f"state-{fields['Id']}-{begin}-{end}",
            "sourceCode": str(fields["Id"]),
            "name": fields["Name"],
            "kind": "state" if fields["Status"] == "independent" else "dependency",
            "level": "state",
            "sourceStatus": fields["Status"],
        }
        label = max(parts, key=lambda part: part.area).representative_point()
        yield begin, end, properties, mapping(geometry), mapping(set_precision(label, 0.0001))


def archive_entry(archive, name, data):
    archive.writestr(ZipInfo(f"{VERSION}/{name}", (1980, 1, 1, 0, 0, 0)), data)


def prepare(source, target):
    if target.exists():
        raise FileExistsError(target)
    rows = sorted(source_features(source), key=lambda row: row[2]["id"])
    inventories = {}
    with TemporaryDirectory(prefix="navigator-cshapes-", dir=target.parent) as temp:
        candidate = Path(temp, target.name)
        with ZipFile(candidate, "w") as archive:
            for year in range(FIRST_YEAR, LAST_YEAR + 1):
                features = [
                    {"type": "Feature", "geometry": geometry, "properties": properties}
                    for start, end, properties, outline, label in rows if start <= year <= end
                    for geometry in (outline, label)
                ]
                identifiers = {feature["properties"]["id"] for feature in features}
                if not features or len(identifiers) * 2 != len(features):
                    raise ValueError(f"Missing or ambiguous source records for {year}")
                payload = {"type": "FeatureCollection", "date": str(year), "version": VERSION,
                           "credit": CREDIT, "features": features}
                data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
                compressed = gzip.compress(data, compresslevel=8, mtime=0)
                if len(data) > BOUNDARY_MAX_JSON or len(compressed) > BOUNDARY_MAX_GZIP:
                    raise ValueError(f"Geometry for {year} exceeds its delivery budget")
                archive_entry(archive, f"{year}.geojson.gz", compressed)
                inventories[str(year)] = {"features": len(features), "gzipBytes": len(compressed)}
            archive_entry(archive, "source.json", json.dumps({
                "version": VERSION, "sourceUrl": SOURCE_URL, "sourceSha256": SOURCE_SHA256, "credit": CREDIT,
                "changes": "Selected source features by inclusive year, simplified outlines and added label points.",
                "coverage": inventories,
            }, indent=2, ensure_ascii=False).encode())
        candidate.rename(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    arguments = parser.parse_args()
    prepare(arguments.source, arguments.output)
