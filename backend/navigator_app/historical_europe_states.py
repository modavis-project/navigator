"""Metadata for the historical political geography from CShapes-Europe."""

import os
from pathlib import Path


SOURCE_URL = "https://icr.ethz.ch/data/cshapes/CShapes-Europe.geojson"
SOURCE_SHA256 = "9831764d2ad17e37bc009031829265621534de097f7b3e8d6928d1a828436279"
VERSION = "cshapes-europe-2026-10-v1"
FIRST_YEAR = 1816
LAST_YEAR = 2013
ARCHIVE_NAME = "cshapes-europe-geography.zip"
BOUNDS = (-26.0, 34.0, 62.0, 72.0)
CREDIT = {
    "name": "Cederman, Girardin, Müller-Crepon and Pengl · CShapes-Europe",
    "url": "https://icr.ethz.ch/data/cshapes/",
    "sourcesUrl": "https://icr.ethz.ch/publications/nastac/",
    "license": "CC BY-NC-SA 4.0",
    "licenseUrl": "https://creativecommons.org/licenses/by-nc-sa/4.0/",
    "edition": "October 2026 source file",
    "simplified": True,
}


def european_states_region():
    from .historical_geography import BoundaryRegion, BoundarySlice

    path = Path(os.environ.get("NAVIGATOR_CSHAPES_EUROPE_ARCHIVE") or Path(__file__).with_name(ARCHIVE_NAME))
    return BoundaryRegion(
        "europe-states", "Europe · Historical states", "cshapes-europe-political-coverage", BOUNDS, path,
        {year: BoundarySlice(year, str(year), str(year), "year", "state-and-dependency", VERSION, CREDIT)
         for year in range(FIRST_YEAR, LAST_YEAR + 1)},
        title_de="Europa · Historische Staaten",
        scope=(
            "Historical states and dependencies from 1816 to 2013. CShapes-Europe uses some compound names across periods. The generalized outlines follow the source’s political coding, and coverage varies by year.",
            "Historische Staaten und abhängige Gebiete von 1816 bis 2013. CShapes-Europe verwendet einige zusammengesetzte Namen für mehrere Epochen. Die vereinfachten Grenzen folgen der politischen Einordnung der Quelle. Die Abdeckung variiert je nach Jahr.",
        ),
    )
