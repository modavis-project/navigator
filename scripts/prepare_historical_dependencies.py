#!/usr/bin/env python3
"""Prepare dated CShapes dependencies with the official GW attributes."""

import argparse
from collections import defaultdict
from datetime import date
import gzip
import hashlib
import json
import lzma
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from shapely import make_valid, normalize, orient_polygons, set_precision, to_wkb, union_all
from shapely.geometry import mapping, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from navigator_app.historical_dependencies import (  # noqa: E402
    ATTRIBUTES_SHA256, ATTRIBUTES_URL, CREDIT, FIRST_YEAR, LAST_YEAR, SOURCE_SHA256, SOURCE_URL, STATUSES, VERSION,
)
from navigator_app.historical_geography import BOUNDARY_MAX_GZIP, BOUNDARY_MAX_JSON  # noqa: E402


ATTRIBUTE_MEMBER = "cshapes/inst/extdata/cshapes_2_gw.topojson.xz"


def verified_path(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"Source bytes differ from the accepted edition: {path.name}")
    return path


def polygonal(geometry):
    geometry = make_valid(geometry) if not geometry.is_valid else geometry
    if geometry.geom_type == "GeometryCollection":
        geometry = union_all([item for item in geometry.geoms if item.geom_type in {"Polygon", "MultiPolygon"}])
    if geometry.is_empty or geometry.geom_type not in {"Polygon", "MultiPolygon"}:
        raise ValueError("Missing polygonal CShapes boundary")
    return orient_polygons(normalize(geometry))


def _period(fields, prefix):
    return date(fields[prefix + "year"], fields[prefix + "month"], fields[prefix + "day"]).isoformat()


def _source_records(geometry_path, attributes_path):
    with tarfile.open(verified_path(attributes_path, ATTRIBUTES_SHA256)) as archive:
        member = archive.extractfile(ATTRIBUTE_MEMBER)
        document = json.loads(lzma.decompress(member.read()))
    records = [row["properties"] for row in document["objects"]["cshapes_2_gw"]["geometries"]]
    indexed = {(row["gwcode"], row["start"], row["end"]): row for row in records}
    if len(indexed) != len(records):
        raise ValueError("Duplicate CShapes source country-period")
    authorities = defaultdict(list)
    for row in records:
        if row["status"] == "independent":
            authorities[str(row["gwcode"])].append(row)
    geometries = json.loads(verified_path(geometry_path, SOURCE_SHA256).read_bytes())["features"]
    for item in geometries:
        data = item["properties"]
        key = (data["gwcode"], _period(data, "gws"), _period(data, "gwe"))
        row = indexed.pop(key)
        if row["country_name"] != data["cntry_name"]:
            raise ValueError("Official CShapes sources disagree on a country period")
        if row["status"] in STATUSES:
            geometry = polygonal(shape(item["geometry"]))
            simplified = geometry.simplify(.075, preserve_topology=True)
            outlined = set_precision(simplified, .0001)
            if outlined.is_empty:
                outlined = simplified
            outline = polygonal(outlined)
            point = max(getattr(outline, "geoms", [outline]), key=lambda poly: poly.area).representative_point()
            properties = {
                "id": f"gw-{row['gwcode']}-{row['fid']}", "name": row["country_name"],
                "kind": "dependency", "level": "dependency", "sourceStatus": row["status"],
                "sourceCode": str(row["gwcode"]), "sourceRow": str(row["fid"]), "sourceLayer": "cshapes_2_gw",
                "validFrom": row["start"], "validTo": row["end"],
                "authorityCode": row["owner"], "boundaryDefined": row["b_def"] == 1,
            }
            yield properties, geometry, mapping(outline), mapping(set_precision(point, .0001)), authorities[row["owner"]]
    if indexed:
        raise ValueError("CShapes geometry is missing a source country-period")


def _authority_label(authorities, snapshot):
    active = {row["country_name"] for row in authorities if row["start"] <= snapshot <= row["end"]}
    return next(iter(active)) if len(active) == 1 else None


def _write(archive, member, payload, compressed=False):
    archive.writestr(ZipInfo(f"{VERSION}/{member}"), payload, compress_type=ZIP_DEFLATED if compressed else None)


def prepare(geometry, attributes, output):
    if output.exists():
        raise FileExistsError(output)
    records = sorted(_source_records(geometry, attributes), key=lambda row: row[0]["id"])
    with TemporaryDirectory(prefix="cshapes-dependencies-", dir=output.parent) as temp:
        candidate = Path(temp, output.name)
        with ZipFile(candidate, "w") as archive:
            for props, polygon, *_ in records:
                _write(archive, f"analysis/{props['id']}.wkb", to_wkb(polygon, byte_order=1), compressed=True)
            years = {}
            for year in range(FIRST_YEAR, LAST_YEAR + 1):
                snapshot = f"{year}-01-01"
                features = []
                for props, _, outline, label, authorities in records:
                    if not props["validFrom"] <= snapshot <= props["validTo"]:
                        continue
                    name = _authority_label(authorities, snapshot)
                    properties = {**props, **({"authorityName": name} if name else {})}
                    for coordinates in (outline, label):
                        features.append({"type": "Feature", "geometry": coordinates, "properties": properties})
                if not features:
                    continue
                data = json.dumps({"type": "FeatureCollection", "date": snapshot, "version": VERSION,
                                   "credit": CREDIT, "features": features}, ensure_ascii=False,
                                  separators=(",", ":"), allow_nan=False).encode()
                compressed = gzip.compress(data, compresslevel=8, mtime=0)
                if len(data) > BOUNDARY_MAX_JSON or len(compressed) > BOUNDARY_MAX_GZIP:
                    raise ValueError(f"Dependency geometry for {year} exceeds its delivery budget")
                _write(archive, f"{year}.geojson.gz", compressed)
                years[str(year)] = {"territories": len(features) // 2, "gzipBytes": len(compressed)}
            metadata = {
                "version": VERSION, "credit": CREDIT, "sourceUrl": SOURCE_URL, "sourceSha256": SOURCE_SHA256,
                "attributesUrl": ATTRIBUTES_URL, "attributesSha256": ATTRIBUTES_SHA256,
                "attributeMember": ATTRIBUTE_MEMBER, "stateCoding": "Gleditsch and Ward", "coverage": years,
                "changes": "Joined official geometry and source attributes on GW code and exact country-period. "
                           "Kept documented dependent territories, simplified display polygons and added label points. "
                           "Preserved source-resolution polygons separately for public spatial interpretation.",
            }
            _write(archive, "source.json", json.dumps(metadata, ensure_ascii=False).encode())
        candidate.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geometry", type=Path)
    parser.add_argument("attributes", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare(args.geometry, args.attributes, args.output)
