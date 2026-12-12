import csv
import io
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from navigator_app import area_selection_export
from navigator_app.area_selection_export import MAX_EXPORT_RECORDS
from navigator_app.config import Settings
from navigator_app.public_app import create_public_app


def build_client(**capabilities):
    repository = SimpleNamespace(
        assert_ready=lambda: {},
        release_context=lambda: {},
        snapshot_binding=lambda: {
            "publicCoreSha256": "a" * 64, "publicManifestSha256": "b" * 64, "sourceReleaseVersion": "1.6.0",
        },
        **capabilities,
    )
    settings = Settings(uri_release_version="1.6.0", public_base_url="https://navigator.example")
    client = create_public_app(settings, repository=repository).test_client()
    return client, client.get("/api/release-context").json["readSnapshot"]


def test_documented_area_export_preserves_records_without_positions_across_formats():
    area = SimpleNamespace(identifier="locadmin:example")
    items = [
        {"id": "MDVS:ENTY:SITE-1", "title": "Church", "url": "/organs/SITE-1",
         "site": {"id": "mapsite:example", "title": "Venue", "approximate": False, "precision": "venue",
                  "longitude": 10, "latitude": 52, "coordinateSource": "published source"}},
        {"id": "MDVS:ENTY:NO-SITE", "title": "Unlocated organ", "url": "/organs/NO-SITE", "site": None},
    ]

    def area_records(selected, *, limit):
        assert selected is area
        assert limit == MAX_EXPORT_RECORDS
        return {
            "area": {"id": area.identifier, "title": "Example area", "url": "/areas/example"},
            "items": items[:2], "complete": len(items) == 2,
        }

    client, snapshot = build_client(public_areas=SimpleNamespace(
        resolve=lambda identifier: area if identifier == "readable~alias" else None,
        selection_export_records=area_records,
    ))
    args = {"area": "readable~alias", "kind": "area", "snapshot": snapshot}
    path = "/api/map/selection/export"
    response = client.get(path, query_string=args)
    assert response.status_code == 200
    receipt = response.json
    assert receipt["selection"]["scope"]["areaId"] == area.identifier
    assert receipt["recordIds"] == ["MDVS:ENTY:SITE-1", "MDVS:ENTY:NO-SITE"]
    assert receipt["unmappedPositions"] == 1 and receipt["geometryPositions"] == 1
    assert receipt["records"][1]["site"] is None
    geojson = client.get(path, query_string={**args, "format": "geojson"}).json
    assert geojson["features"][1]["geometry"] is None
    assert geojson["features"][1]["properties"]["coordinateState"] == "unmapped"
    assert geojson["metadata"]["selectionSha256"] == receipt["selectionSha256"]
    csv_result = client.get(path, query_string={**args, "format": "csv"})
    located, missing = csv.DictReader(io.StringIO(csv_result.text))
    assert located["site_geometry_state"] == "mapped"
    assert missing["site_geometry_state"] == "unmapped"
    assert not missing["site_longitude"] and not missing["site_latitude"]
    assert missing["selection_sha256"] == receipt["selectionSha256"]
    assert client.get(path + "?kind=area").status_code == 400
    assert client.get(path, query_string={**args, "precision": "exact"}).status_code == 400
    assert client.get(path, query_string={**args, "area": "unknown"}).status_code == 404
    items.append(None)
    assert client.get(path, query_string=args).status_code == 422


def test_area_citations_do_not_read_records():
    area = SimpleNamespace(
        identifier="locadmin:example",
        link=lambda: {"id": "locadmin:example", "title": "Example area", "url": "/areas/example"},
    )

    def unexpected_export(*_args, **_kwargs):
        pytest.fail("A citation must not query or serialize selected records")

    client, snapshot = build_client(
        public_areas=SimpleNamespace(
            resolve=lambda identifier: area if identifier == "readable~alias" else None,
            selection_export_records=unexpected_export,
        ),
    )
    path = "/api/map/selection/export"
    kind = "area"
    response = client.get(path, query_string={
        "kind": kind, "format": "citation", "area": "readable~alias", "snapshot": snapshot,
    })
    assert response.status_code == 200 and response.mimetype == "application/json"
    data = response.json
    assert data["contract"] == "modavis.navigator.public-spatial-selection-citation/v1"
    assert data["selection"]["scope"]["areaId"] == area.identifier
    assert data["dataset"]["version"] == "1.6.0"
    assert data["semanticQuery"]["sha256"] in data["citation"]
    assert "https://doi.org/10.5281/zenodo.22308263" in data["citation"]
    assert "Example area. https://navigator.example/areas/example" in data["citation"]
    assert data["replayUrl"] in data["citation"]
    assert parse_qs(urlsplit(data["replayUrl"]).query) == {
        "area": [area.identifier], "kind": [kind], "partition": ["1"], "format": ["json"], "snapshot": [snapshot],
    }
    assert "records" not in data and "selectionSha256" not in data
    assert "Content-Disposition" not in response.headers
    invalid = client.get(path + "?kind=area&format=citation&area=readable~alias&partition=1")
    assert invalid.status_code == 400


@pytest.mark.parametrize("output", ["json", "csv", "geojson"])
def test_large_area_exports_continue_within_the_same_selection(output, monkeypatch):
    monkeypatch.setattr(area_selection_export, "MAX_EXPORT_RECORDS", 2)
    area = SimpleNamespace(identifier="locadmin:example")
    scoped_area = {"id": area.identifier, "title": "Example area", "url": "/areas/example"}
    ids = ["MDVS:ENTY:ALPHA", "MDVS:ENTY:BRAVO", "MDVS:ENTY:CHARLIE"]
    items = [{"id": identifier, "title": identifier, "url": "/organs/example", "site": None} for identifier in ids]

    def area_records(selected, *, limit, partition=False, after=None):
        assert selected is area
        assert limit == 2
        if not partition:
            assert after is None
            return {"area": scoped_area, "items": [], "complete": False, "next": None}
        if after is None:
            return {"area": scoped_area, "items": items[:2], "complete": False, "next": ids[1]}
        if after == ids[1]:
            return {"area": scoped_area, "items": items[2:], "complete": False, "next": None}
        raise ValueError("Cursor is not an area member")

    client, snapshot = build_client(public_areas=SimpleNamespace(
        resolve=lambda identifier: area if identifier in {"readable~alias", area.identifier} else None,
        selection_export_records=area_records,
    ))
    path = "/api/map/selection/export"
    params = {"area": "readable~alias", "kind": "area", "snapshot": snapshot, "format": output}
    limit = client.get(path, query_string=params)
    assert limit.status_code == 422 and limit.json["limit"] == 2
    partition_url = limit.json["partitionUrl"]
    assert parse_qs(urlsplit(partition_url).query)["area"] == [area.identifier]

    first = client.get(partition_url)
    assert first.status_code == 200
    assert first.headers["Link"].endswith('; rel="next"')
    next_url = first.headers["Link"].split(">", 1)[0].removeprefix("<")
    assert parse_qs(urlsplit(next_url).query)["after"] == [ids[1]]
    last = client.get(next_url)
    assert last.status_code == 200 and "Link" not in last.headers
    assert first.headers["X-Selection-SHA256"] != last.headers["X-Selection-SHA256"]

    def receipt_rows(response):
        if output == "csv":
            rows = list(csv.DictReader(io.StringIO(response.text)))
            assert all(row["complete"] == "false" and row["replay_url"] for row in rows)
            return [row["record_id"] for row in rows]
        result = response.json["metadata"] if output == "geojson" else response.json
        assert result["complete"] is False
        assert result["selection"]["partition"]["order"] == "organ-mdvs-id-bytewise"
        assert "partition=1" in result["replayUrl"]
        return result["recordIds"]

    assert receipt_rows(first) + receipt_rows(last) == ids
    assert client.get(path, query_string={**params, "partition": "1", "after": "MDVS:ENTY:OTHER"}).status_code == 400
    assert client.get(path, query_string={**params, "after": ids[1]}).status_code == 400
    no_snapshot = {key: value for key, value in params.items() if key != "snapshot"}
    assert client.get(path, query_string={**no_snapshot, "partition": "1", "after": ids[1]}).status_code == 400


def test_external_venue_reports_preserve_pinned_query_and_record_hashes(monkeypatch):
    area = SimpleNamespace(identifier="locadmin:example")
    organ_id = "MDVS:ENTY:FTJR-30J3-3"
    result = {
        "area": {"id": area.identifier, "title": "Example area", "url": "/areas/example"},
        "items": [{"id": organ_id, "title": "Recorded venue", "url": "/organs/FTJR-30J3-3", "site": None}],
        "complete": True,
    }
    client, snapshot = build_client(public_areas=SimpleNamespace(
        resolve=lambda identifier: area,
        selection_export_records=lambda selected, limit: result,
    ))
    args = {"area": area.identifier, "kind": "area", "snapshot": snapshot}
    path = "/api/map/selection/export"
    current = client.get(path, query_string=args).json
    assert current["venueReports"][organ_id]["year"] == 1945
    assert "venueReport" not in current["records"][0]
    monkeypatch.setattr(area_selection_export, "venue_report", lambda *args: {})
    original = client.get(path, query_string=args).json
    assert "venueReports" not in original
    for field in ("records", "semanticQuery", "selectionSha256", "citation"):
        assert current[field] == original[field]
