"""Dated activities, source evidence and separate modern historical-map anchors."""

from functools import lru_cache
import math
import os
from pathlib import Path
from urllib.parse import unquote, urlsplit
from zipfile import ZipFile
import json

from flask import jsonify, request
from shapely import from_wkb
from shapely.geometry import Point

from .db import connect
from .historical_geography import ARCHIVE_READ_ERRORS
from .historical_places import _entity_url, _reference, _valid_arguments
from .movement_projection import _movement_dates, canonical_movement_endpoint
from .public_catalog_context import SCHEMA

ANALYSIS_VERSION = "transylvania-analysis-v1"
ROW_LIMIT = 400
MEMBERSHIP_LIMIT = 200


@lru_cache(maxsize=24)
def analysis_polygon(path, display_edition, year, feature):
    if path is None or display_edition != "nacu-rohgis-transylvania-v1" or year not in (1848, 1930):
        return None
    if not feature.replace("-", "").isalnum():
        return None
    try:
        with ZipFile(path) as archive:
            source = json.loads(archive.read(f"{ANALYSIS_VERSION}/source.json"))
            member = archive.getinfo(f"{ANALYSIS_VERSION}/{year}/{feature}.wkb")
            if source.get("displayEdition") != display_edition or not 0 < member.file_size <= 2 * 1024 * 1024:
                return None
            geometry = from_wkb(archive.read(member), on_invalid="ignore")
    except ARCHIVE_READ_ERRORS:
        return None
    return geometry if geometry is not None and geometry.is_valid and not geometry.is_empty else None


def _catalogued_places(catalogue, area):
    members = {area["id"]}
    for _ in range(len(catalogue.areas)):
        children = {item["id"] for item in catalogue.areas.values() if item.get("parentId") in members}
        if children.issubset(members):
            break
        members.update(children)
    return [place for place in catalogue.places.values() if any(item in members for item in place.get("jurisdictionIds", ()))]


def _catalogue_token(url, prefix):
    path = unquote(urlsplit(url).path)
    return prefix + path.rsplit("/", 1)[-1]


def _same_year(value, year):
    period = _movement_dates(value)
    return bool(value.get("earliest") and value.get("latest") and period and period[0].year == period[1].year == year)


def _qualified_position(endpoint):
    if (endpoint.get("coordinatePrecision") not in {"venue", "exact_venue"}
            or endpoint.get("coordinateFallback") or endpoint.get("approximate")):
        return None
    coordinates = endpoint.get("coordinates")
    if not isinstance(coordinates, (tuple, list)) or len(coordinates) != 2:
        return None
    lon, lat = coordinates
    if (not all(type(n) in (float, int) and math.isfinite(n) for n in coordinates)
            or not -180 <= lon <= 180 or not -90 <= lat <= 90):
        return None
    return [lon, lat]


def _analytic_locations(movements, shape, year):
    if shape is None:
        return {}, False
    results = {}
    west, south, east, north = shape.bounds
    for movement in movements:
        if not _same_year(movement, year) or not (identifier := movement.get("eventMdvsId")):
            continue
        for role in ("origin", "destination"):
            endpoint = canonical_movement_endpoint(movement, role)
            coordinates = _qualified_position(endpoint or {})
            if coordinates is None or not west <= coordinates[0] <= east or not south <= coordinates[1] <= north:
                continue
            position = Point(coordinates)
            if shape.covers(position):
                results.setdefault(identifier, []).append({
                    "role": role, "coordinates": coordinates, "title": endpoint.get("label"),
                    "sourcePath": endpoint.get("sourcePath"), "sourceUrl": endpoint.get("sourceUrl"),
                    "coordinatePrecision": endpoint.get("coordinatePrecision"),
                    "coordinateEvidence": endpoint.get("coordinateEvidence"),
                    "placeUrl": endpoint.get("placeUrl"),
                    "membership": "analytical-interior" if shape.contains(position) else "boundary-uncertain",
                })
                if len(results) >= MEMBERSHIP_LIMIT:
                    return results, True
    return results, False


def _source_event_rows(repo, organ_ids, place_ids, analytic_ids):
    if not any((organ_ids, place_ids, analytic_ids)) or not hasattr(repo, "_event_summary"):
        return [], set(), False
    with connect(repo.settings) as conn:
        rows = conn.execute(f"""
            WITH named_places AS MATERIALIZED (
                SELECT DISTINCT activity_mdvs_id FROM {SCHEMA}.place_assertion
                WHERE place_mdvs_id = ANY(%(places)s::text[]) AND activity_mdvs_id IS NOT NULL
                    AND temporal_scope <> 'current'
            )
            SELECT e.*, o.label AS organ_label, (p.activity_mdvs_id IS NOT NULL) AS documented_place
            FROM {SCHEMA}.documented_event e JOIN {SCHEMA}.organ o ON o.mdvs_id=e.organ_mdvs_id
            LEFT JOIN named_places p ON p.activity_mdvs_id=e.event_id
            WHERE e.organ_mdvs_id=ANY(%(organs)s::text[]) OR e.event_id=ANY(%(events)s::text[])
                OR p.activity_mdvs_id IS NOT NULL
            ORDER BY (e.event_id=ANY(%(events)s::text[])) DESC, (p.activity_mdvs_id IS NOT NULL) DESC, e.event_id
            LIMIT %(limit)s
        """, {"places": list(place_ids), "organs": list(organ_ids), "events": list(analytic_ids),
                "limit": ROW_LIMIT + 1}).fetchall()
    documented = {row["event_id"] for row in rows if row["documented_place"]}
    return [repo._event_summary(row) for row in repo._event_context(rows[:ROW_LIMIT])], documented, len(rows) > ROW_LIMIT


def _evidence_date(value):
    return (value.get("when") or {}).get("start") or (value.get("when") or {}).get("end")


def _research(catalogue, area, boundary, repository, geometry):
    places = _catalogued_places(catalogue, area)
    organ_ids, place_ids = set(), set()
    linked, anchors = [], []
    year = boundary["year"]
    for place in places:
        for link in place.get("links", ()):
            if link["kind"] == "organ":
                organ_ids.add(_catalogue_token(link["url"], "MDVS:ENTY:"))
            if link["kind"] == "place":
                place_ids.add(_catalogue_token(link["url"], "MDVS:LOCN:"))
        for event in place.get("events", ()):
            if not event.get("date", "")[:4].isdigit():
                continue
            linked.append({**_reference(event, catalogue),
                           "id": f"{place['id']}:{event['sourceKey']}:{event['date']}", "membership": "related-locality",
                           "place": {"title": place["title"], "url": _entity_url("place", place["id"])},
                           "boundaryDateMatches": event["date"][:4] == str(year),
                           "relatedRecords": [link for link in place.get("links", ()) if link["kind"] in {"organ", "place"}]})
        if place.get("coordinateBasis") == "settlement-reference-point" and place.get("coordinates"):
            anchors.append({"id": place["id"], "title": place["title"], "coordinates": place["coordinates"],
                            "source": place["coordinateSource"], "basis": "modern-settlement-reference-point"})
    movements = repository.public_relocation_movements() if geometry is not None and hasattr(repository, "public_relocation_movements") else ()
    analytic, analytic_limited = _analytic_locations(movements, geometry, year)
    records, documented, source_limited = _source_event_rows(repository, organ_ids, place_ids, analytic)
    analytical, related = [], []
    for item in records:
        date = _evidence_date(item)
        if not date:
            continue
        summary = {"id": item["id"], "title": item["title"], "date": date, "dateLabel": item["date"],
                   "url": item["pageUrl"], "organ": item["subject"], "participants": item["participants"],
                   "source": item["source"], "temporalClaim": item["when"]}
        if locations := analytic.get(item["id"]):
            analytical.append({**summary, "locations": locations, "membership": "analytical-point-in-boundary"})
        else:
            related.append({**summary, "membership": "documented-locality" if item["id"] in documented else "associated-record",
                            "boundaryDateMatches": date[:4] == str(year)})
    date_key = lambda event: (event.get("date", ""), event["id"])
    return {"documentary": sorted(linked, key=date_key), "analytical": sorted(analytical, key=date_key),
            "relatedActivities": sorted(related, key=date_key), "modernAnchors": anchors,
            "modernAreaLinks": [link for link in area.get("links", ()) if link["kind"] == "area"],
            "limited": source_limited or analytic_limited}


def register_historical_area_research(app, *, catalogues, repository_for, current_pod, analysis_path=None):
    package = app.extensions.get("historical_archive_package")
    path = (analysis_path or (package.archive_path("transylvania-analysis") if package else None)
            or os.environ.get("NAVIGATOR_TRANSYLVANIA_ANALYSIS_ARCHIVE"))
    path = Path(path) if path else None

    @app.get("/api/historical-areas/<identifier>/research")
    def historical_area_research(identifier):
        if not _valid_arguments({"catalogue", "date", "edition", "pod"}):
            return jsonify({"error": "invalid_historical_research_query"}), 400
        catalogue = catalogues.resolve(request.args.get("catalogue"))
        area = catalogue.areas.get(identifier) if catalogue else None
        pod = request.args.get("pod", current_pod)
        repository = repository_for(pod)
        if not area or repository is None:
            return jsonify({"error": "historical_research_edition_not_found"}), 404
        date, edition = request.args.get("date"), request.args.get("edition")
        if not date or not edition:
            return jsonify({"error": "historical_research_requires_boundary_pin"}), 400
        boundary = next((item for item in area["boundaries"] if str(item["year"]) == date and item["version"] == edition), None)
        if not boundary:
            return jsonify({"error": "historical_research_boundary_not_found"}), 404
        geometry = analysis_polygon(path, edition, boundary["year"], boundary["sourceFeatureId"])
        results = _research(catalogue, area, boundary, repository, geometry)
        analysis = ("source-resolution-polygon" if geometry is not None else
                    "linework-only" if area["region"] == "germany" else "analytical-polygon-unavailable")
        response = jsonify({"catalogue": catalogue.edition, "pod": pod, "analysis": analysis,
                            "boundary": {"year": boundary["year"], "date": boundary["date"], "edition": edition,
                                         "region": area["region"], "feature": boundary["sourceFeatureId"],
                                         "precision": boundary["precision"]}, **results})
        response.cache_control.public = True
        response.cache_control.max_age = 300
        response.add_etag()
        return response.make_conditional(request)
