#!/usr/bin/env python3
"""Bind historical map feature identifiers to verified source-resolution polygons."""

import argparse
from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from shapely import to_wkb
from shapely.geometry import shape

from prepare_european_boundaries import REGIS_DOWNLOAD, REGIS_SOURCE_SHA256, regis_layers
from prepare_historical_dependencies import polygonal, verified_path
from navigator_app.historical_europe import REGIS_CREDIT, REGIS_EDITIONS, REGIS_VERSION
from navigator_app.historical_europe_states import CREDIT, SOURCE_SHA256, SOURCE_URL, VERSION
from navigator_app.historical_polygon_sources import DEFAULT_ANALYSIS_EDITION


ANALYSIS_VERSION = DEFAULT_ANALYSIS_EDITION
REGIS_RENDER_SHA256 = "3a22aad7abef5acb34b6fa932002ded20526e057389faa784e34ad654b7387eb"
DETAILED_MEMBERS = tuple(f"GeoPackages/Pan-European_Coverage/REGIS_Europe_L{tier}.gpkg" for tier in range(3))


def _read_regis_geometries(path, layer):
    result = subprocess.run([
        "ogr2ogr", "-q", "-f", "GeoJSONSeq", "-t_srs", "EPSG:4326", "-dim", "XY",
        "-lco", "COORDINATE_PRECISION=10", "-dialect", "SQLite", "-sql",
        f'SELECT CAST(fid AS TEXT) AS source_fid, "Name", "Unit", "Level", "ID", geom FROM "{layer}" ORDER BY fid',
        "/vsistdout/", str(path),
    ], check=True, capture_output=True, timeout=90, encoding="utf-8")
    records = defaultdict(list)
    for line in result.stdout.splitlines():
        item = json.loads(line)
        props = {key.lower(): value for key, value in item["properties"].items()}
        key = (props["id"].strip(), props["name"].strip(), props["level"], props["unit"])
        records[key].append((props["source_fid"], item["geometry"]))
    return records


def _regis_polygons(download, render_archive, scratch):
    with ZipFile(verified_path(download, REGIS_SOURCE_SHA256)) as source, \
            ZipFile(verified_path(render_archive, REGIS_RENDER_SHA256)) as render:
        for tier, member in enumerate(DETAILED_MEMBERS):
            scratch_file = scratch / Path(member).name
            with source.open(member) as original, scratch_file.open("xb") as output:
                shutil.copyfileobj(original, output)
            for year, end in REGIS_EDITIONS.items():
                layer = regis_layers(scratch_file, year, end)
                raw = _read_regis_geometries(scratch_file, layer)
                rendered = json.loads(gzip.decompress(render.read(f"{REGIS_VERSION}/{year}.geojson.gz")))
                for feature in rendered["features"]:
                    props, geometry = feature["properties"], feature["geometry"]
                    if geometry["type"] not in {"Polygon", "MultiPolygon"} or not props["id"].startswith(f"regis-{year}-{tier}-"):
                        continue
                    matches = raw.get((props["sourceCode"], props["name"], props["sourceLevel"], props["nativeKind"]), ())
                    if len(matches) == 1:
                        fid, polygon = matches[0]
                        yield props["id"], polygonal(shape(polygon)), {"sourceLayer": layer, "sourceRow": fid}
            scratch_file.unlink()


def _european_state_polygons(source):
    records = json.loads(verified_path(source, SOURCE_SHA256).read_bytes())["features"]
    for row in records:
        fields = row["properties"]
        key = f"state-{fields['Id']}-{fields['From']}-{fields['To']}"
        yield key, polygonal(shape(row["geometry"])), {"sourceLayer": "CShapes-Europe",
                                                      "validFromYear": fields["From"], "validThroughYear": fields["To"]}


def prepare(regis, render, europe, output):
    if output.exists():
        raise FileExistsError(output)
    with TemporaryDirectory(prefix="historical-polygons-", dir=output.parent) as temp:
        scratch = Path(temp)
        candidate = scratch / output.name
        inventory = {}
        geometry_digests = set()
        with ZipFile(candidate, "w") as archive:
            def write(key, content):
                archive.writestr(ZipInfo(f"{ANALYSIS_VERSION}/{key}"), content, compress_type=ZIP_DEFLATED)

            for region, records in (("europe", _regis_polygons(regis, render, scratch)),
                                    ("europe-states", _european_state_polygons(europe))):
                items = inventory[region] = {}
                for key, polygon, reference in records:
                    content = to_wkb(polygon, byte_order=1)
                    digest = hashlib.sha256(content).hexdigest()
                    if len(content) > 8 * 1024 * 1024 or key in items:
                        raise ValueError(f"Oversized or repeated analytical polygon: {region}/{key}")
                    items[key] = {"geometrySha256": digest, **reference}
                    if digest not in geometry_digests:
                        write(f"polygon/{digest}.wkb", content)
                        geometry_digests.add(digest)
            if "regis-1930-0-37" not in inventory["europe"] or \
                    "state-200-1921-2023" not in inventory["europe-states"]:
                raise ValueError("Core analytical examples were not recovered from their display feature identifiers")
            write("index.json", json.dumps(inventory, ensure_ascii=False, separators=(",", ":")).encode())
            write("source.json", json.dumps({
                "version": ANALYSIS_VERSION,
                "europe": {"displayEdition": REGIS_VERSION, "sourceUrl": REGIS_DOWNLOAD, "sourceSha256": REGIS_SOURCE_SHA256,
                           "credit": {**REGIS_CREDIT, "simplified": False}, "features": len(inventory["europe"]),
                           "geometryBasis": "Detailed REGIS, linked by an unambiguous source code, label, unit type and level"},
                "europe-states": {"displayEdition": VERSION, "sourceUrl": SOURCE_URL, "sourceSha256": SOURCE_SHA256,
                                  "credit": {**CREDIT, "simplified": False}, "features": len(inventory["europe-states"]),
                                  "geometryBasis": "Original CShapes-Europe source geometry for the selected feature"},
                "uniqueGeometries": len(geometry_digests),
            }, ensure_ascii=False).encode())
        if candidate.stat().st_size >= 128 * 1024 * 1024:
            raise ValueError("Analytical archive exceeds the historical package size allowance")
        candidate.rename(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for source in ("regis", "regis_render_archive", "cshapes_europe", "output"):
        parser.add_argument(source, type=Path)
    args = parser.parse_args()
    prepare(args.regis, args.regis_render_archive, args.cshapes_europe, args.output)
