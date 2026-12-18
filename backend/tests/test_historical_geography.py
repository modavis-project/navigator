import gzip
import json
from zipfile import ZipFile

from flask import Flask
from shapely import to_wkb
from shapely.geometry import Point, box, mapping, shape

from navigator_app.historical_dependencies import CREDIT as DEPENDENCY_CREDIT, VERSION as DEPENDENCY_VERSION
from navigator_app.historical_europe import REGIS_VERSION, SPAIN_MUNICIPAL_VERSION, SPAIN_VERSION
from navigator_app.historical_geography import (
    BOUNDARY_MAX_JSON, BOUNDARY_VERSION, TRANSYLVANIA_VERSION,
    historical_names, register_historical_geography,
)
from navigator_app.public_areas import AreaIndex


def area(identifier, title, region, role="town", town=None):
    return {
        "identifier": identifier, "title": title, "role": role, "support": 1,
        "hierarchy": {"country": "Deutschland", "region": region, "town": town},
    }


def historical_client(path, index=None, *, transylvania_path=None, regis_path=None, spain_path=None,
                      spain_municipal_path=None):
    app = Flask(__name__)
    register_historical_geography(app, lambda: index, path,
                                  transylvania_archive_path=transylvania_path or path.with_name("absent-transylvania.zip"),
                                  regis_archive_path=regis_path or path.with_name("absent-regis.zip"),
                                  spain_archive_path=spain_path or path.with_name("absent-spain.zip"),
                                  spain_municipal_archive_path=spain_municipal_path or path.with_name("absent-muni.zip"))
    return app.test_client()


def test_hov_attestations_point_to_primary_entries_and_link_only_matching_current_areas(tmp_path):
    index = AreaIndex([
        area("locadmin:leipzig", "Leipzig", "Sachsen"),
        area("locadmin:other", "Leipzig", "Bayern"),
        area("locadmin:district", "Altstadt", "Sachsen", "district", "Dresden"),
        area("locadmin:otherdistrict", "Altstadt", "Sachsen", "district", "Bautzen"),
    ])
    client = historical_client(tmp_path / "absent.zip", index)
    response = client.get("/api/areas/historical-names?q=LIBZI+Sachsen")
    assert response.status_code == 200
    data = response.get_json()
    assert data["coverage"] == "selected-name-attestations"
    assert data["items"] == [{
        "name": "Libzi", "attestedYear": 1015, "place": "Leipzig",
        "citation": "Thietmar, Chronik lib. VII, cap. 25",
        "sourceUrl": "https://hov.isgv.de/4105", "areaUrl": "/areas/locadmin%3Aleipzig",
    }]
    assert historical_names("Altstadt", index)[0]["areaUrl"] == "/areas/locadmin%3Adistrict"
    assert "areaUrl" not in historical_names("Dresdene", None)[0]
    assert not historical_names("Dre", None)[0].get("areaUrl")
    assert historical_names("du", index) == []
    assert client.get("/api/areas/historical-names?q=Libzi&q=Budissin").status_code == 400


def test_boundary_editions_are_dated_cacheable_and_separate_from_pod(tmp_path):
    archive_path = tmp_path / "historical.zip"
    years = {1945: "1945-12-31", 2026: "2026-01-01"}
    with ZipFile(archive_path, "w") as archive:
        for year, date in years.items():
            contents = {"type": "FeatureCollection", "date": date, "version": BOUNDARY_VERSION, "features": []}
            archive.writestr(f"{BOUNDARY_VERSION}/{year}.geojson.gz", gzip.compress(json.dumps(contents).encode()))

    client = historical_client(archive_path)
    metadata = client.get("/api/map/historical-boundaries").get_json()
    assert metadata["available"]
    assert metadata["minYear"] == 1945
    assert metadata["latestDate"] == "2026-01-01"
    assert metadata["basis"] == "historical-boundaries-only"
    assert metadata["credit"]["license"] == "CC BY 4.0"
    url = f"/api/map/historical-boundaries.geojson?year=1945&version={BOUNDARY_VERSION}"
    compressed = client.get(url, headers={"Accept-Encoding": "gzip"})
    assert compressed.headers["Content-Encoding"] == "gzip"
    assert compressed.headers["Vary"] == "Accept-Encoding"
    assert compressed.cache_control.immutable
    assert json.loads(gzip.decompress(compressed.data))["date"] == "1945-12-31"
    plain = client.get(url, headers={"Accept-Encoding": "gzip;q=0"})
    assert plain.mimetype == "application/geo+json"
    assert "Content-Encoding" not in plain.headers
    assert plain.get_json()["date"] == "1945-12-31"
    assert client.get(url, headers={"If-None-Match": plain.headers["ETag"]}).status_code == 304
    assert client.head(url).data == b""
    for query in ("", "year=1944", "year=02026", "year=2027", "year=1945&year=2026", "year=1945&version=other"):
        assert client.get(f"/api/map/historical-boundaries.geojson?{query}").status_code == 400


def test_missing_or_damaged_boundary_artifacts_leave_maps_optional(tmp_path):
    archive_path = tmp_path / "historical.zip"
    client = historical_client(archive_path)
    for available in (False, True):
        if available:
            archive_path.write_bytes(b"incomplete download")
        assert not client.get("/api/map/historical-boundaries").get_json()["available"]
        response = client.get("/api/map/historical-boundaries.geojson?year=2026")
        assert response.status_code == 503
        assert response.get_json()["error"] == "historical_boundaries_unavailable"


def test_historical_geography_catalog_exposes_available_dated_editions_and_separate_milestones(tmp_path):
    bkg = tmp_path / "districts.zip"
    transylvania = tmp_path / "seats-and-counties.zip"
    with ZipFile(bkg, "w") as archive:
        archive.writestr(
            f"{BOUNDARY_VERSION}/1945.geojson.gz",
            gzip.compress(b'{"type":"FeatureCollection","features":[]}'),
        )
    with ZipFile(transylvania, "w") as archive:
        for year in (1848, 1930):
            payload = {"type": "FeatureCollection", "date": str(year),
                       "version": TRANSYLVANIA_VERSION, "features": []}
            archive.writestr(f"{TRANSYLVANIA_VERSION}/{year}.geojson.gz",
                             gzip.compress(json.dumps(payload).encode()))

    client = historical_client(bkg, transylvania_path=transylvania)
    response = client.get("/api/map/historical-geography")
    assert response.cache_control.public
    data = response.get_json()
    assert data["basis"] == "historical-boundaries-only"
    regions = {item["id"]: item for item in data["regions"]}
    germany, region = regions["germany"], regions["southern-transylvania"]
    assert germany["id"] == "germany" and germany["available"]
    assert [item["id"] for item in germany["slices"] if item["available"]] == ["1945"]
    assert germany["slices"][0]["date"] == "1945-12-31"
    assert germany["slices"][-1]["date"] == "2026-01-01"
    assert region["id"] == "southern-transylvania" and region["available"]
    assert region["bounds"] == [23.10, 45.30, 26.10, 46.55]
    assert [item["year"] for item in region["milestones"]] == [1876, 1910, 1926]
    first, later = region["slices"]
    assert (first["date"], first["dateLabel"], first["precision"]) == ("1848", "c. 1848", "approximate-year")
    assert (later["date"], later["precision"], later["level"]) == ("1930", "year", "county-and-district")
    assert first["credit"]["license"] == "CC BY-NC-SA 4.0"
    assert first["credit"]["url"] == "https://doi.org/10.7910/DVN/VJUHIC"
    assert later["credit"]["license"] == "CC BY 4.0"
    assert later["credit"]["url"] == "https://rohgis.ro/judete_plasi_1930/"
    for edition in region["slices"]:
        result = client.get(edition["url"])
        assert result.cache_control.immutable
        assert result.get_json()["date"] == edition["date"]
        gzipped = client.get(edition["url"], headers={"Accept-Encoding": "gzip"})
        assert gzipped.headers["Content-Encoding"] == "gzip"
        assert gzip.decompress(gzipped.data) == result.data
        assert gzipped.headers["ETag"] == result.headers["ETag"]


def test_historical_slice_requires_an_exact_available_region_edition(tmp_path):
    client = historical_client(tmp_path / "missing.zip")
    manifest = client.get("/api/map/historical-geography").get_json()
    assert not any(region["available"] for region in manifest["regions"])
    assert client.get("/api/map/historical-geography?year=1900").status_code == 400
    base = "/api/map/historical-geography"
    version = f"version={TRANSYLVANIA_VERSION}"
    for path in (f"{base}/unknown/1848.geojson?{version}",
                 f"{base}/southern-transylvania/1876.geojson?{version}",
                 f"{base}/southern-transylvania/01848.geojson?{version}",
                 f"{base}/southern-transylvania/1848.geojson?version=unknown",
                 f"{base}/germany/1848.geojson?{version}"):
        assert client.get(path).status_code == 404
    for query in ("", "version=", f"{version}&{version}", f"{version}&file=anything"):
        assert client.get(f"{base}/southern-transylvania/1848.geojson?{query}").status_code == 400
    assert client.get(f"{base}/southern-transylvania/1848.geojson?{version}").status_code == 503


def test_invalid_or_expanding_geometry_cannot_be_cached_as_a_success(tmp_path):
    archive_path = tmp_path / "transylvania.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr(f"{TRANSYLVANIA_VERSION}/1848.geojson.gz", b"unreadable compression")
        archive.writestr(f"{TRANSYLVANIA_VERSION}/1930.geojson.gz",
                         gzip.compress(b" " * (BOUNDARY_MAX_JSON + 1)))
    client = historical_client(tmp_path / "missing.zip", transylvania_path=archive_path)
    for year in (1848, 1930):
        response = client.get(
            f"/api/map/historical-geography/southern-transylvania/{year}.geojson?version={TRANSYLVANIA_VERSION}",
            headers={"Accept-Encoding": "gzip"},
        )
        assert response.status_code == 503
        assert not response.cache_control.immutable


def test_europe_and_spain_expose_actual_edition_precision_and_optional_municipal_groups(tmp_path):
    def edition(archive, member, date, version):
        doc = {"type": "FeatureCollection", "date": date, "version": version, "features": []}
        archive.writestr(member, gzip.compress(json.dumps(doc).encode()))

    regis_path = tmp_path / "regis.zip"
    with ZipFile(regis_path, "w") as archive:
        edition(archive, f"{REGIS_VERSION}/1870.geojson.gz", "1870/1872", REGIS_VERSION)
    spain_path = tmp_path / "spain.zip"
    with ZipFile(spain_path, "w") as archive:
        edition(archive, f"{SPAIN_VERSION}/1930.geojson.gz", "1930", SPAIN_VERSION)
    municipal_path = tmp_path / "municipal.zip"
    with ZipFile(municipal_path, "w") as archive:
        archive.writestr(f"{SPAIN_MUNICIPAL_VERSION}/source.json", json.dumps({
            "version": SPAIN_MUNICIPAL_VERSION, "groups": {
                "madrid": {"bounds": [-5, 39.9, -3, 41.2]},
                "bad": {"bounds": [0, 0, 1, 1]},
            },
        }))
        edition(archive, f"{SPAIN_MUNICIPAL_VERSION}/madrid/1930.geojson.gz", "1930", SPAIN_MUNICIPAL_VERSION)
    client = historical_client(tmp_path / "absent.zip", regis_path=regis_path, spain_path=spain_path,
                               spain_municipal_path=municipal_path)
    manifest_response = client.get("/api/map/historical-geography")
    assert client.get("/api/map/historical-geography",
                      headers={"If-None-Match": manifest_response.headers["ETag"]}).status_code == 304
    regions = {item["id"]: item for item in manifest_response.json["regions"]}
    europe = regions["europe"]
    assert len(europe["slices"]) == 16
    assert europe["titleDe"] == "Europa · REGIS"
    assert [item["id"] for item in europe["slices"] if item["available"]] == ["1870"]
    mixed = europe["slices"][0]
    assert (mixed["date"], mixed["endYear"], mixed["dateLabel"], mixed["precision"]) == (
        "1870/1872", 1872, "1870–1872", "year-range",
    )
    assert mixed["credit"]["license"] == "CC BY-NC 4.0"
    spain = regions["spain"]
    assert len(spain["slices"]) == 11
    assert regions["spain-municipal-madrid"]["group"] == "spain-municipal"
    assert "spain-municipal-bad" not in regions
    assert [entry["level"] for entry in spain["slices"] if entry["available"]] == ["province-and-judicial-district"]
    for region_id in ("europe", "spain", "spain-municipal-madrid"):
        available = next(entry for entry in regions[region_id]["slices"] if entry["available"])
        result = client.get(available["url"])
        assert result.status_code == 200 and result.json["date"] == available["date"]


def test_retained_boundary_edition_and_feature_survive_activation_of_successor(tmp_path):
    old, new = tmp_path / "old.zip", tmp_path / "new.zip"
    successor = "bkg-successor-v2"
    credit = {"name": "Archive source 2", "url": "https://example.org/source-2", "license": "CC BY 4.0",
              "licenseUrl": "https://creativecommons.org/licenses/by/4.0/"}
    for path, version, name in ((old, BOUNDARY_VERSION, "Östlicher Kreis"), (new, successor, "New district")):
        features = [{"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[10, 50], [11, 51]]},
                     "properties": {"id": "district-id", "name": name, "kind": "district", "level": "district", "sourceCode": "N-1"}}]
        payload = {"type": "FeatureCollection", "date": "1945-12-31", "version": version, "features": features}
        with ZipFile(path, "w") as archive:
            archive.writestr(f"{version}/1945.geojson.gz", gzip.compress(json.dumps(payload).encode()))
            if version == successor:
                archive.writestr(f"{version}/catalogue.json", json.dumps({"contract": "modavis.historical-boundary-archive/v1",
                    "version": version, "regions": {"germany": {"credit": credit, "slices": [{
                        "year": 1945, "date": "1945-12-31", "dateLabel": "31 December 1945", "precision": "day",
                        "level": "district",}]}}}))

    class Package:
        def editions(self, collection):
            return (BOUNDARY_VERSION, successor) if collection == "germany" else ()

        def archive_path(self, collection, edition=None):
            return {BOUNDARY_VERSION: old, successor: new, None: new}.get(edition) if collection == "germany" else None

    app = Flask(__name__)
    app.extensions["historical_archive_package"] = Package()
    register_historical_geography(app, lambda: None, old)
    client = app.test_client()
    germany = client.get("/api/map/historical-geography").json["regions"][0]
    assert germany["slices"][0]["version"] == successor
    old_slice, = germany["retainedSlices"]
    assert old_slice["version"] == BOUNDARY_VERSION and old_slice["retained"]
    old_geometry = client.get(old_slice["url"])
    assert old_geometry.json["features"][0]["properties"]["name"] == "Östlicher Kreis"
    assert client.get(germany["slices"][0]["url"]).json["features"][0]["properties"]["name"] == "New district"
    base = "/api/map/historical-geography/germany/1945/features"
    response = client.get(f"{base}?version={BOUNDARY_VERSION}&q=ostlicher")
    assert response.json["coverage"] == {"district": 1}
    item, = response.json["items"]
    assert item["featureRef"] == {"region": "germany", "date": "1945", "edition": BOUNDARY_VERSION, "id": "district-id"}
    assert item["geometryType"] == "LineString"
    assert client.get(f"{base}?version={successor}&q=ostlicher").json["total"] == 0
    assert client.get(f"{base}?version={successor}&feature=district-id").json["edition"]["credit"] == credit


def test_dependency_features_keep_exact_dates_and_uncertainty_alongside_source_polygons(tmp_path):
    archive_path = tmp_path / "dependencies.zip"
    props = {"id": "gw-565-416", "name": "Namibia", "kind": "dependency", "level": "dependency",
             "sourceStatus": "mandate", "authorityCode": "560", "authorityName": "South Africa",
             "validFrom": "1920-12-17", "validTo": "1971-06-20", "boundaryDefined": False}
    feature = {"type": "Feature", "geometry": mapping(box(15, -29, 23, -18)), "properties": props}
    polygon = box(14, -29, 23, -18)
    with ZipFile(archive_path, "w") as archive:
        doc = {"type": "FeatureCollection", "date": "1930-01-01", "version": DEPENDENCY_VERSION, "features": [feature]}
        archive.writestr(f"{DEPENDENCY_VERSION}/1930.geojson.gz", gzip.compress(json.dumps(doc).encode()))
        archive.writestr(f"{DEPENDENCY_VERSION}/analysis/{props['id']}.wkb", to_wkb(polygon))
        archive.writestr(f"{DEPENDENCY_VERSION}/source.json", json.dumps({"version": DEPENDENCY_VERSION,
            "credit": DEPENDENCY_CREDIT, "sourceUrl": "https://example.org/cshapes", "sourceSha256": "a" * 64}))
    app = Flask(__name__)
    register_historical_geography(app, lambda: None, dependency_archive_path=archive_path)
    client = app.test_client()
    base = "/api/map/historical-geography/colonial-territories/1930"
    query = f"?version={DEPENDENCY_VERSION}"
    response = client.get(f"{base}/features{query}&authority=560&status=mandate")
    assert response.status_code == 200 and response.json["total"] == 1
    assert response.json["facets"]["authorities"] == [{"code": "560", "name": "South Africa", "count": 1}]
    profiles = {item["code"]: item for item in response.json["facets"]["powerProfiles"]}
    assert profiles["235"]["name"] == "Portugal" and profiles["235"]["lastYear"] == 1976
    assert profiles["255"]["name"] == "Germany" and profiles["255"]["lastYear"] == 1916
    assert client.get(f"{base}/features{query}&authority=255").json["total"] == 0
    evidence, = response.json["items"]
    assert evidence["validFrom"] == props["validFrom"] and evidence["boundaryDefined"] is False
    assert client.get(f"{base}/features{query}&status=independent").status_code == 400
    assert client.get(f"{base}/features{query}&authority=200").json["total"] == 0
    registry = app.extensions["historical_boundary_registry"]
    found, provenance = registry.analytical_geometry("colonial-territories", 1930, DEPENDENCY_VERSION, props["id"])
    position = Point(14.5, -24)
    assert found.covers(position) and not shape(feature["geometry"]).covers(position)
    assert provenance["validThrough"] == "1971-06-20" and provenance["authorityName"] == "South Africa"
    assert len(provenance["geometrySha256"]) == 64
    assert registry.analytical_geometry("colonial-territories", 1930, DEPENDENCY_VERSION, props["id"],
                                        analysis_edition="unknown") is None
    assert registry.analytical_geometry("colonial-territories", 1930, DEPENDENCY_VERSION, props["id"],
                                        analysis_edition=DEPENDENCY_VERSION)[0].equals(found)
    assert registry.analytical_geometry("colonial-territories", 1931, DEPENDENCY_VERSION, props["id"]) is None
