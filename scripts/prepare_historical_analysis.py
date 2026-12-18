#!/usr/bin/env python3
"""Keep source-resolution Transylvanian polygons for qualified spatial analysis."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from shapely import normalize, to_wkb

from prepare_transylvania_boundaries import (
    CREDIT_1848, CREDIT_1930, NACU_BASE, NACU_FILES, ROHGIS_DOWNLOAD, ROHGIS_SHA256, VERSION,
    extract_nacu, nacu_units, rohgis_units, source_rows,
)

ANALYSIS_VERSION = "transylvania-analysis-v1"


def prepare(nacu, rohgis, output):
    if output.exists():
        raise FileExistsError(output)
    with rohgis.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != ROHGIS_SHA256:
            raise ValueError("The RoHGIS file differs from the accepted edition")
    catalogue = json.loads((Path(__file__).parents[1] / "backend/navigator_app/historical_places_2026-12-05.json").read_bytes())
    source_ids = {item["sourceFeatureId"] for area in catalogue["areas"]
                  for item in area["boundaries"] if item["version"] == VERSION}
    with TemporaryDirectory(prefix="transylvania-analysis-", dir=output.parent) as temp:
        directory = Path(temp)
        shape = extract_nacu(nacu, directory)
        seats = source_rows(shape, f"SELECT ADMIN1848, geometry FROM {NACU_BASE}")
        counties = source_rows(rohgis, "SELECT CAST(fid AS TEXT) AS source_code, Nume, geom FROM jud_interb")
        districts = source_rows(rohgis, 'SELECT id AS source_id, Nume, "Județ" AS parent_name, Rang, geom FROM plasi_interb')
        county_units, district_units = rohgis_units(counties, districts)
        candidate = directory / output.name
        present = set()
        with ZipFile(candidate, "w") as archive:
            source = {"version": ANALYSIS_VERSION, "displayEdition": VERSION,
                      "1848": {"credit": {**CREDIT_1848, "simplified": False}, "membersSha256": NACU_FILES},
                      "1930": {"credit": {**CREDIT_1930, "simplified": False},
                               "sourceUrl": ROHGIS_DOWNLOAD, "sourceSha256": ROHGIS_SHA256}}
            archive.writestr(ZipInfo(f"{ANALYSIS_VERSION}/source.json"), json.dumps(source, ensure_ascii=False))
            for year, units in ((1848, nacu_units(seats)), (1930, county_units + district_units)):
                for props, polygon in units:
                    feature = props["id"]
                    if feature in source_ids:
                        archive.writestr(ZipInfo(f"{ANALYSIS_VERSION}/{year}/{feature}.wkb"),
                                         to_wkb(normalize(polygon), byte_order=1), compress_type=ZIP_DEFLATED)
                        present.add(feature)
        if present != source_ids:
            raise ValueError("Analytical archive does not cover every curated source feature")
        candidate.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nacu", type=Path)
    parser.add_argument("rohgis", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    prepare(options.nacu, options.rohgis, options.output)


if __name__ == "__main__":
    main()
