#!/usr/bin/env python3
"""Prepare MapSpainHist municipality views partitioned by modern search areas."""

import argparse
from collections import defaultdict
from csv import DictReader
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo

from prepare_european_boundaries import (
    SPAIN_CREDIT, SPAIN_DOWNLOAD, SPAIN_SOURCE_SHA256, SPAIN_YEARS, payload, read_features, sha256,
)
from navigator_app.historical_europe import SPAIN_MUNICIPAL_GROUPS, SPAIN_MUNICIPAL_VERSION


CENSUS_SHA256 = "682f9130a52b96c66a024587fda116a8ff29b1fdad32100365eeef17a8ffba42"
CENSUS_DOWNLOAD = "https://zenodo.org/api/records/23663208/files/censos.csv/content"
GROUP_SOURCE = "https://www.ine.es/daco/daco42/codmun/cod_ccaa_provincia.htm"
GROUP_BY_PROVINCE = {province: (slug, ccaa) for slug, _, ccaa, provinces in SPAIN_MUNICIPAL_GROUPS
                     for province in provinces.split()}


def census_names(csv):
    names = defaultdict(dict)
    with csv.open(encoding="utf-8", newline="") as source:
        for row in DictReader(source):
            year = int(row["censo"])
            if year not in SPAIN_YEARS or row["no_munic"] != "0":
                continue
            code = row["cod_ine"]
            province = GROUP_BY_PROVINCE.get(code[:2])
            # The release reuses 35001/35002 for two Alicante non-boundary
            # census accounts. Match the GPKG code's documented province too.
            if not province or province[1] != row["cod_ccaa"]:
                continue
            claim = (row["municipio"], row["prov"])
            if code in names[year] and names[year][code] != claim:
                raise ValueError(f"Conflicting census names for {code} at {year}")
            names[year][code] = claim
    return names


def municipalities(source, names, year):
    layer = f"map_muni_es_hist_{year}"
    groups = defaultdict(list)
    for fields, geometry in read_features(source, layer, '"cod_ine", "no_munic"', .0018):
        if fields["no_munic"] != 0:
            continue
        code = fields["cod_ine"]
        place, province = names[code]
        slug, _ = GROUP_BY_PROVINCE[code[:2]]
        groups[slug].append(({
            "id": f"spain-{year}-municipality-{code}", "name": place, "kind": "municipality", "level": "region",
            "sourceCode": code, "sourceLayer": layer, "sourceRow": fields["source_fid"],
            "parentCode": code[:2], "parentName": province,
        }, geometry))
    return groups


def extend_bounds(previous, units):
    parts = [geometry.bounds for _, geometry in units]
    return (min(previous[0], *(b[0] for b in parts)), min(previous[1], *(b[1] for b in parts)),
            max(previous[2], *(b[2] for b in parts)), max(previous[3], *(b[3] for b in parts)))


def prepare(source, census, output):
    if output.exists():
        raise FileExistsError(output)
    if sha256(source) != SPAIN_SOURCE_SHA256 or sha256(census) != CENSUS_SHA256:
        raise ValueError("The source files do not match the cited mapSpainHist release")
    names = census_names(census)
    version = SPAIN_MUNICIPAL_VERSION
    extent = defaultdict(lambda: (180, 90, -180, -90))
    with TemporaryDirectory(prefix="spain-municipal-", dir=output.parent) as scratch:
        candidate = Path(scratch) / output.name
        slices = defaultdict(list)
        with ZipFile(candidate, "w") as archive:
            for year in SPAIN_YEARS:
                groups = municipalities(source, names[year], year)
                for slug, units in sorted(groups.items()):
                    extent[slug] = extend_bounds(extent[slug], units)
                    compressed, receipt = payload(units, str(year), version, SPAIN_CREDIT)
                    archive.writestr(ZipInfo(f"{version}/{slug}/{year}.geojson.gz"), compressed)
                    slices[slug].append(receipt)
                print(f"{year}: {len(groups)} delivery areas · {sum(map(len, groups.values())):,} municipalities", flush=True)
            source_metadata = {
                "version": version,
                "sources": [{"url": SPAIN_DOWNLOAD, "sha256": SPAIN_SOURCE_SHA256},
                            {"url": CENSUS_DOWNLOAD, "sha256": CENSUS_SHA256}],
                "groupingSource": GROUP_SOURCE,
                "credit": SPAIN_CREDIT,
                "changes": "Reprojected to WGS 84, simplified, matched to the published census names and grouped for delivery; non-municipal polygons excluded.",
                "groups": {slug: {"bounds": [round(n, 5) for n in extent[slug]], "slices": slices[slug]}
                           for slug in sorted(slices)},
            }
            archive.writestr(ZipInfo(f"{version}/source.json"), json.dumps(source_metadata, ensure_ascii=False, indent=2))
        candidate.rename(output)
    print(f"{output}: {sha256(output)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("census", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare(args.source, args.census, args.output)


if __name__ == "__main__":
    main()
