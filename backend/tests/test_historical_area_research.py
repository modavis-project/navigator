from flask import Flask
from shapely.geometry import box

from navigator_app.historical_area_research import _analytic_locations, register_historical_area_research
from navigator_app.historical_geography import BOUNDARY_VERSION, TRANSYLVANIA_VERSION
from navigator_app.historical_places import EDITION, register_historical_places


def test_analytic_membership_requires_dated_venue_evidence_and_retains_edges():
    def movement(identifier, origin, destination, earliest="1930-01-01", latest="1930-12-31"):
        return {"eventMdvsId": identifier, "earliest": earliest, "latest": latest, "origin": origin, "destination": destination}

    def endpoint(lon, lat, precision="venue"):
        return {"coordinates": [lon, lat], "coordinatePrecision": precision, "sourcePath": "documented/endpoints/1"}

    movements = [
        movement("supported", endpoint(1.5, 1.5), endpoint(2, 1.5)),
        movement("approximate", endpoint(1.5, 1.5, "locality"), None),
        movement("outside", endpoint(3, 3), None),
        movement("spans-years", endpoint(1.5, 1.5), None, latest="1931-01-01"),
        movement("undated", endpoint(1.5, 1.5), None, latest=None),
    ]
    matches, limited = _analytic_locations(movements, box(1, 1, 2, 2), 1930)
    assert not limited and set(matches) == {"supported"}
    origin, destination = matches["supported"]
    assert origin["role"] == "origin" and origin["membership"] == "analytical-interior"
    assert origin["sourcePath"] == "documented/endpoints/1"
    assert destination["role"] == "destination" and destination["membership"] == "boundary-uncertain"


def test_research_separates_documented_activity_current_anchors_and_linework():
    app = Flask(__name__)
    catalogues = register_historical_places(app, pod_version="1.6.0")
    readers = {"1.6.0": object(), "1.7.0": object()}
    register_historical_area_research(app, catalogues=catalogues, repository_for=readers.get, current_pod="1.7.0",
                                      analysis_path="no-analytic-fixture.zip")
    client = app.test_client()
    base = "/api/historical-areas"
    url = f"{base}/miercurea-sibiului-district/research?date=1930&edition={TRANSYLVANIA_VERSION}&catalogue={EDITION}&pod=1.6.0"
    response = client.get(url)
    assert response.status_code == 200 and response.json["pod"] == "1.6.0"
    assert response.json["analysis"] == "analytical-polygon-unavailable" and not response.json["analytical"]
    activity, = response.json["documentary"]
    assert activity["date"] == "1910" and activity["membership"] == "related-locality"
    assert not activity["boundaryDateMatches"] and activity["relatedRecords"][0]["url"] == "/organs/MEV7-Q4PF-F"
    assert activity["sourceUrl"].startswith("https://orgeldatei.evang.ro/")
    anchor, = response.json["modernAnchors"]
    assert anchor["basis"] == "modern-settlement-reference-point"
    assert client.get(url.replace("pod=1.6.0", "pod=other")).status_code == 404
    bremen = client.get(f"{base}/bremen-independent-city/research?date=1990&edition={BOUNDARY_VERSION}").json
    assert bremen["analysis"] == "linework-only" and not bremen["analytical"] and bremen["modernAreaLinks"]
