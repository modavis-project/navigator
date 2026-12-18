from contextlib import contextmanager
import csv
from datetime import date
import io
import json
from types import SimpleNamespace

from flask import Flask
from shapely.geometry import box

from navigator_app import historical_organ_filters as filters
from navigator_app.config import Settings


POD_160 = {
    "sourceReleaseVersion": "1.6.0", "uriPolicyVersion": "2",
    "publicCoreSha256": "fba89816c5a02c268b559d2b356c712b01e0fd890a11973b8f8e39989506c67e",
    "publicManifestSha256": "375c4afc1f98d6f2d5a9a235225f3794dd75f22173e0271ed7c10b2f7699654d",
    "identifierLedgerSha256": "8be027fddeb9597141ac87b28be028afdced18b1f5423cf9f629673dd8167192",
}


def current_position(identifier, longitude, latitude, *, precision="venue", source=None):
    return {
        "organ_mdvs_id": identifier, "source_organ_mdvs_id": source or identifier,
        "organ_label": f"Organ {identifier}", "title": f"Venue {identifier}",
        "site_group_id": f"site:{longitude}:{latitude}",
        "coordinate_precision": precision, "coordinate_source": "test-evidence",
        "coordinate_state": "exact_venue" if precision == "venue" else "source_grid_cell",
        "coordinate_fallback": precision != "venue", "longitude": longitude, "latitude": latitude,
    }


def test_current_venue_filter_distinguishes_approximation_border_and_conflicting_sites(monkeypatch):
    candidates = [
        current_position("organ:A", 1, 1),
        current_position("organ:A", 1, 1, source="second:A"),
        current_position("organ:B", 0, 1),
        current_position("organ:C", 1, 1),
        current_position("organ:D", 1, 1, precision="source_grid_cell"),
        current_position("organ:E", 1, 1),
        current_position("organ:F", 4, 4),
    ]

    @contextmanager
    def connect(_):
        def execute(sql, params, *, prepare):
            assert prepare is False
            if sql == filters.CURRENT_POSITIONS_SQL:
                assert params["candidate_limit"] == filters.MAX_CANDIDATES + 1
                return SimpleNamespace(fetchall=lambda: candidates)
            assert sql == filters.CONFLICTING_POSITIONS_SQL
            assert params["organ_ids"] == ["organ:A", "organ:C"]
            return SimpleNamespace(fetchall=lambda: [{"organ_mdvs_id": "organ:C"}])

        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(filters, "connect", connect)
    repo = SimpleNamespace(settings=None, _public_map_country_assertions=lambda country: {
        "organ:A", "second:A", "organ:B", "organ:C", "organ:D", "organ:F",
    })
    items, coverage = filters._current_positions(repo, box(0, 0, 2, 2), "PL")
    assert [item["id"] for item in items] == ["organ:A"]
    assert items[0]["evidenceCount"] == 2
    assert coverage["distinctSiteCount"] == 1
    assert coverage["uncertainOrganCount"] == 3
    assert coverage["boundaryUncertainOrganCount"] == coverage["approximateOnlyOrganCount"] == 1
    assert coverage["multipleVenuePositionsOrganCount"] == 1
    assert coverage["excludedByCountryEvidenceOrganCount"] == 1


def test_current_venue_fetches_only_selected_rows_and_reuses_identical_geometry(monkeypatch):
    a = [current_position("A", 1, 1, source=f"source{i:02}") for i in reversed(range(14))]
    b = current_position("B", 1.5, 1)
    queries, pages, activities = [], [], []

    @contextmanager
    def connect(_):
        def execute(sql, params, **kwargs):
            if sql == filters.POSITION_SOURCES_SQL:
                pages.append(params["assertion_ids"])
                members = set(zip(params["site_ids"], params["assertion_ids"]))
                return SimpleNamespace(fetchall=lambda: [row for row in [b, *a] if
                    (row["site_group_id"], row["source_organ_mdvs_id"]) in members])
            if sql == filters.CONFLICTING_POSITIONS_SQL:
                return SimpleNamespace(fetchall=lambda: [])
            queries.append(sql)
            return SimpleNamespace(fetchall=lambda: [b, *a])
        yield SimpleNamespace(execute=execute)

    def activity(repo, polygon, year, basis):
        activities.append(year)
        return [], {}

    monkeypatch.setattr(filters, "connect", connect)
    monkeypatch.setattr(filters, "_activity_positions", activity)
    app = Flask(__name__)
    app.extensions["historical_boundary_registry"] = SimpleNamespace(
        evidence=lambda *pin: {"feature": {"id": pin[-1]}, "edition": {"date": str(pin[1]), "version": pin[2]}},
        analytical_geometry=lambda *pin, **kwargs: (box(0, 0, 2, 2), {
            "basis": "source-resolution-polygon", "geometrySha256": "b" * 64,
            "date": str(pin[1]), "analysisEdition": "source-v1",
        }),
    )
    reader = SimpleNamespace(snapshot_binding=lambda: POD_160,
                             settings=Settings(uri_release_version="1.6.0", uri_publication_state="active"),
                             _public_map_country_assertions=lambda country: {"B"})
    filters.register_historical_organ_filters(
        app, repository_for=lambda pod: reader, current_pod="1.6.0", current_snapshot="snapshot",
    )
    client = app.test_client()
    operands = {"mode": "current", "region": "europe-states", "date": 1950, "edition": "states-v1",
                "feature": "state-265-1949-1989", "limit": 1, "pod": "1.6.0"}

    def read(**changes):
        return client.get(filters.PATH, query_string={**operands, **changes})

    first = read().json
    assert first["total"] == 2 and first["items"][0]["evidenceCount"] == 14
    assert pages == [[f"source{i:02}" for i in range(12)]]
    assert [row["coordinateAssertionId"] for row in first["items"][0]["observations"]] == pages[0]
    second = read(date=1952).json
    assert first["items"] == second["items"] and first["selectionSha256"] != second["selectionSha256"]
    assert second["selection"]["geometry"]["date"] == "1952"
    assert client.get(first["jsonExportUrl"]).json == first
    assert len(pages) == 1 and queries == [filters.PROJECTED_POSITIONS_SQL]
    assert read(offset=1).json["items"][0]["id"] == "B"
    assert read(country="DE").json["total"] == 1
    assert len(queries) == 2 and pages[-1] == ["B"]
    read(mode="activity")
    read(mode="activity", date=1952)
    assert activities == [1950, 1952]

    previous = "78aad5c5258d89bc625553a1d1d06d1d6d5236acc798ab4143f1cd6ca26e001a"
    pins = {"snapshot": previous, "geometry": "b" * 64, "analysis": "source-v1"}
    replay = read(**pins).json
    assert replay["dataset"]["readSnapshot"] == previous
    assert client.get(replay["jsonExportUrl"]).json == replay
    assert read(snapshot=previous).status_code == 404
    assert read(**{**pins, "geometry": "a" * 64}).status_code == 404
    assert read(**pins, historical_status="destruction").status_code == 404
    reader.snapshot_binding = lambda: {**POD_160, "publicManifestSha256": "a" * 64}
    assert read(**pins).status_code == 404
    filters._current_positions(reader, box(0, 0, 2, 2), None)
    assert queries[-1] == filters.CURRENT_POSITIONS_SQL


def event(identifier, lower, upper, *, longitude=1, venue=True, basis="explicit-same-event-place-reference"):
    return {
        "eventId": identifier, "organId": f"organ:{identifier}", "organTitle": identifier,
        "title": f"Place {identifier}", "coordinates": [longitude, 1] if longitude is not None else None,
        "venue": venue, "basis": basis, "role": "destination",
        "interval": (lower, upper) if lower is not None else None,
    }


def test_activity_requires_same_event_exact_venue_and_full_date_within_source_validity(monkeypatch):
    summer, autumn = date(1936, 6, 1), date(1936, 10, 31)
    retention = event("single", summer, summer, basis="retained-relocation-endpoint")
    candidates = [
        retention, event("single", summer, summer),
        event("year-only", date(1936, 1, 1), date(1936, 12, 31)),
        event("boundary-point", summer, summer, longitude=0),
        event("inexact-venue", summer, summer, venue=False),
        event("no-coordinate", summer, summer, longitude=None),
        event("different-year", date(1935, 1, 1), date(1935, 12, 31)),
        event("undated", None, None),
        event("conflicting", summer, summer),
        event("conflicting", summer, summer, longitude=5),
    ]
    monkeypatch.setattr(filters, "_activity_sources", lambda repo: candidates)
    basis = {"validFrom": "1936-05-01", "validThrough": autumn.isoformat()}
    items, coverage = filters._activity_positions(None, box(0, 0, 2, 2), 1936, basis)
    assert [item["id"] for item in items] == ["organ:single"]
    observation, = items[0]["observations"]
    assert observation["basis"] == "retained-relocation-endpoint"
    assert observation["date"] == "1936-06-01"
    assert coverage["matchingEventCount"] == 1
    assert coverage["uncertainEventCount"] == 5
    assert coverage["dateCompatibleUnresolvedVenueEventCount"] == 2
    assert filters._selection({"mode": "activity", "year": 1936, "country": None, "query": ""}, basis)["activityPeriod"] == {
        "start": "1936-05-01", "end": "1936-10-31",
    }


def test_only_qualified_structured_event_dates_constrain_activity():
    assert filters._event_interval([{"kind": "exact", "approximate": False, "startYear": 1936, "endYear": 1936}]) == (
        date(1936, 1, 1), date(1936, 12, 31),
    )
    assert filters._event_interval([{"kind": "exact", "approximate": True, "startYear": 1936, "endYear": 1936}]) is None
    assert filters._event_interval([{"kind": "range", "approximate": False, "startYear": 1936}]) is None
    assert "current" not in filters.ACTIVITY_ROLES and "historical" not in filters.ACTIVITY_ROLES


def test_historical_organ_route_pins_geometry_pod_pagination_and_csv(monkeypatch):
    calls = []

    def cohort(repository, shape, country):
        calls.append(country)
        return [
            {"id": f"organ:{number}", "title": "Wrocław " + str(number), "url": f"/organs/{number}",
             "observations": [{"coordinates": [1, 1]}], "evidenceCount": 1}
            for number in range(3)
        ], {"distinctOrganCount": 3, "uncertainOrganCount": 1}

    monkeypatch.setattr(filters, "_current_positions", cohort)
    monkeypatch.setattr(filters, "_enrich_current_page", lambda repo, page: page)
    app = Flask(__name__)
    app.extensions["historical_boundary_registry"] = SimpleNamespace(
        evidence=lambda *pin: {"feature": {"id": pin[-1]}, "edition": {"date": "1930", "version": "analysis-v1"}},
        analytical_geometry=lambda *pin: (box(0, 0, 2, 2), {"basis": "source-resolution-polygon", "sourceSha256": "a" * 64})
        if pin[-1] != "no-analysis" else None,
    )
    reader = SimpleNamespace(snapshot_binding=lambda: {"publicCoreSha256": "b" * 64, "sourceReleaseVersion": "1.6.0"})
    filters.register_historical_organ_filters(
        app, repository_for=lambda pod: reader if pod == "1.6.0" else None,
        current_pod="1.6.0", current_snapshot="snapshot",
    )
    client = app.test_client()
    operands = {"mode": "current", "region": "europe", "date": "1930", "edition": "analysis-v1",
                "feature": "germany-1930", "country": "pl", "offset": 1, "limit": 1}
    response = client.get(filters.PATH, query_string=operands)
    assert response.status_code == 200
    result = response.json
    assert result["total"] == 3 and result["items"][0]["id"] == "organ:1"
    assert result["dataset"]["versionDoi"] == "10.5281/zenodo.22308263"
    assert result["selection"]["country"] == "PL"
    assert result["coverage"]["uncertainOrganCount"] == 1
    csv_result = client.get(result["exportUrl"])
    row, = csv.DictReader(io.StringIO(csv_result.text))
    assert row["organ_id"] == "organ:1"
    assert row["selection_sha256"] == result["selectionSha256"]
    assert csv_result.headers["X-Selection-SHA256"] == result["selectionSha256"]
    assert "attachment" in csv_result.headers["Content-Disposition"]
    query = client.get(filters.PATH, query_string={**operands, "q": "WROCLAW 2", "offset": 0}).json
    assert query["total"] == 1 and query["coverage"]["distinctOrganCount"] == 3
    assert calls == ["PL"]
    assert client.get(filters.PATH, query_string={**operands, "feature": "no-analysis"}).status_code == 422
    assert client.get(filters.PATH, query_string={**operands, "mode": "activity"}).status_code == 400
    assert client.get(filters.PATH, query_string={**operands, "snapshot": "other"}).status_code == 404
    assert client.get(filters.PATH, query_string={**operands, "pod": "1.7.0"}).status_code == 404


def test_historical_status_is_a_post_boundary_filter_with_its_own_pin(monkeypatch):
    known = "MDVS:ENTY:FTJR-30J3-3"
    entries = [{"id": id_, "title": "Dresden", "url": "/organs/" + id_, "observations": [], "evidenceCount": 1}
               for id_ in (known, "MDVS:ENTY:EXAMPLE")]
    monkeypatch.setattr(filters, "_current_positions", lambda *args: (entries, {"distinctOrganCount": 2}))
    monkeypatch.setattr(filters, "_enrich_current_page", lambda repo, page: page)
    app = Flask(__name__)
    app.extensions["historical_boundary_registry"] = SimpleNamespace(
        evidence=lambda *pin: {"feature": {"id": pin[-1]}, "edition": {"date": "1930", "version": "analysis-v1"}},
        analytical_geometry=lambda *pin: (box(0, 0, 2, 2), {"basis": "source-resolution-polygon"}),
    )
    filters.register_historical_organ_filters(
        app, repository_for=lambda pod: SimpleNamespace(snapshot_binding=lambda: {"sourceReleaseVersion": pod}),
        current_pod="1.6.0", current_snapshot="snapshot",
    )
    client = app.test_client()
    operands = {"mode": "current", "region": "europe", "date": "1930", "edition": "analysis-v1",
                "feature": "germany-1930", "historical_status": "destruction"}
    response = client.get(filters.PATH, query_string=operands).json
    assert response["total"] == 1 and response["coverage"]["distinctOrganCount"] == 2
    assert response["items"][0]["id"] == known
    assert response["selection"]["historySha256"] == filters.HISTORY_DIGEST
    assert "history_sha256=" + filters.HISTORY_DIGEST in response["exportUrl"]
    row, = csv.DictReader(io.StringIO(client.get(response["exportUrl"]).text))
    assert json.loads(row["historical_reports_json"]) == response["items"][0]["venueReport"]["reports"]
    other = client.get(filters.PATH, query_string={**operands, "historical_status": "unreported"}).json
    assert other["total"] == 1 and "venueReport" not in other["items"][0]
    assert client.get(filters.PATH, query_string={**operands, "history_sha256": "stale"}).status_code == 404
