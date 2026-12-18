"""Published historical name attestations and sourced boundary editions."""

from dataclasses import dataclass
import gzip
from io import BytesIO
import json
import os
from pathlib import Path
import re
import unicodedata
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from flask import Response, jsonify, request

from .historical_europe import (
    HALC_CREDIT, HALC_VERSION,
    REGIS_CREDIT, REGIS_EDITIONS, REGIS_VERSION,
    SPAIN_CREDIT, SPAIN_DISTRICT_YEARS, SPAIN_MUNICIPAL_GROUPS, SPAIN_MUNICIPAL_VERSION,
    SPAIN_VERSION, SPAIN_YEARS,
)

BOUNDARY_VERSION = "bkg-vg-hist-2026-01-v1"
BOUNDARY_FIRST_YEAR = 1945
BOUNDARY_LAST_YEAR = 2026
BOUNDARY_MAX_GZIP = 512 * 1024
BOUNDARY_MAX_JSON = 4 * 1024 * 1024
BOUNDARY_CREDIT = {
    "name": "© BKG (2026)",
    "url": "https://www.bkg.bund.de",
    "license": "CC BY 4.0",
    "licenseUrl": "https://creativecommons.org/licenses/by/4.0/",
    "sourcesUrl": "https://sgx.geodatenzentrum.de/web_public/gdz/datenquellen/datenquellen_vg-hist.pdf",
    "simplified": True,
}
TRANSYLVANIA_VERSION = "nacu-rohgis-transylvania-v1"
TRANSYLVANIA_1848_CREDIT = {
    "name": "Andrei Nacu · Administrative boundaries in southern Transylvania, c. 1848",
    "url": "https://doi.org/10.7910/DVN/VJUHIC",
    "license": "CC BY-NC-SA 4.0",
    "licenseUrl": "https://creativecommons.org/licenses/by-nc-sa/4.0/",
    "sourcesUrl": "https://doi.org/10.1080/17445647.2023.2227214",
    "edition": "Harvard Dataverse V5.1",
    "simplified": True,
}
TRANSYLVANIA_1930_CREDIT = {
    "name": "Andrei Nacu and Cezar Buterez · RoHGIS, 1930",
    "url": "https://rohgis.ro/judete_plasi_1930/",
    "license": "CC BY 4.0",
    "licenseUrl": "https://creativecommons.org/licenses/by/4.0/",
    "sourcesUrl": "https://rohgis.ro/judete_plasi_1930/",
    "edition": "RoHGIS 1.0.0",
    "simplified": True,
}


def boundary_date(year):
    return f"{year}-01-01" if year == BOUNDARY_LAST_YEAR else f"{year}-12-31"


@dataclass(frozen=True)
class BoundarySlice:
    year: int
    date: str
    date_label: str
    precision: str
    level: str
    version: str
    credit: dict
    end_year: int | None = None
    member_group: str | None = None

    @property
    def member(self):
        directory = f"{self.version}/{self.member_group}" if self.member_group else self.version
        return f"{directory}/{self.year}.geojson.gz"

    def description(self, region, available):
        return {
            "id": str(self.year),
            "year": self.year,
            "date": self.date,
            "dateLabel": self.date_label,
            "precision": self.precision,
            "level": self.level,
            "version": self.version,
            "available": available,
            "url": f"/api/map/historical-geography/{region}/{self.year}.geojson?version={self.version}",
            "credit": self.credit,
            **({"endYear": self.end_year} if self.end_year else {}),
        }


@dataclass(frozen=True)
class BoundaryRegion:
    id: str
    title: str
    extent: str
    bounds: tuple[float, float, float, float]
    archive_path: Path
    slices: dict[int, BoundarySlice]
    milestones: tuple[dict, ...] = ()
    title_de: str | None = None
    scope: tuple[str, str] | None = None
    group: str | None = None

    def description(self, available):
        slices = [item.description(self.id, item.member in available) for item in self.slices.values()]
        return {
            "id": self.id,
            "title": self.title,
            "extent": self.extent,
            "bounds": self.bounds,
            "available": any(item["available"] for item in slices),
            "milestones": self.milestones,
            "slices": slices,
            **({"titleDe": self.title_de} if self.title_de else {}),
            **({"scope": self.scope[0], "scopeDe": self.scope[1]} if self.scope else {}),
            **({"group": self.group} if self.group else {}),
        }


def _archive_members(path):
    try:
        with ZipFile(path) as archive:
            return frozenset(entry.filename for entry in archive.infolist()
                             if 0 < entry.file_size <= BOUNDARY_MAX_GZIP and not entry.is_dir())
    except (OSError, BadZipFile):
        return frozenset()


def _spanish_municipal_regions(path):
    version = SPAIN_MUNICIPAL_VERSION
    try:
        with ZipFile(path) as archive, archive.open(f"{version}/source.json") as source:
            payload = json.loads(source.read(256 * 1024))
        groups = payload["groups"]
        if payload["version"] != version or not isinstance(groups, dict):
            return
    except (OSError, EOFError, BadZipFile, KeyError, TypeError, ValueError, RuntimeError, ZlibError):
        return
    for slug, title, _, _ in SPAIN_MUNICIPAL_GROUPS:
        group = groups.get(slug)
        bounds = group.get("bounds") if isinstance(group, dict) else None
        if not (isinstance(bounds, list) and len(bounds) == 4
                and all(isinstance(value, (int, float)) for value in bounds)
                and -19 < bounds[0] < bounds[2] < 4.5 and 27 < bounds[1] < bounds[3] < 44.1):
            continue
        yield BoundaryRegion(
            f"spain-municipal-{slug}", title, "spanish-census-municipal-coverage", tuple(bounds), path,
            {year: BoundarySlice(year, str(year), str(year), "year", "municipality", version,
                                 SPAIN_CREDIT, member_group=slug) for year in SPAIN_YEARS},
            scope=(
                "Approximate municipal boundaries and names from the selected census. Present-day regional groupings help locate the municipality layers.",
                "Annähernde Gemeindegrenzen und Ortsnamen aus der gewählten Volkszählung. Heutige Gebietseinteilungen helfen bei der Auswahl der Gemeindeebenen.",
            ),
            group="spain-municipal",
        )


ARCHIVE_READ_ERRORS = (OSError, EOFError, BadZipFile, KeyError, ValueError, RuntimeError, ZlibError)


def boundary_bytes(path, edition):
    with ZipFile(path) as archive:
        entry = archive.getinfo(edition.member)
        if not 0 < entry.file_size <= BOUNDARY_MAX_GZIP:
            raise ValueError("Invalid boundary slice size")
        compressed = archive.read(entry)
    # Check gzip integrity before caching delivery or extracting source evidence.
    with gzip.GzipFile(fileobj=BytesIO(compressed)) as stream:
        plain = stream.read(BOUNDARY_MAX_JSON + 1)
    if not 0 < len(plain) <= BOUNDARY_MAX_JSON:
        raise ValueError("Invalid expanded boundary slice size")
    return compressed, plain, entry.CRC


def _boundary_response(path, edition, *, pinned):
    try:
        compressed, plain, crc = boundary_bytes(path, edition)
    except ARCHIVE_READ_ERRORS:
        response = jsonify({"error": "historical_boundaries_unavailable"})
        response.cache_control.no_store = True
        return response, 503
    use_gzip = request.accept_encodings["gzip"] > 0
    response = Response(compressed if use_gzip else plain, content_type="application/geo+json")
    if use_gzip:
        response.headers["Content-Encoding"] = "gzip"
    response.vary.add("Accept-Encoding")
    response.cache_control.public = True
    response.cache_control.max_age = 86400 if pinned else 300
    response.cache_control.immutable = pinned
    response.set_etag(f"{edition.version}-{edition.year}-{crc:08x}", weak=True)
    return response.make_conditional(request)


@dataclass(frozen=True)
class Attestation:
    place: str
    names: tuple[str, ...]
    year: int
    citation: str
    hov_code: str
    current: tuple[tuple[str, str], ...]


# Factual citations to individual HOV entries, verified 2026-12-05 against
# the relaunched ISGV edition. These references carry no HOV database export.
ATTESTATIONS = (
    Attestation("Bautzen", ("Budusin",), 1002, "Thietmar, Chronik lib. V, cap. 9", "23007",
                (("Bautzen", "municipality"), ("Bautzen", "town"))),
    Attestation("Bautzen", ("Budissin",), 1245, "DA Bautzen U Reg. I, Nr. 12", "23007",
                (("Bautzen", "municipality"), ("Bautzen", "town"))),
    Attestation("Dresden-Altstadt", ("Dresdene",), 1206, "CDS II 1 Nr. 74", "8044",
                (("Dresden-Altstadt", "district"), ("Altstadt", "district"))),
    Attestation("Leipzig", ("Libzi",), 1015, "Thietmar, Chronik lib. VII, cap. 25", "4105",
                (("Leipzig", "municipality"), ("Leipzig", "town"))),
    Attestation("Schirgiswalde", ("Scherigiswalde",), 1376, "DA Bautzen U Reg. X, Nr. 7", "23253",
                (("Schirgiswalde", "district"), ("Schirgiswalde", "town"))),
)


def _name_key(value):
    plain = "".join(
        character for character in unicodedata.normalize("NFKD", value.casefold())
        if not unicodedata.combining(character)
    )
    return " ".join(re.findall(r"[^\W_]+", plain))


def _current_area(index, entry):
    if index is None:
        return None
    for title, role in entry.current:
        candidates = [
            area for area, match in index.matches(title, 24)
            if match == "name" and area.role == role
            and _name_key(area.title) == _name_key(title)
            and any(_name_key(parent) in {"sachsen", "saxony"} for parent in area.parents)
            and (title != "Altstadt" or any(_name_key(parent) == "dresden" for parent in area.parents))
        ]
        if len(candidates) == 1:
            return candidates[0].link()
        if candidates:
            return None
    return None


def historical_names(query, current_index):
    key = _name_key(query)
    for ending in (" sachsen", " saxony"):
        key = key.removesuffix(ending)
    if len(key) < 3:
        return []
    items = []
    for entry in ATTESTATIONS:
        forms = tuple(name for name in entry.names if _name_key(name).startswith(key))
        if (not forms and not _name_key(entry.place).startswith(key)
                and all(_name_key(title) != key for title, _ in entry.current)):
            continue
        area = _current_area(current_index, entry)
        for name in forms or entry.names:
            item = {
                "name": name, "attestedYear": entry.year, "place": entry.place,
                "citation": entry.citation, "sourceUrl": f"https://hov.isgv.de/{entry.hov_code}",
            }
            if area:
                item["areaUrl"] = area["url"]
            items.append(item)
    return items


def register_historical_geography(
    app, current_area_index, archive_path=None, *,
    transylvania_archive_path=None, regis_archive_path=None, spain_archive_path=None,
    spain_municipal_archive_path=None, halc_archive_path=None, dependency_archive_path=None,
    analysis_archive_path=None, reference_style_url=None,
):
    from .historical_boundary_registry import HistoricalBoundaryRegistry
    from .historical_dependencies import dependency_region
    from .historical_europe_states import european_states_region

    package = app.extensions.get("historical_archive_package")

    path = Path(archive_path or os.environ.get("NAVIGATOR_VG_HIST_ARCHIVE")
                or Path(__file__).with_name("vg-hist-geography.zip"))
    transylvania_path = Path(
        transylvania_archive_path or os.environ.get("NAVIGATOR_TRANSYLVANIA_HIST_ARCHIVE")
        or Path(__file__).with_name("transylvania-historical-geography.zip")
    )
    germany_credit = {
        **BOUNDARY_CREDIT,
        "edition": "VG-Hist 2026-01",
        "url": "https://gdz.bkg.bund.de/index.php/default/digitale-geodaten/verwaltungsgebiete/verwaltungsgebiete-historisch-vg-hist.html",
    }
    germany = BoundaryRegion(
        "germany", "Germany", "present-day-germany", (5.75, 47.15, 15.15, 55.1), path,
        {
            year: BoundarySlice(year, boundary_date(year), boundary_date(year), "day", "district",
                                BOUNDARY_VERSION, germany_credit)
            for year in range(BOUNDARY_FIRST_YEAR, BOUNDARY_LAST_YEAR + 1)
        },
        title_de="Deutschland",
        scope=(
            "Districts and independent cities in present-day Germany. 31 December through 2025, then 1 January 2026.",
            "Kreise und kreisfreie Städte im heutigen Deutschland. Stichtag 31. Dezember bis 2025, danach 1. Januar 2026.",
        ),
    )
    transylvania = BoundaryRegion(
        "southern-transylvania", "Southern Transylvania", "south-central-transylvania",
        (23.10, 45.30, 26.10, 46.55), transylvania_path,
        {
            1848: BoundarySlice(1848, "1848", "c. 1848", "approximate-year", "jurisdiction",
                                TRANSYLVANIA_VERSION, TRANSYLVANIA_1848_CREDIT),
            1930: BoundarySlice(1930, "1930", "1930", "year", "county-and-district",
                                TRANSYLVANIA_VERSION, TRANSYLVANIA_1930_CREDIT),
        },
        (
            {
                "year": 1876,
                "label": "Hungarian county reorganisation",
                "labelDe": "Ungarische Komitatsreform",
                "sourceUrl": "https://www.kshkonyvtar.hu/article/56/959/helysegnevtarak",
            },
            {
                "year": 1910,
                "label": "Rieger organ documented at Reußmarkt",
                "labelDe": "Rieger-Orgel in Reußmarkt belegt",
                "sourceUrl": "https://orgeldatei.evang.ro/en/organs/1388-reussmarkt-miercurea-sibiului-szerdahely",
            },
            {
                "year": 1926,
                "label": "Romanian administrative unification takes effect",
                "labelDe": "Die rumänische Verwaltungsvereinheitlichung tritt in Kraft",
                "sourceUrl": "https://rohgis.ro/judete_plasi_1930/",
            },
        ),
        title_de="Südliches Siebenbürgen",
        scope=(
            "Selected jurisdictions around 1848 and Romanian counties and districts in 1930.",
            "Ausgewählte Verwaltungsgebiete um 1848 sowie rumänische Kreise und Bezirke 1930.",
        ),
    )
    europe = BoundaryRegion(
        "europe", "Europe · REGIS", "regis-European-coverage", (-26.0, 32.5, 37.5, 71.9),
        Path(regis_archive_path or os.environ.get("NAVIGATOR_REGIS_ARCHIVE")
             or Path(__file__).with_name("regis-europe-geography.zip")),
        {
            year: BoundarySlice(
                year, f"{year}/{last}" if last else str(year), f"{year}–{last}" if last else str(year),
                "year-range" if last else "year", "state-and-region", REGIS_VERSION, REGIS_CREDIT, last,
            ) for year, last in REGIS_EDITIONS.items()
        },
        title_de="Europa · REGIS",
        scope=(
            "Historical states and statistical or administrative regions. Coverage varies by date. Russia and Türkiye lack national coverage, and Ukraine, Belarus and Moldova have gaps. Ranges can combine sources from different years.",
            "Historische Staaten sowie statistische und administrative Gebiete. Die Abdeckung variiert je nach Datum. Für Russland und die Türkei fehlen landesweite Daten, für die Ukraine, Belarus und Moldau bestehen Lücken. Zeitspannen können Quellen aus unterschiedlichen Jahren zusammenfassen.",
        ),
    )
    spain = BoundaryRegion(
        "spain", "Spain · Census boundaries", "spanish-census-coverage", (-19.0, 27.1, 4.5, 44.1),
        Path(spain_archive_path or os.environ.get("NAVIGATOR_SPAIN_HIST_ARCHIVE")
             or Path(__file__).with_name("spain-census-geography.zip")),
        {
            year: BoundarySlice(year, str(year), str(year), "year",
                                "province-and-judicial-district" if year in SPAIN_DISTRICT_YEARS else "province",
                                SPAIN_VERSION, SPAIN_CREDIT)
            for year in SPAIN_YEARS
        },
        title_de="Spanien · Volkszählungsgrenzen",
        scope=(
            "Provinces as reconstructed for the 1900–2001 censuses. Judicial districts are available in 1900–1930. Boundaries are approximate.",
            "Für die Volkszählungen 1900–2001 rekonstruierte Provinzen. Gerichtsbezirke sind für 1900–1930 verfügbar. Die Grenzen sind Annäherungen.",
        ),
    )
    spanish_municipal_path = Path(
        spain_municipal_archive_path or (package.archive_path("spain-municipal") if package else None)
        or os.environ.get("NAVIGATOR_SPAIN_MUNICIPAL_ARCHIVE")
        or Path(__file__).with_name("spain-municipal-geography.zip")
    )
    low_countries = BoundaryRegion(
        "low-countries", "Low Countries · c. 1500", "halc-low-countries",
        (0.53, 48.54, 8.36, 54.03),
        Path(halc_archive_path or os.environ.get("NAVIGATOR_HALC_ARCHIVE")
             or Path(__file__).with_name("low-countries-geography.zip")),
        {1500: BoundarySlice(1500, "1500", "c. 1500", "approximate-year", "jurisdiction", HALC_VERSION, HALC_CREDIT)},
        title_de="Historische Niederlande · um 1500",
        scope=(
            "Circa-1500 jurisdictions reconstructed in the Historical Atlas of the Low Countries, including the territories of present-day Belgium, the Netherlands and Luxembourg. The map also shows areas of divided or contested authority recorded by the atlas.",
            "Rekonstruierte Herrschaftsgebiete um 1500 aus dem Historischen Atlas der Niederlande. Die Karte umfasst das Gebiet des heutigen Belgiens, der heutigen Niederlande und Luxemburgs und zeigt auch die im Atlas belegten Gebiete mit geteilter oder umstrittener Herrschaft.",
        ),
    )
    registry = HistoricalBoundaryRegistry((
        germany, transylvania, europe, european_states_region(), low_countries, spain,
        *_spanish_municipal_regions(spanish_municipal_path), dependency_region(dependency_archive_path),
    ), package, analysis_archive_path=analysis_archive_path)
    app.extensions["historical_boundary_registry"] = registry

    @app.get("/api/map/historical-geography")
    def public_historical_geography():
        if request.args:
            return jsonify({"error": "invalid_historical_geography_query"}), 400
        catalogues = app.extensions.get("historical_catalogues")
        pod = app.extensions.get("historical_pod_version")
        response = jsonify({
            "regions": registry.describe(),
            "basis": "historical-boundaries-only",
            **({"catalogue": catalogues.active.edition} if catalogues else {}),
            **({"pod": pod} if pod else {}),
            **({"referenceStyleUrl": reference_style_url} if reference_style_url else {}),
        })
        response.cache_control.public = True
        response.cache_control.max_age = 300
        response.add_etag(weak=True)
        return response.make_conditional(request)

    @app.get("/api/map/historical-geography/<region_id>/<slice_id>.geojson")
    def public_historical_geography_slice(region_id, slice_id):
        arguments = request.args
        versions = arguments.getlist("version")
        if set(arguments) != {"version"} or len(versions) != 1 or not versions[0]:
            return jsonify({"error": "invalid_historical_boundary_slice"}), 400
        if not re.fullmatch(r"[0-9]{4}", slice_id):
            return jsonify({"error": "historical_boundary_slice_not_found"}), 404
        entry = registry.lookup(region_id, int(slice_id), versions[0])
        if entry is None:
            return jsonify({"error": "historical_boundary_slice_not_found"}), 404
        region, edition = entry
        return _boundary_response(region.archive_path, edition, pinned=True)

    @app.get("/api/map/historical-geography/<region_id>/<slice_id>/features")
    def historical_boundary_features(region_id, slice_id):
        from .historical_dependencies import STATUS_VALUES

        args = request.args
        allowed = {"version", "q", "feature", "limit", "offset", "authority", "status"}
        query = args.get("q", "")
        feature = args.get("feature")
        version = args.get("version")
        authority, status = args.get("authority"), args.get("status")
        if (set(args) - allowed or any(len(args.getlist(key)) != 1 for key in args)
                or not version or len(version) > 80 or not re.fullmatch(r"[0-9]{4}", slice_id)
                or len(query) > 100 or (feature is not None and not 1 <= len(feature) <= 160)
                or (authority is not None and not re.fullmatch(r"[0-9]{1,6}", authority))
                or (status is not None and status not in STATUS_VALUES)
                or ((authority or status) and (feature is not None or region_id != "colonial-territories"))):
            return jsonify({"error": "invalid_historical_geography_query"}), 400
        try:
            limit, offset = int(args.get("limit", 16)), int(args.get("offset", 0))
        except ValueError:
            return jsonify({"error": "invalid_historical_geography_query"}), 400
        if not 1 <= limit <= 32 or not 0 <= offset <= 100000:
            return jsonify({"error": "invalid_historical_geography_query"}), 400
        year = int(slice_id)
        result = (registry.evidence(region_id, year, version, feature) if feature is not None
                  else registry.search(region_id, year, version, query, limit, offset, authority=authority, status=status))
        if result is None:
            return jsonify({"error": "historical_boundary_feature_not_found"}), 404
        response = jsonify(result)
        response.cache_control.public = True
        response.cache_control.max_age = 86400
        response.add_etag()
        return response.make_conditional(request)

    @app.get("/api/areas/historical-names")
    def public_historical_names():
        query = request.args.get("q", "")
        if set(request.args) - {"q"} or len(request.args.getlist("q")) > 1 or len(query) > 80:
            return jsonify({"error": "invalid_historical_name_query"}), 400
        return jsonify({
            "items": historical_names(query, current_area_index()),
            "source": "Historisches Ortsverzeichnis von Sachsen (ISGV)",
            "edition": "2025 relaunch",
            "accessed": "2026-12-05",
            "coverage": "selected-name-attestations",
        })

    @app.get("/api/map/historical-boundaries")
    def public_historical_boundaries():
        issued = registry.lookup("germany", BOUNDARY_FIRST_YEAR, BOUNDARY_VERSION)
        members = _archive_members(issued[0].archive_path if issued else path)
        available = all(germany.slices[year].member in members for year in (BOUNDARY_FIRST_YEAR, BOUNDARY_LAST_YEAR))
        response = jsonify({
            "available": available,
            "version": BOUNDARY_VERSION,
            "minYear": BOUNDARY_FIRST_YEAR,
            "maxYear": BOUNDARY_LAST_YEAR,
            "latestDate": boundary_date(BOUNDARY_LAST_YEAR),
            "level": "district",
            "extent": "present-day-germany",
            "basis": "historical-boundaries-only",
            "credit": BOUNDARY_CREDIT,
        })
        response.cache_control.public = True
        response.cache_control.max_age = 300
        return response

    @app.get("/api/map/historical-boundaries.geojson")
    def public_historical_boundary_slice():
        arguments = request.args
        year_value = arguments.get("year", "")
        version = arguments.get("version")
        if (set(arguments) - {"year", "version"} or any(len(arguments.getlist(key)) != 1 for key in arguments)
                or not re.fullmatch(r"[0-9]{4}", year_value) or version not in {None, BOUNDARY_VERSION}):
            return jsonify({"error": "invalid_historical_boundary_slice"}), 400
        year = int(year_value)
        if not BOUNDARY_FIRST_YEAR <= year <= BOUNDARY_LAST_YEAR:
            return jsonify({"error": "historical_boundary_year_outside_coverage"}), 400
        issued = registry.lookup("germany", year, BOUNDARY_VERSION)
        if issued is None:
            return jsonify({"error": "historical_boundaries_unavailable"}), 503
        region, edition = issued
        return _boundary_response(region.archive_path, edition, pinned=bool(version))

    return registry
