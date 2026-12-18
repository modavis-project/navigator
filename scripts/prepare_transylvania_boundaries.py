#!/usr/bin/env python3
"""Prepare the cited Southern Transylvania snapshots from pinned source files."""

import argparse
from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_STORED, ZipFile, ZipInfo

from shapely import (
    coverage_is_valid, coverage_simplify, make_valid, normalize, orient_polygons, set_precision, union_all,
)
from shapely.geometry import box, mapping, shape


VERSION = "nacu-rohgis-transylvania-v1"
BOUNDS = (23.10, 45.30, 26.10, 46.55)
NACU_BASE = "Southern_Transylvania_administrative_1848"
NACU_FILES = {
    ".cpg": "3ad3031f5503a4404af825262ee8232cc04d4ea6683d42c5dd0a2f2a27ac9824",
    ".dbf": "1a5e7740b8b02504615dee91bf368392f0a79eb849d89e0cf12237fce94c6975",
    ".prj": "a02a27b1d1982c8516d83398e85a3c8b1aef1713c13ef4d84d7bde17430c07c4",
    ".shp": "70f96e8a706ed8b832c0f87d72c8a3a6e686c7155daece1be3c639e6f8bef931",
    ".shx": "94f91b0439e1295c574309e086bdc06d198657b071e4603eef203f884d1e564e",
    "_sources.txt": "b02f3f506c9ab416fbc50a203df6063fc2cfc712e9b0b7dd7dd9cc1818b25ec1",
}
ROHGIS_SHA256 = "c05bd3307e6866428c154a334c2b760b625abf6ae98d7047f04d7e34509d5543"
ROHGIS_REVISION = "b483d8a71371c89de19ed2cbb93bae0cfa293ca6"
ROHGIS_DOWNLOAD = (
    f"https://gitlab.com/m8ro/rohgis/-/raw/{ROHGIS_REVISION}/date_geografice/date_rohgis_v01.gpkg"
)
CREDIT_1848 = {
    "name": "Andrei Nacu · Administrative boundaries in southern Transylvania, c. 1848",
    "url": "https://doi.org/10.7910/DVN/VJUHIC",
    "edition": "Harvard Dataverse 5.1",
    "license": "CC BY-NC-SA 4.0",
    "licenseUrl": "https://creativecommons.org/licenses/by-nc-sa/4.0/",
    "simplified": True,
}
CREDIT_1930 = {
    "name": "Andrei Nacu and Cezar Buterez · RoHGIS 1930",
    "url": "https://rohgis.ro/judete_plasi_1930/",
    "edition": "1.0.0",
    "license": "CC BY 4.0",
    "licenseUrl": "https://creativecommons.org/licenses/by/4.0/",
    "simplified": True,
}
SIMPLIFICATION_DEGREES = 0.0015
COORDINATE_PRECISION = 0.0001
MAX_GZIP = 512 * 1024
MAX_JSON = 4 * 1024 * 1024


def extract_nacu(download, scratch):
    # Dataverse generates ZIP containers on request, with variable member timestamps.
    # Pin every member of V5.1 instead of pinning one generated container.
    with ZipFile(download) as archive:
        expected = {NACU_BASE + extension: digest for extension, digest in NACU_FILES.items()}
        members = archive.infolist()
        if {m.filename for m in members} != expected.keys() or len(members) != len(expected):
            raise ValueError(f"{download} does not contain the six Dataverse V5.1 files")
        for member in members:
            if member.file_size > 2 * 1024 * 1024:
                raise ValueError(f"Oversized Dataverse member: {member.filename}")
            data = archive.read(member)
            if hashlib.sha256(data).hexdigest() != expected[member.filename]:
                raise ValueError(f"Dataverse checksum mismatch: {member.filename}")
            (scratch / member.filename).write_bytes(data)
    return scratch / f"{NACU_BASE}.shp"


def source_rows(source, query):
    converted = subprocess.run([
        "ogr2ogr", "-q", "-f", "GeoJSONSeq", "-t_srs", "EPSG:4326", "-dim", "XY",
        "-lco", "COORDINATE_PRECISION=8", "-dialect", "SQLite", "-sql", query,
        "/vsistdout/", str(source),
    ], check=True, capture_output=True, timeout=60, encoding="utf-8")
    return [(feature["properties"], polygon(shape(feature["geometry"])))
            for line in converted.stdout.splitlines() if (feature := json.loads(line))["geometry"]]


def polygon(geometry):
    valid = make_valid(geometry)
    if valid.geom_type == "GeometryCollection":
        valid = union_all([item for item in valid.geoms if item.geom_type in {"Polygon", "MultiPolygon"}])
    if valid.is_empty or valid.geom_type not in {"Polygon", "MultiPolygon"}:
        raise ValueError("The source feature is missing polygonal geometry")
    return valid


def jurisdiction_kind(name):
    if " / " in name:
        return "compound-area"
    if name.endswith("MILITARY BORDER"):
        return "military-border"
    if "DOMAIN" in name or "POSSESSIONS" in name:
        return "domain"
    if name.endswith("COUNTY"):
        return "county"
    if name.endswith("DISTRICT"):
        return "district"
    if name.endswith("SEAT"):
        return "seat"
    raise ValueError(f"Unknown Nacu jurisdiction: {name}")


def nacu_units(rows):
    groups = defaultdict(list)
    for fields, geometry in rows:
        groups[fields["ADMIN1848"]].append(geometry)
    if len(rows) != 437 or len(groups) != 23:
        raise ValueError("Unexpected coverage for the c. 1848 reconstruction")
    return [
        ({
            "id": f"1848-{index}",
            "name": name.title(),
            "kind": jurisdiction_kind(name),
            "level": "jurisdiction",
            "sourceCode": name,
        }, polygon(union_all(groups[name])))
        for index, name in enumerate(sorted(groups), start=1)
    ]


def rohgis_units(counties, districts):
    if len(counties) != 71 or len(districts) != 494:
        raise ValueError("Unexpected coverage for RoHGIS 1930")
    viewport = box(*BOUNDS)
    focus = [(fields, geometry) for fields, geometry in counties if viewport.intersection(geometry).area > 0]
    county_ids = {row["Nume"]: f"1930-county-{row['source_code']}" for row, _ in focus}
    county_units = [
        ({
            "id": county_ids[fields["Nume"]],
            "name": fields["Nume"],
            "kind": "county",
            "level": "county",
            "sourceCode": fields["source_code"],
        }, geometry)
        for fields, geometry in focus
    ]
    district_units = [
        ({
            "id": f"1930-district-{fields['source_id']}",
            "name": fields["Nume"],
            "kind": "district",
            "level": "district",
            "sourceCode": str(fields["source_id"]),
            "sourceRank": fields["Rang"],
            "parentName": fields["parent_name"],
            "parentId": county_ids[fields["parent_name"]],
        }, geometry)
        for fields, geometry in districts if fields["parent_name"] in county_ids
    ]
    return county_units, district_units


def layer_features(units):
    source = [geometry for _, geometry in units]
    # Preserve shared edges where a source represents a polygon coverage.
    # A source can represent overlapping or separately surveyed units. Round
    # that linework for delivery without moving boundaries to force agreement.
    display = coverage_simplify(source, SIMPLIFICATION_DEGREES) if coverage_is_valid(source) else source
    features = []
    for (properties, original), geometry in zip(units, display, strict=True):
        rounded = set_precision(geometry, COORDINATE_PRECISION)
        if rounded.is_empty:
            rounded = original
        rounded = orient_polygons(normalize(rounded))
        label = max(rounded.geoms, key=lambda part: part.area) if rounded.geom_type == "MultiPolygon" else rounded
        for part, part_geometry in (("unit", rounded), ("label", label.representative_point())):
            features.append({
                "type": "Feature",
                "id": f"{properties['id']}-{part}",
                "properties": properties,
                "geometry": mapping(part_geometry),
            })
    return features


def year_slice(year, credit, features):
    document = {
        "type": "FeatureCollection",
        "date": year,
        "version": VERSION,
        "credit": credit,
        "features": features,
    }
    plain = json.dumps(document, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    compressed = gzip.compress(plain, compresslevel=8, mtime=0)
    if len(plain) > MAX_JSON or len(compressed) > MAX_GZIP:
        raise ValueError(f"Geometry for {year} exceeds its delivery budget")
    return compressed


def write_entry(archive, name, data):
    archive.writestr(ZipInfo(f"{VERSION}/{name}"), data)


def prepare(nacu, rohgis, output):
    if output.exists():
        raise FileExistsError(output)
    with rohgis.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != ROHGIS_SHA256:
            raise ValueError(f"{rohgis} does not match the pinned RoHGIS 1.0.0 GeoPackage")
    with TemporaryDirectory(prefix="navigator-transylvania-", dir=output.parent) as temp:
        scratch = Path(temp)
        shapefile = extract_nacu(nacu, scratch)
        seats = source_rows(shapefile, f"SELECT ADMIN1848, geometry FROM {NACU_BASE}")
        counties = source_rows(rohgis, "SELECT CAST(fid AS TEXT) AS source_code, Nume, geom FROM jud_interb")
        districts = source_rows(
            rohgis, 'SELECT id AS source_id, Nume, "Județ" AS parent_name, Rang, geom FROM plasi_interb',
        )
        county_units, district_units = rohgis_units(counties, districts)
        candidate = scratch / output.name
        with ZipFile(candidate, "w", compression=ZIP_STORED) as archive:
            write_entry(archive, "source.json", json.dumps({
                "version": VERSION,
                "bounds": BOUNDS,
                "1848": {
                    "credit": CREDIT_1848,
                    "sourceFilesSha256": {NACU_BASE + extension: digest for extension, digest in NACU_FILES.items()},
                    "changes": "Dissolved 437 source polygons by the 23 published ADMIN1848 classifications.",
                },
                "1930": {
                    "credit": CREDIT_1930,
                    "sourceDownload": ROHGIS_DOWNLOAD,
                    "sourceSha256": ROHGIS_SHA256,
                    "changes": "Selected complete counties intersecting the study viewport and all their districts.",
                },
                "displayChanges": "Reprojected to WGS 84, prepared shared boundaries where possible, "
                                  "rounded coordinates and added interior label points.",
            }, indent=2, ensure_ascii=False))
            write_entry(archive, "1848.geojson.gz", year_slice("1848", CREDIT_1848, layer_features(nacu_units(seats))))
            write_entry(archive, "1930.geojson.gz", year_slice(
                "1930", CREDIT_1930, layer_features(county_units) + layer_features(district_units),
            ))
        candidate.rename(output)
    print(f"{output}: {output.stat().st_size:,} bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nacu", type=Path, help="Nacu c. 1848 Harvard Dataverse V5.1 dataset ZIP")
    parser.add_argument("rohgis", type=Path, help="RoHGIS 1930 v1.0.0 GeoPackage")
    parser.add_argument("output", type=Path, help="New local artifact path (ZIP)")
    args = parser.parse_args()
    prepare(args.nacu, args.rohgis, args.output)


if __name__ == "__main__":
    main()
