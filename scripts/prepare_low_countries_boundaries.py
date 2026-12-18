#!/usr/bin/env python3
"""Dissolve HALC V15's ca. 1500 locality polygons by their source jurisdictions."""

import argparse
from collections import defaultdict
from csv import DictReader
from io import StringIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

from shapely import normalize, orient_polygons, union_all

from prepare_european_boundaries import payload, polygon, read_features, sha256
from navigator_app.historical_europe import HALC_CREDIT, HALC_VERSION


LAYER = "HALC 1500"
GEOMETRY_URL = "https://dataverse.nl/api/access/datafile/639014"
GEOMETRY_SHA256 = "feb6dfc8267ed222927773cd661279952012dc73ef32af0b806136d2ac538b42"
CODEBOOK_URL = "https://dataverse.nl/api/access/datafile/639016"
CODEBOOK_SHA256 = "2e499bffda830f4da1c9ce959ed8c08d5560d19552776b715a45527b9001dc5d"


def region_names(codebook):
    exported = subprocess.run([
        "ogr2ogr", "-q", "-f", "CSV", "/vsistdout/", str(codebook), "Codes regions",
    ], check=True, capture_output=True, timeout=20, encoding="utf-8")
    return {entry["Field5"]: entry["Field4"] for entry in DictReader(StringIO(exported.stdout))
            if entry["Field1"].isdigit() and entry["Field5"] and entry["Field4"]}


def jurisdictions(source, names):
    units = defaultdict(list)
    for fields, geometry in read_features(source, LAYER, '"ADM1", "TYPE", "QUALITY"', .00006):
        if fields["type"] not in (0, 2) or fields["quality"] == 9:
            continue
        # A semicolon denotes divided or contested authority in the codebook.
        codes = tuple(sorted(set(fields["adm1"].split(";"))))
        if not codes or any(code not in names and code != "XX" for code in codes):
            raise ValueError(f"Unrecognised HALC ADM1 jurisdiction {codes}")
        units[codes].append(geometry)
    for codes, parts in sorted(units.items()):
        code = ";".join(codes)
        geometry = polygon(union_all(parts, grid_size=.0001)).simplify(.0015, preserve_topology=True)
        yield {
            "id": "halc-1500-" + "-".join(codes).lower(),
            "name": " / ".join(names.get(value, "Unidentified") for value in codes),
            "kind": "compound-area" if len(codes) > 1 else "administrative-region",
            "nativeKind": "ADM1",
            "level": "region",
            "sourceCode": code,
            "sourceLayer": LAYER,
            "sourceRows": len(parts),
        }, orient_polygons(normalize(geometry))


def prepare(source, codebook, output):
    if output.exists():
        raise FileExistsError(output)
    if sha256(source) != GEOMETRY_SHA256 or sha256(codebook) != CODEBOOK_SHA256:
        raise ValueError("The input files differ from HALC V15")
    units = list(jurisdictions(source, region_names(codebook)))
    data, receipt = payload(units, "1500", HALC_VERSION, HALC_CREDIT)
    original_rows = sum(fields["sourceRows"] for fields, _ in units)
    with TemporaryDirectory(prefix="halc-jurisdictions-", dir=output.parent) as temp:
        candidate = Path(temp) / output.name
        with ZipFile(candidate, "w") as archive:
            archive.writestr(ZipInfo(f"{HALC_VERSION}/1500.geojson.gz"), data)
            archive.writestr(ZipInfo(f"{HALC_VERSION}/source.json"), json.dumps({
                "version": HALC_VERSION, "credit": HALC_CREDIT, "sourceRows": original_rows,
                "inputs": [{"url": GEOMETRY_URL, "sha256": GEOMETRY_SHA256},
                           {"url": CODEBOOK_URL, "sha256": CODEBOOK_SHA256}],
                "changes": "Dissolved identified administrative or mixed locality polygons by ADM1 code sets and simplified for display. Compound authorities remain separate.",
                "slice": receipt,
            }, ensure_ascii=False, indent=2))
        candidate.rename(output)
    print(f"{len(units)} jurisdiction groups from {original_rows:,} source polygons · {sha256(output)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geometry", type=Path)
    parser.add_argument("codebook", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare(args.geometry, args.codebook, args.output)


if __name__ == "__main__":
    main()
