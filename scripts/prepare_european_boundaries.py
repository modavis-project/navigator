#!/usr/bin/env python3
"""Prepare dated outline editions from the published REGIS or Spain GeoPackages."""

import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

from shapely import make_valid, normalize, orient_polygons, set_precision, union_all
from shapely.geometry import mapping, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from navigator_app.historical_europe import (  # noqa: E402
    REGIS_CREDIT, REGIS_EDITIONS, REGIS_VERSION,
    SPAIN_CREDIT, SPAIN_DISTRICT_YEARS, SPAIN_VERSION, SPAIN_YEARS,
)
from navigator_app.historical_geography import BOUNDARY_MAX_GZIP, BOUNDARY_MAX_JSON  # noqa: E402


REGIS_SOURCE_SHA256 = "0e2d3a848adeffb65067122f942a75409ae288929d143fa8782110c89e899792"
REGIS_DOWNLOAD = (
    "https://static-content.springer.com/esm/chp%3A10.1007%2F978-3-032-14932-9_3"
    "/MediaObjects/518636_1_En_3_MOESM1_ESM.zip"
)
SPAIN_SOURCE_SHA256 = "7b1c535d7afb01672c21d828d6880e4cc7b4a74da73f582e570dc41766d5ee77"
SPAIN_DOWNLOAD = "https://zenodo.org/api/records/23663208/files/mapSpainHist_v1.0.0.gpkg/content"
REGIS_MEMBERS = tuple(f"GeoPackages/Pan-European_Coverage/REThM_Europe_L{tier}.gpkg" for tier in range(3))
REGIS_LEVELS = (("country", "state"), ("region", "administrative-region"), ("district", "administrative-region"))
PRECISION = .0001


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def layer_names(path):
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as connection:
        return [row[0] for row in connection.execute("SELECT table_name FROM gpkg_contents WHERE data_type='features'")]


def extract_regis(download, scratch):
    with ZipFile(download) as archive:
        for member in REGIS_MEMBERS:
            path = scratch / Path(member).name
            with archive.open(member) as source, path.open("xb") as target:
                shutil.copyfileobj(source, target)
            yield path


def read_features(source, layer, fields, tolerance):
    query = f'SELECT CAST(fid AS TEXT) AS source_fid, {fields}, geom FROM "{layer}" ORDER BY fid'
    converted = subprocess.run([
        "ogr2ogr", "-q", "-f", "GeoJSONSeq", "-t_srs", "EPSG:4326", "-dim", "XY",
        "-lco", "COORDINATE_PRECISION=7", "-dialect", "SQLite", "-sql", query,
        "/vsistdout/", str(source),
    ], check=True, capture_output=True, timeout=60, encoding="utf-8")
    for line in converted.stdout.splitlines():
        feature = json.loads(line)
        raw = shape(feature["geometry"])
        geometry = polygon(raw)
        geometry = set_precision(geometry.simplify(tolerance, preserve_topology=True), PRECISION)
        if geometry.is_empty:
            geometry = polygon(raw)
        yield {key.lower(): value for key, value in feature["properties"].items()}, orient_polygons(normalize(geometry))


def polygon(geometry):
    valid = make_valid(geometry)
    if valid.geom_type == "GeometryCollection":
        valid = union_all([part for part in valid.geoms if part.geom_type in {"Polygon", "MultiPolygon"}])
    if valid.is_empty or valid.geom_type not in {"Polygon", "MultiPolygon"}:
        raise ValueError("Missing polygonal source geometry")
    return valid


def regis_layers(source, year, end):
    suffixes = (str(year),) if not end else (f"{year}_{end % 100:02d}", f"{year}_{end}")
    matches = [name for name in layer_names(source) if any(name.endswith("_" + suffix) for suffix in suffixes)]
    if len(matches) != 1:
        raise ValueError(f"Expected a single published layer in {source.name} at {year}, found {matches}")
    return matches[0]


def regis_units(sources, year, end):
    units = []
    seen = set()
    names = defaultdict(set)
    for tier, source in enumerate(sources):
        layer = regis_layers(source, year, end)
        level, kind = REGIS_LEVELS[tier]
        fields = '"Name", "Unit", "Level", "ID"' + (', "PARENT_ID"' if tier > 0 else '')
        new_observations = set()
        for props, geometry in read_features(source, layer, fields, .014):
            title = props["name"].strip()
            code = props["id"].strip()
            unit_key = (code, title, props["level"], props["unit"])
            # Higher-tier features repeated by the source at lower tiers are
            # already available. Some distinct units share a native source ID.
            if unit_key in seen:
                continue
            new_observations.add(unit_key)
            names[code].add(title)
            fid = props["source_fid"]
            feature = {"id": f"regis-{year}-{tier}-{fid}", "name": title, "kind": kind, "level": level,
                       "nativeKind": props["unit"], "sourceCode": code, "sourceLevel": props["level"],
                       "sourceLayer": layer, "sourceRow": fid}
            if props.get("parent_id"):
                feature["parentCode"] = props["parent_id"].strip()
            units.append((feature, geometry))
        seen.update(new_observations)
    for feature, geometry in units:
        matches = names.get(feature.get("parentCode"), set())
        if len(matches) == 1:
            feature["parentName"] = next(iter(matches))
        yield feature, geometry


def spanish_units(source, year):
    layers = [(f"prov_hist_{year}", "region", "province")]
    if year in SPAIN_DISTRICT_YEARS:
        layers.append((f"pj_hist_{year}", "district", "judicial-district"))
    for layer, level, kind in layers:
        for props, geometry in read_features(source, layer, '"cod_unit", "nom"', .0036):
            code = props["cod_unit"]
            fid = props["source_fid"]
            yield {"id": f"spain-{year}-{kind}-{fid}", "name": props["nom"], "kind": kind, "level": level,
                   "sourceCode": code, "sourceLayer": layer, "sourceRow": fid}, geometry


def payload(units, date, version, credit):
    features = []
    counts = Counter()
    layers = set()
    for properties, geometry in units:
        counts[properties["level"]] += 1
        layers.add(properties["sourceLayer"])
        features.append({"type": "Feature", "geometry": mapping(geometry), "properties": properties})
        features.append({"type": "Feature", "geometry": mapping(geometry.representative_point()), "properties": properties})
    if not counts:
        raise ValueError(f"No geometries for {date}")
    document = {"type": "FeatureCollection", "date": date, "version": version, "credit": credit, "features": features}
    plain = json.dumps(document, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    compressed = gzip.compress(plain, compresslevel=8, mtime=0)
    if len(plain) > BOUNDARY_MAX_JSON or len(compressed) > BOUNDARY_MAX_GZIP:
        raise ValueError(f"{date} exceeds its delivery budget ({len(plain)} B raw, {len(compressed)} B compressed)")
    return compressed, {"date": date, "unitsByLevel": dict(counts), "sourceLayers": sorted(layers),
                        "compressedBytes": len(compressed), "sha256": hashlib.sha256(compressed).hexdigest()}


def prepare(kind, download, output):
    if output.exists():
        raise FileExistsError(output)
    regis = kind == "regis"
    expected = REGIS_SOURCE_SHA256 if regis else SPAIN_SOURCE_SHA256
    if sha256(download) != expected:
        raise ValueError(f"Unexpected source digest for {download}")
    version = REGIS_VERSION if regis else SPAIN_VERSION
    credit = REGIS_CREDIT if regis else SPAIN_CREDIT
    editions = REGIS_EDITIONS if regis else dict.fromkeys(SPAIN_YEARS)
    with TemporaryDirectory(prefix="historical-europe-", dir=output.parent) as scratch_name:
        scratch = Path(scratch_name)
        sources = list(extract_regis(download, scratch)) if regis else [download]
        source_members = {source.name: sha256(source) for source in sources} if regis else {}
        candidate = scratch / output.name
        examples = []
        with ZipFile(candidate, "w") as archive:
            for year, end in editions.items():
                date = f"{year}/{end}" if end else str(year)
                units = regis_units(sources, year, end) if regis else spanish_units(download, year)
                compressed, receipt = payload(units, date, version, credit)
                archive.writestr(ZipInfo(f"{version}/{year}.geojson.gz"), compressed)
                examples.append(receipt)
                print(f"{date}: {receipt['unitsByLevel']} · {len(compressed):,} B", flush=True)
            source = {"version": version, "sourceUrl": REGIS_DOWNLOAD if regis else SPAIN_DOWNLOAD,
                      "sourceSha256": expected, "sourceMembers": source_members, "credit": credit,
                      "changes": "Reprojected to WGS 84, simplified and annotated with interior label points.",
                      "slices": examples}
            archive.writestr(ZipInfo(f"{version}/source.json"), json.dumps(source, ensure_ascii=False, indent=2))
        candidate.rename(output)
    print(f"{output}: {sha256(output)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=("regis", "spain"))
    parser.add_argument("download", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare(args.source, args.download, args.output)


if __name__ == "__main__":
    main()
