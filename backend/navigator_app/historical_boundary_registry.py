"""Read exact historical boundary editions from the installed archive package."""

from collections import Counter
from dataclasses import replace
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import unicodedata
from zipfile import ZipFile

from .historical_geography import ARCHIVE_READ_ERRORS, BoundarySlice, _archive_members, boundary_bytes
from .historical_dependencies import (POWER_PROFILES, REGION as DEPENDENCY_REGION, SUPPLEMENTED_VERSION,
                                      VERSION as DEPENDENCY_VERSION)

ARCHIVE_CONTRACT = "modavis.historical-boundary-archive/v1"
VERSION = re.compile(r"[a-z0-9][a-z0-9_.-]{1,79}")
PRECISIONS = {"day", "year", "approximate-year", "year-range"}
FEATURE_FIELDS = ("kind", "level", "sourceCode", "sourceLayer", "sourceRow", "sourceRows", "sourceLevel",
                  "parentName", "parentCode", "nativeKind", "dateLabel", "sourceStatus", "authorityCode",
                  "authorityName", "validFrom", "validTo", "boundaryDefined", "aliases", "sourceCredit",
                  "geometryValidFrom", "geometryValidTo", "boundaryNote", "boundaryNoteDe", "dateSourceUrl",
                  "sourceSha256", "analysisAvailable", "mapBounds")


def _collection(region):
    if region.group == "spain-municipal":
        return region.group
    return "european-states" if region.id == "europe-states" else region.id


@lru_cache(maxsize=32)
def _catalogue(path, version):
    try:
        with ZipFile(path) as archive:
            entry = archive.getinfo(f"{version}/catalogue.json")
            if entry.file_size > 512 * 1024:
                raise ValueError("Historical catalogue metadata is too large")
            data = json.loads(archive.read(entry))
    except KeyError:
        return {}
    if data.get("contract") != ARCHIVE_CONTRACT or data.get("version") != version:
        raise ValueError("Invalid historical archive catalogue")
    return data["regions"]


def _archive_region(region, path, version):
    details = _catalogue(path, version).get(region.id)
    if details is None:
        if not all(item.version == version for item in region.slices.values()):
            raise ValueError(f"Historical archive {version} needs its own catalogue metadata")
        return replace(region, archive_path=path)
    slices = {}
    default_member_group = next(iter(region.slices.values())).member_group
    for item in details["slices"]:
        year, precision = item["year"], item["precision"]
        end = item.get("endYear")
        group = item.get("memberGroup", default_member_group)
        if (type(year) is not int or not 1000 <= year <= 2999 or year in slices or precision not in PRECISIONS
                or (end is not None and (type(end) is not int or not year <= end <= 2999))
                or (group and not re.fullmatch(r"[a-z0-9-]{1,60}", group))):
            raise ValueError("Invalid historical archive slice catalogue")
        credit = {**details.get("credit", {}), **item.get("credit", {})}
        if not {"name", "url", "license", "licenseUrl"}.issubset(credit):
            raise ValueError("A historical boundary edition requires source and licence attribution")
        slices[year] = BoundarySlice(year, item["date"], item["dateLabel"], precision, item["level"], version,
                                    credit, end, group)
    if not slices:
        raise ValueError("A historical archive catalogue requires dated slices")
    return replace(region, archive_path=path, slices=dict(sorted(slices.items())))


def _fold(value):
    deaccented = unicodedata.normalize("NFKD", str(value or "").casefold())
    return "".join(character for character in deaccented if not unicodedata.combining(character))


def _search_labels(item):
    yield from (item.get(field) for field in ("name", "sourceCode", "parentName", "authorityName"))
    aliases = item.get("aliases")
    if isinstance(aliases, list):
        yield from aliases


@lru_cache(maxsize=8)
def _power_profiles(path, version):
    if version == DEPENDENCY_VERSION:
        return POWER_PROFILES
    if version == SUPPLEMENTED_VERSION:
        try:
            with ZipFile(path) as archive, archive.open(f"{version}/source.json") as source:
                data = json.loads(source.read(256 * 1024))
            return data["powerProfiles"] if data.get("version") == version else ()
        except ARCHIVE_READ_ERRORS:
            pass
    return ()


def _feature_evidence(item, region, slice_):
    props, geometry = item.get("properties") or {}, item.get("geometry") or {}
    identifier = props.get("id") or props.get("sourceCode") or props.get("name")
    if not isinstance(identifier, str) or not props.get("name") or not props.get("kind"):
        return None
    return {
        "id": identifier, "name": props["name"],
        "featureRef": {"region": region, "date": str(slice_.year), "edition": slice_.version, "id": identifier},
        "geometryType": geometry.get("type"),
        **{key: props[key] for key in FEATURE_FIELDS if key in props},
    }


class HistoricalBoundaryRegistry:
    def __init__(self, base_regions, package=None, *, analysis_archive_path=None):
        path = analysis_archive_path or os.environ.get("NAVIGATOR_HISTORICAL_ANALYSIS_ARCHIVE")
        sources = []
        if package:
            active = package.archive_path("historical-analysis")
            sources = [(package.archive_path("historical-analysis", version), version)
                       for version in package.editions("historical-analysis")]
            sources.sort(key=lambda source: source[0] != active)
        self.analysis_sources = tuple([*sources, *([(Path(path), None)] if path else [])])
        transylvania = (package.archive_path("transylvania-analysis") if package else None
                       ) or os.environ.get("NAVIGATOR_TRANSYLVANIA_ANALYSIS_ARCHIVE")
        self.transylvania_analysis = Path(transylvania) if transylvania else None
        self.active = {}
        self.retained = {}
        self._editions = {}
        for region in base_regions:
            collection = _collection(region)
            published = next(iter(region.slices.values())).version
            selections = package.editions(collection) if package else ()
            if not selections:
                active, previous = region, []
            else:
                installed = {}
                active_path = package.archive_path(collection)
                for version in selections:
                    if not VERSION.fullmatch(version):
                        raise ValueError("Invalid historical archive edition")
                    path = package.archive_path(collection, version)
                    installed[version] = _archive_region(region, path, version)
                active = next(item for item in installed.values() if item.archive_path == active_path)
                previous = [item for key, item in installed.items() if key != next(iter(active.slices.values())).version]
                if published not in installed and region.archive_path.is_file() and region.archive_path != active_path:
                    previous.append(region)
            self.active[region.id] = active
            self.retained[region.id] = previous
            for record in [active, *previous]:
                for year, slice_ in record.slices.items():
                    self._editions[record.id, year, slice_.version] = (record, slice_)

    def lookup(self, region, year, version):
        return self._editions.get((region, year, version))

    def describe(self):
        paths = {region.archive_path for region, _ in self._editions.values()}
        available = {path: _archive_members(path) for path in paths}
        descriptions = []
        for region in self.active.values():
            current = region.description(available[region.archive_path])
            previous = [
                {**slice_.description(region.id, True), "retained": True}
                for other in self.retained[region.id] for slice_ in other.slices.values()
                if slice_.member in available[other.archive_path]
            ]
            if previous:
                current["retainedSlices"] = previous
            descriptions.append(current)
        return descriptions

    @lru_cache(maxsize=8)
    def features(self, region, year, version):
        item = self.lookup(region, year, version)
        if item is None:
            return None
        record, slice_ = item
        try:
            _, plain, _ = boundary_bytes(record.archive_path, slice_)
            document = json.loads(plain)
            if (document.get("type") != "FeatureCollection" or document.get("date") != slice_.date
                    or document.get("version") != version):
                return None
        except ARCHIVE_READ_ERRORS:
            return None
        records = {}
        for item in document.get("features", ()):
            feature = _feature_evidence(item, region, slice_)
            if feature and (feature["id"] not in records or feature["geometryType"] != "Point"):
                records[feature["id"]] = feature
        return records

    def evidence(self, region, year, version, feature=None):
        entry = self.lookup(region, year, version)
        if entry is None or (features := self.features(region, year, version)) is None:
            return None
        source, slice_ = entry
        if feature is not None and feature not in features:
            return None
        return {
            "region": {"id": source.id, "title": source.title, "titleDe": source.title_de,
                       "scope": source.scope[0] if source.scope else None,
                       "scopeDe": source.scope[1] if source.scope else None, "extent": source.extent},
            "edition": slice_.description(source.id, True),
            "coverage": dict(sorted(Counter(item.get("level", "unspecified") for item in features.values()).items())),
            **({"feature": features[feature]} if feature else {}),
        }

    def search(self, region, year, version, query, limit, offset, *, authority=None, status=None):
        evidence = self.evidence(region, year, version)
        if evidence is None:
            return None
        key = _fold(query.strip())
        records = self.features(region, year, version).values()
        items = [item for item in records if (authority is None or item.get("authorityCode") == authority)
                 and (status is None or item.get("sourceStatus") == status)
                 and (not key or any(key in _fold(label) for label in _search_labels(item)))]
        items.sort(key=lambda item: (not _fold(item["name"]).startswith(key), _fold(item["name"]), item["id"]))
        facets = {}
        if region == DEPENDENCY_REGION:
            collection, _ = self.lookup(region, year, version)
            facets = {"facets": _dependency_facets(records, _power_profiles(collection.archive_path, version))}
        return {**evidence, "items": items[offset:offset + limit], "total": len(items), "offset": offset, "limit": limit,
                **facets}

    @lru_cache(maxsize=24)
    def analytical_geometry(self, region, year, edition, feature, *, analysis_edition=None):
        """Resolve a cited feature against an independently prepared source polygon."""
        from .historical_polygon_sources import source_polygon

        if analysis_edition is not None and not VERSION.fullmatch(analysis_edition):
            return None
        entry = self.lookup(region, year, edition)
        features = self.features(region, year, edition) if entry else None
        evidence = features.get(feature) if features else None
        if not evidence or evidence["geometryType"] not in {"Polygon", "MultiPolygon"}:
            return None
        source, slice_ = entry
        record = source_polygon(region, slice_, feature, evidence, display_path=source.archive_path,
                                analysis_sources=self.analysis_sources,
                                transylvania_path=self.transylvania_analysis, requested_edition=analysis_edition)
        if record is None:
            return None
        polygon, metadata = record
        return polygon, {"basis": "source-resolution-polygon", "region": region, "date": slice_.date,
                         "edition": edition, "featureId": feature, **metadata}


def _dependency_facets(records, profiles):
    authorities = Counter(item["authorityCode"] for item in records if item.get("authorityCode"))
    labels = {item["authorityCode"]: item["authorityName"] for item in records
              if item.get("authorityCode") and item.get("authorityName")}
    labels.update({item["authorityCode"]: item["authorityName"] for item in records
                   if item.get("authorityCode") and item.get("authorityName") and not item.get("sourceCredit")})
    statuses = Counter(item["sourceStatus"] for item in records if item.get("sourceStatus"))
    return {"authorities": [{"code": code, "name": labels.get(code, code), "count": authorities[code]}
                            for code in sorted(authorities, key=lambda code: (labels.get(code, ""), code))],
            "statuses": [{"value": status, "count": count} for status, count in sorted(statuses.items())],
            **({"powerProfiles": profiles} if profiles else {})}
