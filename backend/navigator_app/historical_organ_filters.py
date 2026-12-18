"""Published organ and event evidence within a pinned historical polygon."""

import csv
from collections import Counter, defaultdict
from datetime import date
from functools import lru_cache
import hashlib
import io
import json
import math
import re
from urllib.parse import quote, urlencode

from flask import Response, jsonify, request
from shapely import contains_xy, intersects_xy, prepare

from .area_selection_export import POD_CITATIONS
from .db import connect
from .map_projection import parse_country_code
from .movement_projection import _movement_dates
from .public_areas import SCHEMA, _panel_search_key
from .public_query_cache import BoundedQueryCache
from .public_query_identity import MAX_SEARCH_TEXT_LENGTH, normalize_search_text
from .public_read_cache import public_read_snapshot
from .research_selection_snapshot import (
    MapSnapshotUnavailable, accepts_historical_reader, reviewed_pod_160,
)
from .venue_evidence import HISTORY_DIGEST, historical_status_ids, parse_historical_status, venue_report
from .vocabulary_query import bounded_integer


CONTRACT = "modavis.navigator.historical-organ-selection/v1"
PATH = "/api/map/historical-organ-records"
MAX_CANDIDATES = 80_000
OBSERVATION_LIMIT = 12
VENUE_PRECISIONS = {"venue", "exact_venue"}
ACTIVITY_ROLES = {"origin", "destination", "venue", "activity_site", "installation_site"}
MODES = {"current", "activity"}
PARAMETERS = {"mode", "region", "date", "edition", "feature", "pod", "country", "q",
              "snapshot", "analysis", "geometry", "offset", "limit", "format", "download",
              "historical_status", "history_sha256"}
LATIN_LETTER_FOLD = str.maketrans({"ł": "l", "đ": "d", "ø": "o"})


class AnalysisTooBroad(ValueError):
    """A pinned feature exceeded the bounded candidate scan."""


def _json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _coordinates(longitude, latitude):
    if (type(longitude) not in (int, float) or type(latitude) not in (int, float)
            or not math.isfinite(longitude) or not math.isfinite(latitude)
            or not -180 <= longitude <= 180 or not -90 <= latitude <= 90):
        return None
    return [longitude, latitude]


def _link(kind, identifier):
    prefix = {"organs": "MDVS:ENTY:", "places": "MDVS:LOCN:", "events": ""}[kind]
    return f"/{kind}/{quote(identifier.removeprefix(prefix), safe='-._~')}" if identifier else None


def _source_url(value):
    return value if isinstance(value, str) and value.startswith(("https://", "http://")) else None


def _bounded_options(args):
    if set(args) - PARAMETERS or any(len(values) != 1 for _, values in args.lists()):
        raise ValueError("Use one value per supported historical organ filter.")
    mode, region, year, edition, feature = (args.get(key, "") for key in ("mode", "region", "date", "edition", "feature"))
    if (mode not in MODES or not re.fullmatch(r"[a-z0-9-]{1,60}", region)
            or not re.fullmatch(r"[0-9]{4}", year) or not 1000 <= int(year) <= 2999
            or not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{1,79}", edition)
            or not 0 < len(feature) <= 160):
        raise ValueError("Choose a mode and pin a historical boundary by region, date, edition and feature.")
    analysis_pin, geometry_pin = args.get("analysis"), args.get("geometry")
    if (analysis_pin is not None and not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{1,79}", analysis_pin)
            or geometry_pin is not None and not re.fullmatch(r"[0-9a-f]{64}", geometry_pin)):
        raise ValueError("Use a published analysis edition and geometry checksum.")
    country = parse_country_code(args.get("country"))
    if country and mode != "current":
        raise ValueError("A modern country filter applies only to recorded sites.")
    query = normalize_search_text(args.get("q"))
    if len(query) > MAX_SEARCH_TEXT_LENGTH:
        raise ValueError(f"Organ search is limited to {MAX_SEARCH_TEXT_LENGTH} characters.")
    fmt, download = args.get("format", "json"), args.get("download")
    if fmt not in {"json", "csv"} or download not in {None, "0", "1"}:
        raise ValueError("Choose JSON or CSV output.")
    return {
        "mode": mode, "region": region, "year": int(year), "edition": edition, "feature": feature,
        "country": country, "query": query, "offset": bounded_integer(args, "offset", 0, 0, 1_000_000),
        "limit": bounded_integer(args, "limit", 12, 1, 24), "format": fmt,
        "attachment": download == "1" or fmt == "csv", "analysisPin": analysis_pin, "geometryPin": geometry_pin,
    }


def _positions_sql(*, projected):
    # In the verified 1.6.0 projection every member title equals the canonical
    # organ label. Avoid one random catalogue lookup per rectangle candidate.
    label = "m.title" if projected else "o.label"
    catalogue = "" if projected else f"join {SCHEMA}.organ o on o.mdvs_id = m.organ_mdvs_id"
    return f"""
    select m.organ_mdvs_id, m.source_organ_mdvs_id, {label} as organ_label,
           m.site_group_id, m.coordinate_precision, g.coordinate_fallback, g.longitude, g.latitude
    from {SCHEMA}.map_site_group g
    join {SCHEMA}.map_site_member m using (site_group_id)
    {catalogue}
    where g.longitude between %(west)s and %(east)s and g.latitude between %(south)s and %(north)s
    limit %(candidate_limit)s
    """


CURRENT_POSITIONS_SQL = _positions_sql(projected=False)
PROJECTED_POSITIONS_SQL = _positions_sql(projected=True)

CONFLICTING_POSITIONS_SQL = f"""
    select m.organ_mdvs_id
    from {SCHEMA}.map_site_member m
    join {SCHEMA}.map_site_group g using (site_group_id)
    where m.organ_mdvs_id = any(%(organ_ids)s) and g.coordinate_fallback = 0
      and m.coordinate_precision in ('venue', 'exact_venue')
    group by m.organ_mdvs_id
    having count(distinct m.site_group_id) > 1
"""

POSITION_SOURCES_SQL = f"""
    select m.site_group_id, m.source_organ_mdvs_id, m.title, m.coordinate_precision,
           m.coordinate_source, m.coordinate_state, g.coordinate_fallback, g.longitude, g.latitude,
           evidence.*, s.source_url
    from unnest(%(site_ids)s::text[], %(assertion_ids)s::text[]) chosen(site_group_id, source_organ_mdvs_id)
    join {SCHEMA}.map_site_member m using (site_group_id, source_organ_mdvs_id)
    join {SCHEMA}.map_site_group g using (site_group_id)
    left join lateral (
        select p.assertion_id, p.place_mdvs_id, r.source_location_mdvs_id, p.source_key,
               p.source_record_id, p.row_sha256
        from {SCHEMA}.coordinate_assertion c
        join {SCHEMA}.place_assertion p on p.organ_mdvs_id = c.organ_mdvs_id and p.temporal_scope = 'current'
        join {SCHEMA}.place_route r on r.assertion_id = p.assertion_id and r.route_id = c.place_route_id
        where c.source_organ_mdvs_id = m.source_organ_mdvs_id
        order by p.assertion_id limit 1
    ) evidence on true
    left join {SCHEMA}.source_membership s on s.source_record_id = evidence.source_record_id
"""

EVENT_PLACES_SQL = f"""
    with named_places as materialized (
        select c.event_id, place
        from {SCHEMA}.documented_event_context c
        cross join lateral jsonb_array_elements(c.places_json::jsonb) references_(place)
        where c.places_json <> '[]' and place->>'role' = any(%(roles)s)
    )
    select e.event_id, e.organ_mdvs_id, e.date_values_json, e.source_key, e.source_url,
           e.source_record_id, o.label as organ_label, p.place,
           d.latitude, d.longitude, d.coordinate_source, d.coordinate_state
    from named_places p
    join {SCHEMA}.documented_event e on e.event_id = p.event_id
    join {SCHEMA}.organ o on o.mdvs_id = e.organ_mdvs_id
    left join {SCHEMA}.place_detail d on d.mdvs_id = p.place->>'targetId'
    limit %(candidate_limit)s
"""


def _spatially_related(shape, rows):
    west, south, east, north = shape.bounds
    spatial = [
        row for row in rows
        if row.get("coordinates") is not None
        and west <= row["coordinates"][0] <= east and south <= row["coordinates"][1] <= north
    ]
    if not spatial:
        return
    longitude, latitude = zip(*(row["coordinates"] for row in spatial))
    prepare(shape)
    touches = intersects_xy(shape, longitude, latitude)
    interiors = contains_xy(shape, longitude, latitude)
    for row, touch, interior in zip(spatial, touches, interiors):
        if touch:
            yield row, bool(interior)


def _group_by_organ(rows):
    grouped = {}
    for row in rows:
        identifier = row["organId"]
        record = grouped.setdefault(identifier, {
            "id": identifier, "title": row["organTitle"] or identifier, "url": _link("organs", identifier),
            "observations": [], "evidenceCount": 0,
        })
        record["evidenceCount"] += 1
        if len(record["observations"]) < OBSERVATION_LIMIT:
            record["observations"].append({key: value for key, value in row.items()
                                           if key not in {"organId", "organTitle", "venue", "interval"}})
    return sorted(grouped.values(), key=lambda item: (item["title"].casefold(), item["id"]))


def _current_positions(repo, shape, country):
    names = ("west", "south", "east", "north")
    params = {**dict(zip(names, shape.bounds)), "candidate_limit": MAX_CANDIDATES + 1}
    binding = repo.snapshot_binding() if hasattr(repo, "snapshot_binding") else {}
    sql = PROJECTED_POSITIONS_SQL if reviewed_pod_160(binding) else CURRENT_POSITIONS_SQL
    # A pooled connection's generic plan estimates only a handful of sites
    # even for whole countries. Plan against these bounds and ID counts to
    # avoid thousands of random index probes after a few smaller selections.
    with connect(repo.settings) as conn:
        rows = conn.execute(sql, params, prepare=False).fetchall()
    if len(rows) > MAX_CANDIDATES:
        raise AnalysisTooBroad("Choose a smaller historical area for a complete site count.")
    for row in rows:
        row["coordinates"] = _coordinates(row["longitude"], row["latitude"])
    country_ids = set(repo._public_map_country_assertions(country)) if country else None
    eligible, uncertain = {}, defaultdict(set)
    excluded_country = set()
    for row, interior in _spatially_related(shape, rows):
        identifier, assertion = row["organ_mdvs_id"], row["source_organ_mdvs_id"]
        if country_ids is not None and assertion not in country_ids:
            excluded_country.add(identifier)
        elif not interior:
            uncertain["boundary"].add(identifier)
        elif row["coordinate_fallback"] or row["coordinate_precision"] not in VENUE_PRECISIONS:
            uncertain["approximate"].add(identifier)
        else:
            # Keep just the ordered member keys for paging. The evidence and
            # coordinates of every other match stay out of the response cache.
            item = eligible.setdefault(identifier, {
                "id": identifier, "title": row["organ_label"] or identifier, "members": [],
            })
            item["members"].append((row["site_group_id"], assertion))

    conflicting = set()
    if eligible:
        with connect(repo.settings) as conn:
            conflicting = {row["organ_mdvs_id"] for row in conn.execute(
                CONFLICTING_POSITIONS_SQL, {"organ_ids": sorted(eligible)}, prepare=False,
            ).fetchall()}
    uncertain["conflicting"] = conflicting
    accepted = eligible.keys() - conflicting
    items = sorted((eligible[key] for key in accepted), key=lambda item: (item["title"].casefold(), item["id"]))
    sites = set()
    for item in items:
        sites.update(site for site, _ in item["members"])
        item["evidenceCount"] = len(item["members"])
        item["members"] = sorted(item["members"])[:OBSERVATION_LIMIT]
    uncertain_only = {key: values - accepted for key, values in uncertain.items()}
    return items, {
        "distinctOrganCount": len(items), "qualifyingObservationCount": sum(item["evidenceCount"] for item in items),
        "distinctSiteCount": len(sites),
        "uncertainOrganCount": len(set().union(*uncertain_only.values())),
        "boundaryUncertainOrganCount": len(uncertain_only.get("boundary", ())),
        "approximateOnlyOrganCount": len(uncertain_only.get("approximate", ())),
        "multipleVenuePositionsOrganCount": len(conflicting),
        "excludedByCountryEvidenceOrganCount": len(excluded_country - accepted),
        "scope": "Published site records tested inside the selected historical polygon.",
    }


def _enrich_current_page(repo, page):
    if not page:
        return []
    sites, assertions = zip(*(member for item in page for member in item["members"]))
    with connect(repo.settings) as conn:
        sources = {(row["site_group_id"], row["source_organ_mdvs_id"]): row for row in conn.execute(
            POSITION_SOURCES_SQL, {"site_ids": list(sites), "assertion_ids": list(assertions)},
        ).fetchall()}
    enriched = []
    for item in page:
        observations = []
        for site, assertion in item["members"]:
            source = sources[site, assertion]
            observations.append({
                "title": source["title"], "siteId": site, "coordinateAssertionId": assertion,
                "coordinates": _coordinates(source["longitude"], source["latitude"]),
                "precision": source["coordinate_precision"], "coordinateState": source["coordinate_state"],
                "coordinateSource": source["coordinate_source"], "coordinateFallback": bool(source["coordinate_fallback"]),
                "basis": "documented-current-venue",
                "placeAssertionId": source.get("assertion_id"), "evidenceSha256": source.get("row_sha256"),
                "sourceCollection": source.get("source_key"), "sourceRecordId": source.get("source_record_id"),
                "sourceUrl": _source_url(source.get("source_url")),
                "placeUrl": _link("places", source.get("source_location_mdvs_id") or source.get("place_mdvs_id")),
            })
        enriched.append({"id": item["id"], "title": item["title"], "url": _link("organs", item["id"]),
                         "evidenceCount": item["evidenceCount"], "observations": observations})
    return enriched


def _source_date(value, *, end):
    if type(value) is int and 1 <= value <= 9999:
        return date(value, 12, 31) if end else date(value, 1, 1)
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
    return None


def _event_interval(value):
    if isinstance(value, str):
        value = json.loads(value)
    intervals = []
    for claim in value or ():
        if (not isinstance(claim, dict) or claim.get("approximate") is not False
                or claim.get("kind") not in {"exact", "range"}):
            return None
        lower = _source_date(claim.get("startDate") or claim.get("startYear"), end=False)
        upper = _source_date(claim.get("endDate") or claim.get("endYear"), end=True)
        if not lower or not upper or lower > upper:
            return None
        intervals.append((lower, upper))
    return (min(start for start, _ in intervals), max(end for _, end in intervals)) if intervals else None


def _activity_sources(repo):
    evidence = []
    method = "public_relocation_movements"
    movements = getattr(repo, method)() if hasattr(repo, method) else ()
    for movement in movements:
        identifier, organ_id = movement.get("eventMdvsId"), movement.get("subjectId")
        if not identifier or not organ_id:
            continue
        interval = _movement_dates(movement) if (movement.get("earliest") and movement.get("latest")
                                                   and "approx" not in str(movement.get("temporalCertainty")).casefold()) else None
        for role in ("origin", "destination"):
            endpoint = movement.get(role)
            if not isinstance(endpoint, dict) or not (endpoint.get("label") or endpoint.get("placeId")):
                continue
            point = endpoint.get("coordinates")
            coordinates = _coordinates(*point) if isinstance(point, (list, tuple)) and len(point) == 2 else None
            evidence.append({
                "eventId": identifier, "eventUrl": movement.get("eventUrl") or _link("events", identifier),
                "organId": organ_id, "organTitle": movement.get("subjectLabel"), "role": role,
                "title": endpoint.get("label"), "placeId": endpoint.get("placeId"), "placeUrl": endpoint.get("placeUrl"),
                "coordinates": coordinates, "precision": endpoint.get("coordinatePrecision"),
                "venue": endpoint.get("coordinatePrecision") in VENUE_PRECISIONS and not (
                    endpoint.get("coordinateFallback") or endpoint.get("approximate")),
                "coordinateEvidence": endpoint.get("coordinateEvidence"), "sourcePath": endpoint.get("sourcePath"),
                "sourceUrl": _source_url(endpoint.get("sourceUrl") or movement.get("sourceUrl")),
                "evidenceId": movement.get("evidenceId"), "evidenceUrl": movement.get("evidenceUrl"),
                "interval": interval, "basis": "retained-relocation-endpoint",
            })
    with connect(repo.settings) as conn:
        available = conn.execute(f"""
            select to_regclass('{SCHEMA}.documented_event_context') is not null
               and to_regclass('{SCHEMA}.place_detail') is not null as available
        """).fetchone()["available"]
        rows = conn.execute(EVENT_PLACES_SQL, {
            "roles": sorted(ACTIVITY_ROLES), "candidate_limit": MAX_CANDIDATES + 1,
        }).fetchall() if available else []
    if len(rows) > MAX_CANDIDATES:
        raise AnalysisTooBroad("The published same-event place cohort exceeds the live analysis limit.")
    for row in rows:
        place = row["place"]
        target = place.get("targetId")
        evidence.append({
            "eventId": row["event_id"], "eventUrl": _link("events", row["event_id"]),
            "organId": row["organ_mdvs_id"], "organTitle": row["organ_label"], "role": place["role"],
            "title": place.get("wording"), "placeId": target, "placeUrl": _link("places", target),
            "coordinates": _coordinates(row["longitude"], row["latitude"]),
            "precision": "venue" if row["coordinate_state"] == "exact_venue" else None,
            "venue": row["coordinate_state"] == "exact_venue", "coordinateSource": row["coordinate_source"],
            "coordinateState": row["coordinate_state"], "interval": _event_interval(row["date_values_json"]),
            "sourceCollection": row["source_key"], "sourceRecordId": row["source_record_id"],
            "sourcePath": place.get("evidencePath"), "evidenceSha256": place.get("evidenceSha256"),
            "sourceUrl": _source_url(row["source_url"]), "basis": "explicit-same-event-place-reference",
        })
    return evidence


def _activity_period(year, basis):
    start = _source_date(basis.get("validFrom"), end=False) or _source_date(basis.get("validFromYear"), end=False)
    end = _source_date(basis.get("validThrough"), end=True) or _source_date(basis.get("validThroughYear"), end=True)
    return max(date(year, 1, 1), start or date.min), min(date(year, 12, 31), end or date.max)


def _within_period(interval, period):
    return interval is not None and period[0] <= interval[0] <= interval[1] <= period[1]


def _activity_positions(repo, shape, year, basis):
    period = _activity_period(year, basis)
    evidence = _activity_sources(repo)
    date_matched = [item for item in evidence if _within_period(item["interval"], period)]
    unresolved = {item["eventId"] for item in date_matched if not item["venue"] or item["coordinates"] is None}
    uncertain, definitive, event_places = set(), {}, defaultdict(set)
    for item in date_matched:
        if item["venue"] and item["coordinates"] is not None:
            event_places[(item["eventId"], item["role"])].add(tuple(item["coordinates"]))
    for item, interior in _spatially_related(shape, evidence):
        interval = item["interval"]
        compatible = _within_period(interval, period)
        plausible = interval is None or interval[0] <= period[1] and interval[1] >= period[0]
        role = (item["eventId"], item["role"])
        if not compatible or not interior or not item["venue"] or len(event_places[role]) > 1:
            if plausible:
                uncertain.add(item["eventId"])
            continue
        key = (*role, *item["coordinates"])
        start, end = interval
        definitive.setdefault(key, {**item, "date": start.isoformat() if start == end else str(year),
                                    "startDate": start.isoformat(), "endDate": end.isoformat()})
    observations = sorted(definitive.values(), key=lambda row: (row["eventId"], row["role"], row["coordinates"]))
    items = _group_by_organ(observations)
    events = {item["eventId"] for item in observations}
    event_bases = Counter(item["basis"] for item in observations)
    return items, {
        "distinctOrganCount": len(items), "matchingEventCount": len(events),
        "qualifyingObservationCount": len(observations), "uncertainEventCount": len(uncertain - events),
        "examinedEventCount": len({item["eventId"] for item in evidence}),
        "dateCompatibleEventCount": len({item["eventId"] for item in date_matched}),
        "dateCompatibleUnresolvedVenueEventCount": len(unresolved),
        "evidenceBases": dict(event_bases), "scope": "Published same-event places and retained movement endpoints.",
    }


def _selection(params, basis):
    current = params["mode"] == "current"
    period = _activity_period(params["year"], basis) if not current else None
    return {
        "mode": params["mode"], "country": params["country"], "query": params["query"],
        "geometry": basis, "countUnit": "distinct organ record",
        **({"historicalStatus": params["historical_status"], "historySha256": HISTORY_DIGEST}
           if params.get("historical_status") else {}),
        "locationRule": (
            "Recorded venue coordinates in the interior of the source-resolution historical polygon. "
            "Boundary points, approximate positions, and records with multiple distinct venue positions "
            "are excluded from the count. An optional country code must be documented on the same position route."
            if current else
            "A venue must be explicitly associated with the same event, have qualified coordinates and fall "
            "in the source-resolution polygon interior. Site annotations and historical mentions "
            "without an event-place role are excluded."
        ),
        "dateRule": (
            "The historical boundary date selects the comparison geometry. The recorded coordinates do not establish when the organ was at that site."
            if current else
            "The documented activity interval must fall wholly within the selected boundary's calendar year "
            "and any narrower source validity period. A snapshot comparison does not imply the boundary "
            "applied on every date in that year."
        ),
        **({"activityPeriod": {"start": period[0].isoformat(), "end": period[1].isoformat()}} if period else {}),
        "maxObservationsPerRecord": OBSERVATION_LIMIT,
    }


def _result_counts(coverage, entries, query, offset, limit):
    terms = _panel_search_key(query).translate(LATIN_LETTER_FOLD).split()
    if terms:
        def matches(item):
            name = _panel_search_key(f"{item['title']} {item['id']}").translate(LATIN_LETTER_FOLD)
            return all(term in name for term in terms)

        entries = [item for item in entries if matches(item)]
    return {**coverage, "filteredOrganCount": len(entries)}, entries[offset:offset + limit]


def _csv_value(value):
    return "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value


def _csv(receipt):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(("selection_sha256", "pod_version", "pod_version_doi", "read_snapshot", "feature", "boundary_date",
                     "boundary_edition", "total_matches", "offset", "limit", "organ_id", "organ_title",
                     "organ_url", "evidence_count", "observations_json", "selection_json", "historical_reports_json"))
    header = (receipt["selectionSha256"], receipt["pod"], receipt["dataset"]["versionDoi"], receipt["dataset"]["readSnapshot"],
              receipt["boundary"]["feature"]["id"], receipt["boundary"]["edition"]["date"],
              receipt["boundary"]["edition"]["version"], receipt["total"], receipt["offset"], receipt["limit"])
    selection = _json_text(receipt["selection"])
    for item in receipt["items"]:
        writer.writerow([_csv_value(value) for value in (*header, item["id"], item["title"], item["url"],
                         item["evidenceCount"], _json_text(item["observations"]), selection,
                         _json_text(item.get("venueReport", {}).get("reports", [])))])
    if not receipt["items"]:
        writer.writerow((*header, "", "", "", 0, "[]", selection, "[]"))
    return out.getvalue()


def register_historical_organ_filters(app, *, repository_for, current_pod, current_snapshot):
    cache = BoundedQueryCache(max_entries=32, max_bytes=22 * 1024 * 1024, ttl=1800)
    pages = BoundedQueryCache(max_entries=128, max_bytes=2 * 1024 * 1024, ttl=1800)

    @lru_cache(maxsize=12)
    def dataset_context(pod):
        repository = repository_for(pod)
        if repository is None:
            return None
        binding = repository.snapshot_binding() if hasattr(repository, "snapshot_binding") else {}
        snapshot = current_snapshot if pod == current_pod else public_read_snapshot(binding, repository.settings)
        version = binding.get("sourceReleaseVersion") or pod
        return repository, {
            "version": version, "versionDoi": POD_CITATIONS.get(version, {}).get("doi"),
            "navigatorReleaseVersion": pod, "readSnapshot": snapshot,
            "binding": {key: binding[key] for key in ("publicCoreSha256", "publicManifestSha256", "identifierLedgerSha256")
                        if binding.get(key)},
        }

    @app.get(PATH)
    def public_historical_organ_records():
        try:
            params = _bounded_options(request.args)
        except ValueError as exc:
            return jsonify({"error": "invalid_historical_organ_query", "detail": str(exc)}), 400
        pod = request.args.get("pod", current_pod)
        context = dataset_context(pod)
        if context is None:
            return jsonify({"error": "dataset_release_not_found"}), 404
        repository, dataset = context
        read_snapshot = dataset["readSnapshot"]
        try:
            status = parse_historical_status(request.args, version=dataset["version"])
        except MapSnapshotUnavailable:
            return jsonify({"error": "historical_register_not_found"}), 404
        except ValueError as exc:
            return jsonify({"error": "invalid_historical_organ_query", "detail": str(exc)}), 400
        requested = request.args.get("snapshot")
        if requested is not None and requested != read_snapshot:
            # Old download URLs identify both the exact reader and the
            # analysis geometry. Preserve their original receipt and digest.
            if not (requested and params["analysisPin"] and params["geometryPin"]
                    and request.args.get("pod") == current_pod and (not status or "history_sha256" in request.args)
                    and hasattr(repository, "settings") and hasattr(repository, "snapshot_binding")):
                return jsonify({"error": "dataset_snapshot_not_found"}), 404
            if not accepts_historical_reader(requested, repository.snapshot_binding(), repository.settings):
                return jsonify({"error": "dataset_snapshot_not_found"}), 404
            dataset = {**dataset, "readSnapshot": requested}
        registry = app.extensions.get("historical_boundary_registry")
        pin = tuple(params[key] for key in ("region", "year", "edition", "feature"))
        boundary = registry.evidence(*pin) if registry is not None else None
        if boundary is None:
            return jsonify({"error": "historical_boundary_edition_not_found"}), 404
        analysis = getattr(registry, "analytical_geometry", None)
        analysis_pin = params["analysisPin"]
        geometry = analysis(*pin, **({"analysis_edition": analysis_pin} if analysis_pin else {})) if analysis else None
        if geometry is None or geometry[1].get("basis") != "source-resolution-polygon":
            return jsonify({"error": "historical_analysis_geometry_unavailable", "boundary": boundary}), 422
        shape, basis = geometry
        if params["geometryPin"] and params["geometryPin"] != basis.get("geometrySha256"):
            return jsonify({"error": "historical_analysis_geometry_not_found", "boundary": boundary}), 404
        # Adjacent years can use the same polygon. Only recorded-site
        # membership is independent of the selected date and feature label.
        # Keep the actual edition, dates and provenance on each receipt.
        scope = (pin, basis)
        if params["mode"] == "current" and basis.get("geometrySha256"):
            scope = basis["geometrySha256"]
        key = _json_text((scope, pod, read_snapshot, params["mode"], params["country"]))

        def create_cohort():
            if params["mode"] == "current":
                items, coverage = _current_positions(repository, shape, params["country"])
            else:
                items, coverage = _activity_positions(repository, shape, params["year"], basis)
            return _json_text({"items": items, "coverage": coverage}).encode()

        try:
            payload, cache_state = cache.get_or_create(key, create_cohort)
        except AnalysisTooBroad as exc:
            return jsonify({"error": "historical_analysis_too_broad", "detail": str(exc), "boundary": boundary}), 422
        cohort = json.loads(payload)
        entries = cohort["items"]
        if status:
            # Keep boundary inclusion and date eligibility independent of
            # supplementary evidence, just as for title searches.
            params["historical_status"] = status
            ids = set(historical_status_ids(dataset["version"], status))
            entries = [item for item in entries if (item["id"] in ids) != (status == "unreported")]
        coverage, items = _result_counts(cohort["coverage"], entries, params["query"], params["offset"], params["limit"])
        if params["mode"] == "current" and items:
            # A download or repeated filter with the same ordered member
            # keys needs exactly the same source evidence. Do not retain q.
            page_key = _json_text((pod, read_snapshot, items))
            page, _ = pages.get_or_create(
                page_key, lambda: _json_text(_enrich_current_page(repository, items)).encode(),
            )
            items = json.loads(page)
        selection = _selection(params, basis)
        total = coverage["filteredOrganCount"]
        operands = request.args.to_dict()
        operands.pop("format", None)
        operands.pop("download", None)
        if dataset["readSnapshot"]:
            operands["snapshot"] = dataset["readSnapshot"]
        if basis.get("analysisEdition"):
            operands["analysis"] = basis["analysisEdition"]
        if basis.get("geometrySha256"):
            operands["geometry"] = basis["geometrySha256"]
        operands["pod"] = pod
        if status:
            operands["history_sha256"] = HISTORY_DIGEST
        receipt = {
            "contract": CONTRACT, "items": items, "total": total, "offset": params["offset"], "limit": params["limit"],
            "pod": dataset["version"], "dataset": dataset, "boundary": boundary, "coverage": coverage, "selection": selection,
            "exportUrl": PATH + "?" + urlencode({**operands, "format": "csv"}),
            "jsonExportUrl": PATH + "?" + urlencode({**operands, "download": "1"}),
        }
        digest_fields = {key: receipt[key] for key in ("contract", "items", "total", "offset", "limit", "dataset", "boundary", "selection")}
        digest = hashlib.sha256(_json_text(digest_fields).encode()).hexdigest()
        receipt["selectionSha256"] = digest
        # Keep the POD selection digest independent of supplementary report text.
        receipt["items"] = [{**item, **venue_report(item["id"], dataset["version"])} for item in items]
        response = Response(_csv(receipt), mimetype="text/csv") if params["format"] == "csv" else jsonify(receipt)
        if params["attachment"]:
            response.headers["Content-Disposition"] = f'attachment; filename="modavis-historical-organs-{digest[:12]}.{params["format"]}"'
        response.headers["X-Selection-SHA256"] = digest
        response.headers.add("Server-Timing", f'navigator-geography;desc="{cache_state}"')
        response.cache_control.private = True
        response.cache_control.max_age = 120
        response.set_etag(hashlib.sha256(response.get_data()).hexdigest())
        return response.make_conditional(request)
