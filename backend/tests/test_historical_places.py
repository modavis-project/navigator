from copy import deepcopy
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

from flask import Flask
import pytest

from navigator_app.historical_places import CATALOGUE, EDITION, register_historical_places, related_historical_entities


@pytest.fixture
def client():
    app = Flask(__name__)
    register_historical_places(app)
    return app.test_client()


def test_historical_place_names_keep_one_locality_and_distinct_dated_jurisdictions(client):
    url = "/api/map/historical-places?region=southern-transylvania"
    response = client.get(url)
    assert response.status_code == 200
    places = {item["id"]: item for item in response.json["items"]}
    assert len(places) == 5
    sibiu = places["sibiu"]
    assert {name["text"] for name in sibiu["names"]} == {"Sibiu", "Hermannstadt", "Nagyszeben"}
    assert {"kind": "place", "url": "/places/N4Q5-0KSK-K"} in sibiu["links"]
    assert all(link["kind"] != "area" for link in sibiu["links"])
    reussmarkt = places["miercurea-sibiului"]
    assert {name["text"] for name in reussmarkt["names"]} == {"Miercurea Sibiului", "Reußmarkt", "Szerdahely"}
    assert [(unit["year"], unit["title"]) for unit in reussmarkt["jurisdictions"]] == [
        (1848, "Miercurea Seat"), (1930, "Miercurea Sibiului district, Sibiu County"),
    ]
    assert {"kind": "organ", "url": "/organs/MEV7-Q4PF-F"} in reussmarkt["links"]
    assert reussmarkt["coordinateBasis"] == "settlement-reference-point"
    assert client.get(url, headers={"If-None-Match": response.headers["ETag"]}).status_code == 304
    assert client.get("/api/map/historical-places?region=germany").json["items"] == []
    assert client.get(url + "&region=germany").status_code == 400
    assert client.get("/api/map/historical-places?region=elsewhere").status_code == 404


def test_search_indexes_attested_spellings_and_canonical_entities_once(client):
    results = client.get("/api/historical-geography/search?q=Reussmarkt").json
    assert results["edition"] == EDITION
    assert results["items"][0]["id"] == "miercurea-sibiului"
    assert results["items"][0]["entityType"] == "historical-place"
    assert results["items"][0]["matchedName"] == "Reußmarkt"
    assert [row["id"] for row in results["items"]].count("miercurea-sibiului") == 1
    assert client.get("/api/historical-geography/search?q=Schaessburg&kind=place").json["items"][0]["id"] == "sighisoara"
    assert client.get("/api/historical-geography/search?q=Budusin").json["items"][0]["url"] == "/api/historical-places/bautzen"
    catalog = client.get("/api/historical-geography/search")
    assert len(catalog.json["items"]) == 23
    for item in catalog.json["items"]:
        assert client.get(item["url"]).status_code == 200
    assert catalog.cache_control.public
    assert client.get("/api/historical-geography/search?q=a&q=b").status_code == 400
    assert client.get("/api/historical-geography/search?q=a").json["items"] == []


def test_pinned_place_detail_preserves_attestations_without_inferred_validity_dates(client):
    response = client.get(f"/api/historical-places/bautzen?edition={EDITION}")
    assert response.status_code == 200
    assert response.json["edition"] == EDITION
    attested = {name["text"]: name for name in response.json["names"] if name.get("attestedYear")}
    assert attested["Budusin"]["attestedYear"] == 1002
    assert attested["Budissin"]["attestedYear"] == 1245
    assert attested["Budusin"]["sourceUrl"] == "https://hov.isgv.de/23007"
    assert attested["Budusin"]["sourceEdition"] == "2025 relaunch"
    event, = response.json["events"]
    assert event["kind"] == "official-rename" and event["date"] == "1868-06-03"
    assert event["citation"] == "GVBL Sachsen, S. 311"
    assert "coordinates" not in response.json
    assert client.get("/api/historical-places/bautzen?edition=unknown").status_code == 404
    assert client.get("/api/historical-places/unknown").status_code == 404


def test_place_dossier_offers_only_linked_dated_map_returns():
    app = Flask(__name__)
    register_historical_places(app, pod_version="1.6.0")
    client = app.test_client()
    response = client.get(f"/api/historical-places/sighisoara?edition={EDITION}")
    assert response.status_code == 200
    place = response.json
    dated_routes = {unit["year"]: unit["mapUrl"] for unit in place["jurisdictions"]}
    assert set(dated_routes) == {1848, 1930}
    assert place["mapUrl"] == dated_routes[1848]
    for year, url in dated_routes.items():
        target = urlsplit(url)
        assert target.path == "/map"
        assert parse_qs(target.query) == {
            "mode": ["historical"], "region": ["southern-transylvania"], "date": [str(year)],
            "edition": ["nacu-rohgis-transylvania-v1"], "catalogue": [EDITION], "pod": ["1.6.0"],
            "place": ["sighisoara"],
        }
    feed = client.get(f"/api/map/historical-places?region=southern-transylvania&edition={EDITION}").json
    map_place = next(item for item in feed["items"] if item["id"] == "sighisoara")
    assert all("mapUrl" not in unit for unit in map_place["jurisdictions"])


def test_successor_catalogue_leaves_pinned_claims_and_map_links_unchanged(tmp_path):
    data = deepcopy(CATALOGUE)
    data["edition"] = "historical-successor-v2"
    next(record for record in data["places"] if record["id"] == "bautzen")["title"] = "Bautzen new edition"
    source = tmp_path / "successor.json"
    source.write_text(json.dumps(data), encoding="utf-8")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"contract": "modavis.historical-gazetteer-editions/v1", "active": data["edition"],
        "files": [{"path": source.name, "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "edition": data["edition"]}]}),
        encoding="utf-8")
    app = Flask(__name__)
    register_historical_places(app, pod_version="1.6.0", catalogue_manifest_path=manifest)
    client = app.test_client()
    detail = "/api/historical-places/bautzen"
    assert client.get(detail).json["title"] == "Bautzen new edition"
    pinned = client.get(f"{detail}?edition={EDITION}").json
    assert pinned["title"] == "Bautzen" and pinned["edition"] == EDITION
    boundary = client.get(f"/api/historical-areas/miercurea-seat?edition={EDITION}").json["boundary"]
    assert f"catalogue={EDITION}" in boundary["mapUrl"] and "pod=1.6.0" in boundary["mapUrl"]
    assert client.get(f"/api/historical-geography/search?edition={EDITION}&q=Bautzen").json["items"][0]["title"] == "Bautzen"
    assert client.get("/api/historical-geography/search?q=Bautzen").json["items"][0]["title"] == "Bautzen new edition"


def test_directory_filters_dated_evidence_region_type_and_continues(client):
    url = "/api/historical-geography/search"
    response = client.get(url + "?region=southern-transylvania&type=district&date=1930&limit=2").json
    assert response["total"] == 5
    assert response["facets"]["regions"] and "settlement" in response["facets"]["types"]
    second = client.get(url + "?region=southern-transylvania&type=district&date=1930&limit=2&offset=2").json
    assert len(second["items"]) == 2 and second["offset"] == 2
    assert {item["id"] for item in response["items"]}.isdisjoint(item["id"] for item in second["items"])
    assert client.get(url + "?region=saxony&date=1015").json["items"][0]["id"] == "leipzig"
    assert client.get(url + "?region=saxony&date=1016").json["items"] == []
    assert client.get(url + "?offset=-1").status_code == 400


def test_area_records_preserve_distinct_jurisdictions_and_resolve_map_feature_keys(client):
    seat = client.get("/api/historical-areas/miercurea-seat").json
    district = client.get("/api/historical-areas/miercurea-sibiului-district").json
    assert seat["boundary"]["precision"] == "approximate-year"
    assert seat["boundary"]["license"] == "CC BY-NC-SA 4.0"
    assert seat["names"][0]["snapshotYear"] == 1848 and "attestedYear" not in seat["names"][0]
    assert district["boundary"]["precision"] == "year"
    assert district["boundary"]["license"] == "CC BY 4.0"
    assert district["boundary"]["sourceFeatureId"] == "1930-district-352"
    assert "unit=1930-district-352" in district["boundary"]["mapUrl"]
    assert {row["id"] for row in district["related"] if row["relationKind"] == "parent"} == {"sibiu-county"}
    assert {row["id"] for row in district["related"] if row["relationKind"] == "settlement"} == {"miercurea-sibiului"}
    lookup = client.get("/api/historical-geography/area?region=southern-transylvania&date=1930&feature=1930-district-352")
    assert lookup.json["items"][0]["id"] == district["id"]
    wrong_edition = client.get("/api/historical-geography/area?region=southern-transylvania&date=1930&feature=1930-district-352&version=other")
    assert wrong_edition.json["items"] == []
    previous_date = client.get("/api/historical-geography/area?region=southern-transylvania&date=1848&feature=1930-district-352")
    assert previous_date.json["items"] == []
    assert client.get("/api/historical-areas/no-such-jurisdiction").status_code == 404


def test_bremen_snapshot_codes_resolve_one_independent_city(client):
    city = client.get("/api/historical-areas/bremen-independent-city").json
    assert city["kind"] == "independent-city"
    assert [(item["date"], item["sourceCode"]) for item in city["boundaries"]] == [
        ("1945-12-31", "1946.DEU.05001.4.19451201"),
        ("1990-12-31", "1953.DEU.04011.4.19530101"),
        ("2026-01-01", "1953.DEU.04011.4.20020101"),
    ]
    for boundary in city["boundaries"]:
        result = client.get("/api/historical-geography/area", query_string={
            "region": "germany", "date": boundary["year"], "feature": boundary["sourceFeatureId"],
        })
        assert result.json["items"][0]["id"] == city["id"]


@pytest.mark.parametrize(("kind", "identifier", "historic_id"), [
    ("area", "bremen~Ngsi-4HiE7BlemZXeIhRTVeSy0cC2Etu", "bremen-independent-city"),
    ("area", "locadmin:360b22fb81e213b0657a66577888514d5792cb4702d84b6e", "bremen-independent-city"),
    ("area", "leipzig~YroKkr8Lc0tsxOmRGhQ-AW7bLc-0eIeV", "leipzig"),
    ("area", "media%C8%99~l-tyjZKElGJzMj7xkS9ADhD1IvNGMnMu", "medias"),
    ("organ", "MDVS:ENTY:MEV7-Q4PF-F", "miercurea-sibiului"),
    ("place", "MDVS:LOCN:N4Q5-0KSK-K", "sibiu"),
])
def test_modern_links_resolve_only_curated_relationships(client, kind, identifier, historic_id):
    summary, = related_historical_entities(kind, identifier)
    assert summary["id"] == historic_id
    data = client.get("/api/historical-geography/related", query_string={"kind": kind, "id": identifier})
    assert data.json["items"] == [summary]
    assert related_historical_entities("organ", "N4Q5-0KSK-K") == []
