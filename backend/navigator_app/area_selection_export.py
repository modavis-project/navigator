"""Cite and export bounded selections of documented area members."""

import csv
import hashlib
import io
import json
import math
import re
from urllib.parse import urlencode, urljoin

from flask import Response, jsonify, request

from .public_query_identity import MAX_SEARCH_TEXT_LENGTH, semantic_query_identity
from .research_selection_snapshot import AreaSelectionSnapshots, MapSnapshotUnavailable
from .uri_policy import UriPolicy
from .venue_evidence import venue_report


CONTRACT = "modavis.navigator.public-spatial-selection/v1"
MAX_EXPORT_RECORDS = 1000
CRS = "OGC:CRS84 [longitude, latitude]"
POD_CITATIONS = {"1.6.0": {"doi": "10.5281/zenodo.22308263", "creator": "Ukolov, Dominik", "year": 2026}}
_PARAMETERS = {"kind", "area", "format", "partition", "after", "snapshot"}


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _position(values):
    if (not isinstance(values, (tuple, list)) or len(values) != 2
            or any(isinstance(value, bool) for value in values)):
        return None
    try:
        lon, lat = map(float, values)
    except (TypeError, ValueError, OverflowError):
        return None
    if math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90:
        return [lon, lat]
    return None


def _public_link(base_url, value):
    if not isinstance(value, str):
        return None
    if value.startswith("/") and not value.startswith("//"):
        return urljoin(base_url, value)
    return value if value.startswith(("https://", "http://")) else None


def _area_scope(area, base_url):
    return {
        "scope": {
            "kind": "documented_area_membership", "areaId": area["id"], "areaTitle": area["title"],
            "areaUrl": _public_link(base_url, area["url"]), "areaType": area.get("type"),
            "areaContext": area.get("context"),
        },
        "coordinateScope": "all",
        "recordSearch": None,
        "catalogueFilters": {},
        "countUnit": "distinct documented organ record",
        "locationRule": "Up to one matching public site per organ record. The selection prefers the primary marker layer, "
                        "then source-grid evidence over a locality anchor in the approximate layer, then stable site ID.",
        "temporalScope": "Documented current locations in the POD. No present condition is inferred.",
        "coverageScope": "Documented current area membership, including records without a mapped position here.",
    }


def _area_records(items, base_url):
    rows = []
    for entry in items:
        site = entry["site"]
        rows.append({
            "id": entry["id"], "title": entry["title"], "recordUrl": _public_link(base_url, entry["url"]),
            "site": {
                "id": site["id"], "title": site["title"], "approximate": site["approximate"],
                "coordinatePrecision": site["precision"], "coordinateSource": site.get("coordinateSource"),
                **{key: site[key] for key in ("coordinateFallback", "coordinateApproximate", "positionAccuracy")
                   if key in site},
                "coordinates": _position([site.get("longitude"), site.get("latitude")]),
            } if site else None,
        })
    return rows


def _selection_provenance(selection, binding, settings, read_snapshot, selection_snapshot):
    policy = UriPolicy.from_settings(settings)
    source_version = binding.get("sourceReleaseVersion") or settings.public_source_release_version or settings.uri_release_version
    source_policy = UriPolicy.for_release(source_version, dataset_uri=policy.dataset_uri)
    pod = POD_CITATIONS.get(source_version, {})
    version_doi = pod.get("doi")
    dataset = {
        "title": "MODAVIS Pipe Organ Dataset", "version": source_version, "versionDoi": version_doi,
        "creator": pod.get("creator"), "publicationYear": pod.get("year"),
        "versionUri": source_policy.dataset_version_uri, "navigatorReleaseVersion": policy.release_version,
        "readerPublicationState": policy.publication_state, "readSnapshot": read_snapshot,
        **({"selectionSnapshot": selection_snapshot} if selection_snapshot else {}),
        "binding": {key: binding[key] for key in ("publicCoreSha256", "publicManifestSha256", "identifierLedgerSha256")
                    if binding.get(key)},
    }
    durable_dataset = dataset
    durable_selection = selection
    if selection_snapshot:
        durable_dataset = {key: value for key, value in dataset.items() if key != "readSnapshot"}
        durable_selection = {key: value for key, value in selection.items() if key != "partition"}
    identity = semantic_query_identity("/api/areas/<identifier>", durable_selection, bindings={"POD": durable_dataset}, method=CONTRACT)
    return dataset, identity


def _citation_text(dataset, selection):
    reference = f"MODAVIS Pipe Organ Dataset (POD) {dataset['version']}."
    if dataset["versionDoi"]:
        reference = f"{dataset['creator']} ({dataset['publicationYear']}). {reference} Zenodo. https://doi.org/{dataset['versionDoi']}."
    area = selection["scope"]
    return f"{reference} MODAVIS Navigator area map selection. {area['areaTitle']}. {area['areaUrl']}."


def _replay_url(area_id, snapshot, public_base_url, *, partitioned):
    params = {"kind": "area", "format": "json", "area": area_id}
    if snapshot:
        params["snapshot"] = snapshot
        if partitioned:
            params["partition"] = "1"
    return _public_link(public_base_url, f"/api/map/selection/export?{urlencode(sorted(params.items()))}")


def _geojson(receipt):
    features = []
    for row in receipt["records"]:
        site = row["site"]
        location = site["coordinates"] if site else None
        properties = {
            "id": row["id"], "title": row["title"], "recordUrl": row["recordUrl"], "role": "site",
            "coordinateState": "mapped" if location is not None else "unmapped",
            **({"venueReport": report} if (report := receipt.get("venueReports", {}).get(row["id"])) else {}),
            "location": {key: value for key, value in site.items() if key != "coordinates"} if site else None,
        }
        features.append({
            "type": "Feature", "id": f"{row['id']}:site",
            "geometry": {"type": "Point", "coordinates": location} if location is not None else None,
            "properties": properties,
        })
    return {"type": "FeatureCollection", "features": features,
            "metadata": {key: value for key, value in receipt.items() if key != "records"}}


def _csv_location(location):
    location = location or {}
    coordinates = location.get("coordinates")
    return (
        location.get("id"), location.get("title"),
        *(coordinates or (None, None)), location.get("coordinatePrecision"),
        location.get("approximate"), "mapped" if coordinates is not None else "unmapped",
    )


def _csv_cell(value):
    return "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value

def _csv(receipt):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    dataset = receipt["dataset"]
    prefix = (receipt["selectionSha256"], dataset["version"], dataset["versionDoi"],
              dataset["readSnapshot"], str(receipt["complete"]).lower(), _canonical(receipt["selection"]))
    writer.writerow((
        "selection_sha256", "pod_version", "pod_version_doi", "read_snapshot", "complete", "selection_json",
        "record_id", "title", "record_url", "site_id", "site_title", "site_longitude", "site_latitude",
        "site_precision", "site_approximate", "site_geometry_state", "coordinate_source",
        "venue_report", "report_year", "report_source", "selection_snapshot", "replay_url",
    ))
    for row in receipt["records"]:
        values = (row["id"], row["title"], row["recordUrl"], *_csv_location(row["site"]),
                  (row["site"] or {}).get("coordinateSource"),
                  *(receipt.get("venueReports", {}).get(row["id"], {}).get(k) for k in ("kind", "year", "url")),
                  dataset.get("selectionSnapshot"), receipt["replayUrl"])
        writer.writerow([_csv_cell(value) for value in (*prefix, *values)])
    return out.getvalue()


def register_area_selection_export(app, repository, settings, binding, read_snapshot):
    snapshots = AreaSelectionSnapshots.from_binding(binding, settings, read_snapshot)

    @app.get("/api/map/selection/export")
    def public_area_selection_export():
        args = request.args
        if (set(args) - _PARAMETERS
                or any(len(values) != 1 or len(values[0]) > MAX_SEARCH_TEXT_LENGTH for _, values in args.lists())):
            return jsonify({"error": "invalid_map_filter", "detail": "Use one value per supported area filter."}), 400
        output = args.get("format", "json")
        if args.get("kind") != "area" or output not in {"json", "csv", "geojson", "citation"}:
            return jsonify({"error": "invalid_map_export_format"}), 400
        citation_only = output == "citation"
        try:
            snapshot = snapshots.resolve(args.get("snapshot"))
            partition = args.get("partition")
            after = args.get("after")
            if citation_only and {"partition", "after"} & set(args):
                raise ValueError("Cite the whole selection without a download cursor.")
            if partition not in {None, "1"}:
                raise ValueError("Use partition=1 to export an area in parts.")
            if partition and not snapshot:
                raise MapSnapshotUnavailable()
            if after is not None and (not partition or "snapshot" not in args
                                      or not re.fullmatch(r"MDVS:ENTY:[A-Za-z0-9._~-]{1,120}", after)):
                raise ValueError("An area continuation requires its snapshot, partition=1 and a valid record cursor.")
            identifier = args.get("area")
            if not identifier:
                raise ValueError("Provide an area identifier.")
            area = repository.public_areas.resolve(identifier)
            if area is None:
                return jsonify({"error": "area_not_found"}), 404
            if not citation_only:
                kw = {"partition": True, "after": after} if partition else {}
                result = repository.public_areas.selection_export_records(area, limit=MAX_EXPORT_RECORDS, **kw)
        except MapSnapshotUnavailable:
            return jsonify({"error": "dataset_snapshot_not_found"}), 404
        except ValueError as exc:
            return jsonify({"error": "invalid_map_filter", "detail": str(exc)}), 400

        params = dict(kind="area", format=output, area=area.identifier)
        if not citation_only and not partition and not result["complete"]:
            release = settings.public_source_release_version or settings.uri_release_version
            doi = POD_CITATIONS.get(release, {}).get("doi")
            return jsonify({
                "error": "map_selection_too_large", "limit": MAX_EXPORT_RECORDS, "complete": False,
                "partitionUrl": request.path + "?" + urlencode({**params, "snapshot": snapshot, "partition": "1"}) if snapshot else None,
                "offline": {"podVersion": release, "snapshot": snapshot, "download": f"https://doi.org/{doi}" if doi else None,
                            "kind": "area", "query": {"area": area.identifier}, "identity": "organ MDVS identifier",
                            "instructions": "Apply the recorded criteria to the matching POD download and retain source evidence "
                                            "and null coordinates. Deduplicate by the stated identity when combining selections."},
            }), 422

        replay_url = _replay_url(area.identifier, snapshot, settings.public_base_url,
                                 partitioned=citation_only or bool(partition))
        selection = _area_scope(area.link() if citation_only else result["area"], settings.public_base_url)
        if partition:
            following = result["next"]
            selection["partition"] = {"after": after, "next": following, "hasMore": following is not None,
                                      "order": "organ-mdvs-id-bytewise"}
        dataset, identity = _selection_provenance(
            selection, binding, settings, read_snapshot, snapshot if snapshot != read_snapshot else None,
        )
        citation = _citation_text(dataset, selection)
        if citation_only:
            response = jsonify({
                "contract": "modavis.navigator.public-spatial-selection-citation/v1",
                "kind": "area", "dataset": dataset, "selection": selection, "semanticQuery": identity,
                "replayUrl": replay_url, "citation": f"{citation} Query SHA-256 {identity['sha256']}. {replay_url}",
            })
            response.headers["Cache-Control"] = "private, no-store"
            return response

        rows = _area_records(result["items"], settings.public_base_url)
        # Keep external reports outside the pinned POD query and record projections.
        reports = {row["id"]: evidence["venueReport"] for row in rows
                   if (evidence := venue_report(row["id"], dataset["version"]))}
        digest = _digest({"semanticQuery": identity["sha256"], "records": rows})
        locations = sum((row["site"] or {}).get("coordinates") is not None for row in rows)
        receipt = {
            "contract": CONTRACT, "kind": "area", "dataset": dataset, "selection": selection,
            "semanticQuery": identity, "selectionSha256": digest,
            "citation": f"{citation} Selection SHA-256 {digest}. {replay_url}",
            "replayUrl": replay_url, "complete": result["complete"],
            "recordCount": len(rows), "recordIds": [row["id"] for row in rows],
            "geometryPositions": locations, "unmappedPositions": len(rows) - locations,
            "coordinateReference": CRS, "records": rows,
            **({"venueReports": reports} if reports else {}),
        }
        headers = {
            "Content-Disposition": f'attachment; filename="modavis-map-area-{digest[:12]}.{output}"',
            "Cache-Control": "private, no-store", "X-Selection-SHA256": digest,
        }
        if partition and following:
            receipt["nextUrl"] = request.path + "?" + urlencode(
                {**params, "snapshot": snapshot, "partition": "1", "after": following},
            )
            headers["Link"] = f'<{receipt["nextUrl"]}>; rel="next"'
        if output == "csv":
            body, media_type = _csv(receipt), "text/csv"
        elif output == "geojson":
            body, media_type = _canonical(_geojson(receipt)) + "\n", "application/geo+json"
        else:
            body, media_type = _canonical(receipt) + "\n", "application/json"
        return Response(body, mimetype=media_type, headers=headers)
