#!/usr/bin/env python3
"""Prepare annual BKG VG-Hist district layers for the Navigator map."""

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from shapely import coverage_simplify, line_merge, set_precision, union_all
from shapely.geometry import mapping, shape

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from navigator_app.historical_geography import (  # noqa: E402
    BOUNDARY_CREDIT, BOUNDARY_FIRST_YEAR, BOUNDARY_LAST_YEAR, BOUNDARY_MAX_GZIP,
    BOUNDARY_MAX_JSON, BOUNDARY_VERSION, boundary_date,
)


SOURCE_URL = (
    "https://daten.gdz.bkg.bund.de/produkte/vg/vg-hist/aktuell/vg-hist.lamge.gpkg.gesamt.zip"
)
SOURCE_SHA256 = "25665e512dfd90eb68808f4403b08209d76a85b37c19bfeb8683692f5f33916c"
SOURCE_ENTRY = "vg-hist/vg-hist.gpkg"
SIMPLIFICATION_DEGREES = 0.008
COORDINATE_PRECISION = 0.0001


def source_rows(download, scratch):
    with download.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != SOURCE_SHA256:
            raise ValueError(f"{download} does not match the BKG VG-Hist 2026-01 download")
    gpkg = scratch / "vg-hist.gpkg"
    with ZipFile(download) as archive, archive.open(SOURCE_ENTRY) as source, gpkg.open("wb") as target:
        shutil.copyfileobj(source, target)
    sequences = scratch / "districts.geojsonl"
    subprocess.run([
        "ogr2ogr", "-q", "-f", "GeoJSONSeq", "-t_srs", "EPSG:4326", "-dim", "XY",
        "-lco", "COORDINATE_PRECISION=8", "-select", "BEG_INT,END_INT,GEN,BEZ,VGCODE",
        str(sequences), str(gpkg), "vg_hist",
    ], check=True, timeout=60)
    with sequences.open(encoding="utf-8") as stream:
        return [
            (item["properties"], shape(item["geometry"]))
            for line in stream if (item := json.loads(line))["geometry"]
        ]


def year_slice(rows, year):
    date = boundary_date(year)
    key = int(date.replace("-", ""))
    active = [(properties, geometry) for properties, geometry in rows
              if properties["BEG_INT"] <= key <= properties["END_INT"]]
    if not active:
        raise ValueError(f"BKG has no districts on {date}")
    simplified = coverage_simplify([geometry for _, geometry in active], SIMPLIFICATION_DEGREES)
    labels = []
    boundaries = []
    for (properties, original), geometry in zip(active, simplified, strict=True):
        rounded = set_precision(geometry, COORDINATE_PRECISION, mode="valid_output")
        # A tiny island or enclave that collapses on the map should still be
        # present in the dated evidence layer.
        if rounded.is_empty:
            rounded = original
        boundaries.append(rounded.boundary)
        labels.append({
            "type": "Feature",
            "properties": {
                "name": properties["GEN"],
                "kind": properties["BEZ"],
                "sourceCode": properties["VGCODE"],
            },
            "geometry": mapping(set_precision(rounded.representative_point(), COORDINATE_PRECISION)),
        })
    # Dissolve shared edges before giving the linework to the renderer. This
    # removes duplicate internal strokes and reduces every annual response.
    lines = line_merge(union_all(boundaries, grid_size=COORDINATE_PRECISION))
    line_feature = {"type": "Feature", "properties": {}, "geometry": mapping(lines)}
    document = {
        "type": "FeatureCollection", "date": date, "version": BOUNDARY_VERSION,
        "credit": BOUNDARY_CREDIT, "features": [line_feature, *labels],
    }
    plain = json.dumps(document, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    compressed = gzip.compress(plain, compresslevel=8, mtime=0)
    if len(plain) > BOUNDARY_MAX_JSON or len(compressed) > BOUNDARY_MAX_GZIP:
        raise ValueError(f"Geometry for {date} exceeds its delivery budget")
    return compressed


def prepare(download, output):
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(prefix="navigator-vg-hist-", dir=output.parent) as temp:
        scratch = Path(temp)
        rows = source_rows(download, scratch)
        candidate = scratch / output.name
        with ZipFile(candidate, "w") as archive:
            archive.writestr(f"{BOUNDARY_VERSION}/source.json", json.dumps({
                "version": BOUNDARY_VERSION, "date": boundary_date(BOUNDARY_LAST_YEAR),
                "sourceUrl": SOURCE_URL, "sourceSha256": SOURCE_SHA256, "credit": BOUNDARY_CREDIT,
                "changes": "Reprojected to WGS 84, simplified, and prepared as annual linework and label points.",
            }, indent=2))
            for year in range(BOUNDARY_FIRST_YEAR, BOUNDARY_LAST_YEAR + 1):
                archive.writestr(f"{BOUNDARY_VERSION}/{year}.geojson.gz", year_slice(rows, year))
        candidate.rename(output)
    print(f"{output}: {output.stat().st_size:,} bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("download", type=Path, help="Verified BKG VG-Hist 2026-01 combined GeoPackage ZIP")
    parser.add_argument("output", type=Path, help="New local artifact path (ZIP)")
    args = parser.parse_args()
    prepare(args.download, args.output)


if __name__ == "__main__":
    main()
