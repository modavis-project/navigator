"""Read exact analytical polygons independently of map display simplification."""

from functools import lru_cache
import hashlib
import json
import re
from zipfile import ZipFile

from shapely import from_wkb, to_wkb

from .historical_dependencies import REGION as DEPENDENCY_REGION
from .historical_geography import ARCHIVE_READ_ERRORS


DEFAULT_ANALYSIS_EDITION = "historical-polygons-2026-12-v1"
SOURCE_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,159}")
GEOMETRY_DIGEST = re.compile(r"[a-f0-9]{64}")


def _read(archive, member, limit):
    info = archive.getinfo(member)
    if not 0 < info.file_size <= limit:
        raise ValueError("Historical analysis member exceeds its delivery limit")
    return archive.read(info)


@lru_cache(maxsize=8)
def _index(path, edition):
    try:
        with ZipFile(path) as archive:
            source = json.loads(_read(archive, f"{edition}/source.json", 256 * 1024))
            entries = json.loads(_read(archive, f"{edition}/index.json", 4 * 1024 * 1024))
    except ARCHIVE_READ_ERRORS:
        return {}, {}
    return (source, entries) if source.get("version") == edition else ({}, {})


def _valid_polygon(data):
    geometry = from_wkb(data, on_invalid="ignore")
    return (geometry if geometry is not None and geometry.geom_type in {"Polygon", "MultiPolygon"}
            and geometry.is_valid and not geometry.is_empty else None)


def _source_credit(meta):
    return {key: meta[key] for key in ("sourceUrl", "sourceSha256", "credit", "attributesUrl", "attributesSha256",
                                     "geometryBasis") if key in meta}


def source_polygon(region, slice_, feature, evidence, *, display_path, analysis_sources, transylvania_path,
                   requested_edition=None):
    if not SOURCE_ID.fullmatch(feature):
        return None
    try:
        if region == DEPENDENCY_REGION:
            if evidence.get("analysisAvailable") is False or (requested_edition is not None and requested_edition != slice_.version):
                return None
            with ZipFile(display_path) as archive:
                metadata = json.loads(_read(archive, f"{slice_.version}/source.json", 256 * 1024))
                if metadata.get("version") != slice_.version:
                    return None
                content = _read(archive, f"{slice_.version}/analysis/{feature}.wkb", 8 * 1024 * 1024)
                polygon = _valid_polygon(content)
            basis = _source_credit(metadata)
            if evidence.get("sourceCredit"):
                credit = evidence["sourceCredit"]
                basis = {"credit": credit, "sourceUrl": credit["url"],
                         **{key: evidence[key] for key in ("sourceSha256", "dateSourceUrl") if key in evidence}}
            else:
                basis["credit"] = {**basis["credit"], "simplified": False}
            provenance = {key: evidence[key] for key in ("sourceStatus", "authorityCode", "authorityName", "boundaryDefined",
                                                         "sourceCode", "sourceRow", "sourceLayer") if key in evidence}
            return (polygon, {**basis, **provenance, "analysisEdition": slice_.version,
                              "geometrySha256": hashlib.sha256(content).hexdigest(),
                              "validFrom": max(evidence["validFrom"], evidence.get("geometryValidFrom", evidence["validFrom"])),
                              "validThrough": min(evidence["validTo"], evidence.get("geometryValidTo", evidence["validTo"]))}) if polygon is not None else None
        if region == "southern-transylvania" and transylvania_path:
            from .historical_area_research import ANALYSIS_VERSION, analysis_polygon

            if requested_edition is not None and requested_edition != ANALYSIS_VERSION:
                return None
            polygon = analysis_polygon(transylvania_path, slice_.version, slice_.year, feature)
            if polygon is not None:
                with ZipFile(transylvania_path) as archive:
                    source = json.loads(_read(archive, f"{ANALYSIS_VERSION}/source.json", 256 * 1024))
                metadata = source[str(slice_.year)]
                return polygon, {**_source_credit(metadata), "sourceUrl": metadata.get("sourceUrl", metadata["credit"]["url"]),
                                 "analysisEdition": ANALYSIS_VERSION,
                                 "geometrySha256": hashlib.sha256(to_wkb(polygon, byte_order=1)).hexdigest(),
                                 **({"sourceMembersSha256": metadata["membersSha256"]} if "membersSha256" in metadata else {})}
        for path, version in analysis_sources:
            version = version or DEFAULT_ANALYSIS_EDITION
            if requested_edition is not None and requested_edition != version:
                continue
            manifest, index = _index(path, version)
            metadata = manifest.get(region, {})
            if metadata.get("displayEdition") != slice_.version:
                continue
            item = index.get(region, {}).get(feature, {})
            digest = item.get("geometrySha256", "")
            if not GEOMETRY_DIGEST.fullmatch(digest):
                continue
            with ZipFile(path) as archive:
                content = _read(archive, f"{version}/polygon/{digest}.wkb", 8 * 1024 * 1024)
                polygon = _valid_polygon(content) if hashlib.sha256(content).hexdigest() == digest else None
            if polygon is not None:
                return polygon, {**_source_credit(metadata), **item, "analysisEdition": version}
    except ARCHIVE_READ_ERRORS:
        return None
    return None
