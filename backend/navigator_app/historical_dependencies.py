"""Metadata for the dated dependencies documented by CShapes 2.0."""

import os
from pathlib import Path


REGION = "colonial-territories"
VERSION = "cshapes-global-dependencies-2026-10-v1"
SUPPLEMENTED_VERSION = "navigator-colonial-coverage-2026-12-v1"
ARCHIVE_NAME = "cshapes-global-dependencies-geography.zip"
SOURCE_URL = "https://icr.ethz.ch/data/cshapes/CShapes-2.0.geojson"
SOURCE_SHA256 = "384b1ea90b9419f30a858d7ec237c85a22c60d1b35b5f85f215a1204f9989d42"
ATTRIBUTES_URL = "https://icr.ethz.ch/data/cshapes/cshapes_2.0.tar.gz"
ATTRIBUTES_SHA256 = "6708b263224888c368aab136cdcae8a24c220bd07929af10f8bd69cf53634caa"
FIRST_YEAR = 1886
LAST_YEAR = 2019
STATUSES = frozenset({"colony", "protectorate", "occupied", "mandate"})
STATUS_VALUES = STATUSES | {"leased", "administered"}
# Continuous runs of 1 January snapshots with at least one territory under each GW code.
# These are coverage ranges for this edition rather than dates of administration.
POWER_PROFILES = (
    {"code": "255", "name": "Germany", "nameDe": "Deutschland", "firstYear": 1886, "lastYear": 1916},
    {"code": "235", "name": "Portugal", "nameDe": "Portugal", "firstYear": 1886, "lastYear": 1976},
)
CREDIT = {
    "name": "Schvitz et al. · CShapes 2.0",
    "url": "https://icr.ethz.ch/data/cshapes/",
    "sourcesUrl": "https://doi.org/10.1177/00220027211013563",
    "edition": "October 2026 GW download and CShapes 2.0 R package",
    "license": "CC BY-NC-SA 4.0",
    "licenseUrl": "https://creativecommons.org/licenses/by-nc-sa/4.0/",
    "simplified": True,
}


def dependency_region(path=None):
    from .historical_geography import BoundaryRegion, BoundarySlice

    source = Path(path or os.environ.get("NAVIGATOR_CSHAPES_DEPENDENCY_ARCHIVE")
                  or Path(__file__).with_name(ARCHIVE_NAME))
    return BoundaryRegion(
        REGION, "Colonial and dependent territories", "cshapes-global-dependencies", (-180., -57., 180., 79.), source,
        {year: BoundarySlice(year, f"{year}-01-01", f"{year}-01-01", "day", "dependency", VERSION, CREDIT)
         for year in range(FIRST_YEAR, LAST_YEAR + 1)},
        title_de="Kolonien und abhängige Gebiete",
        scope=(
            "The map shows documented territories on the displayed snapshot date. "
            "Select a territory for its source, dates and administering power. Coverage varies and is incomplete.",
            "Die Karte zeigt die zum angegebenen Stichtag belegten Gebiete. "
            "Die Gebietsauswahl zeigt Quelle, Datierung und Verwaltungsmacht. Die Abdeckung variiert und ist unvollständig.",
        ),
    )
