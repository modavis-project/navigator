"""Instrument evidence is scoped by identity, release and the register version."""

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from navigator_app import catalogue_first_page, public_repository as public
from navigator_app.config import Settings
from navigator_app.map_tiles import PUBLIC_MAP_MARKER_VERSION
from navigator_app.public_app import create_public_app
from navigator_app.venue_evidence import HISTORY_DIGEST, HISTORICAL_STATUSES, historical_status_ids, reported_organ_ids

POD = "1.6.0"
DESTROYED = "MDVS:ENTY:FTJR-30J3-3"
BINDING = {"publicCoreSha256": "a" * 64, "publicManifestSha256": "b" * 64, "sourceReleaseVersion": POD}


def client(version=POD, **methods):
    repo = SimpleNamespace(assert_ready=lambda: {}, release_context=lambda: {},
                           snapshot_binding=lambda: {**BINDING, "sourceReleaseVersion": version}, **methods)
    settings = Settings(uri_release_version=version, public_base_url="https://navigator.example")
    return create_public_app(settings, repository=repo).test_client()


def repository():
    repo = object.__new__(public.PublicReleaseRepository)
    repo.policy = SimpleNamespace(release_version=POD)
    repo.settings = None
    repo.snapshot_binding = lambda: BINDING
    return repo


@pytest.mark.parametrize("status", HISTORICAL_STATUSES)
def test_status_filter_uses_same_organ_as_other_filters(status):
    repo = repository()
    actor = "MDVS:ENTY:BUIL-DER0-1"
    relation, _, params = repo._public_map_relation(
        historical_status=status, location_state="without_venue_report", builder=actor,
    )
    assert params["builder_id"] == actor
    assert params["report_ids"] == list(reported_organ_ids(POD))
    assert params["historical_status_ids"] == list(historical_status_ids(POD, status))
    assert "not (o.mdvs_id=any(%(report_ids)s))" in relation
    condition = "not (o.mdvs_id=any(%(historical_status_ids)s))"
    assert (condition in relation) == (status == "unreported")
    assert "(o.mdvs_id=any(%(historical_status_ids)s))" in relation


def test_catalogue_status_qualifies_query_identity_and_prepared_snapshot(monkeypatch):
    repo = repository()
    calls = []
    monkeypatch.setattr(public, "connect", lambda _: nullcontext(None))

    def page(_, where, params, sort):
        calls.append((where, params))
        return 0, []

    repo._list_organ_page = page
    default = repo.list_organs()
    selected = repo.list_organs(historical_status="destruction")
    assert "history_sha256" not in default["queryIdentity"]["parameters"]
    assert selected["queryIdentity"]["parameters"]["history_sha256"] == HISTORY_DIGEST
    assert selected["queryIdentity"]["parameters"]["historical_status"] == "destruction"
    assert DESTROYED in calls[-1][1]["historical_status_ids"]
    assert selected["queryIdentity"]["sha256"] != default["queryIdentity"]["sha256"]
    assert selected["queryIdentity"] == repo.list_organs(historical_status="destruction", offset=10)["queryIdentity"]
    old = catalogue_first_page.catalogue_snapshot(BINDING)
    monkeypatch.setattr(catalogue_first_page, "HISTORY_DIGEST", "d" * 64)
    assert old != catalogue_first_page.catalogue_snapshot(BINDING)


def test_api_rejects_unknown_ambiguous_stale_and_wrong_version():
    supported, older = client(), client("1.5.6")
    paths = ("/api/organs", "/api/map/summary.json",
             "/api/map/groups/a", "/api/map/areas/example/sites.geojson", "/api/map/tiles/0/0/0.mvt")
    for path in paths:
        for query in ("historical_status=", "historical_status=alive", "historical_status=loss&historical_status=loss",
                      "history_sha256=" + HISTORY_DIGEST):
            assert supported.get(f"{path}?{query}").status_code == 400
        assert older.get(path + "?historical_status=unreported").status_code == 400
        assert supported.get(path + "?historical_status=loss&history_sha256=stale").status_code == 404
    assert supported.get("/api/map/movements.geojson?historical_status=loss").status_code == 400
    assert supported.get("/api/map/project.geolibre.json?mode=events&historical_status=loss").status_code == 400


def test_filter_passes_to_catalogue_area_summary_markers_and_group_members():
    calls = []

    def result(*args, **kwargs):
        calls.append(kwargs.get("historical_status"))
        return {"siteCount": 0}

    def markers(**kwargs):
        result(**kwargs)
        return []

    area = SimpleNamespace(identifier="locadmin:example")
    c = client(list_organs=result, public_map_summary=result, public_map_group_members=result,
               public_map_area_summary=result, public_map_area_site_groups=lambda area, **kwargs: markers(**kwargs),
               public_areas=SimpleNamespace(resolve=lambda _: area), public_map_tile_features=markers)
    paths = ("/api/organs", "/api/map/summary.json", "/api/map/groups/example",
             "/api/map/areas/example/summary.json", "/api/map/areas/example/sites.geojson",
             "/api/map/tiles/0/0/0.mvt")
    for path in paths:
        assert c.get(path + "?historical_status=destruction").status_code == 200
    assert calls == ["destruction"] * len(paths)
    c.get("/api/map/tiles/0/0/0.mvt?historical_status=loss")
    assert calls[-1] == "loss"


def test_organ_context_does_not_transfer_evidence_to_the_builders_other_sites():
    def group(identifier, longitude):
        return {"site_group_id": identifier, "longitude": longitude, "latitude": 51, "entity_count": 1}

    c = client(organ_map_context=lambda _: {
        "mdvsId": DESTROYED, "title": "Dresden", "builderLabel": "Builder",
        "currentGroups": [group("mapsite:original", 13)], "builderGroups": [group("mapsite:other", 14)],
    }, public_relocation_movements=lambda: [])
    project = c.get("/api/organs/FTJR-30J3-3/map-context.geolibre.json").json
    features = {feature["properties"]["siteGroupId"]: feature["properties"]
                for layer in project["layers"] for feature in layer["geojson"]["features"]}
    assert features["mapsite:original"]["venueReport"]["kind"] == "destruction"
    assert "venueReport" not in features["mapsite:other"]


def test_unmapped_organ_keeps_evidence_only_for_the_bound_source_release():
    repo = repository()
    repo.policy.release_version = "1.6.1"
    repo.settings = SimpleNamespace(public_source_release_version=POD)
    repo._resolve_organ_mdvs_id = lambda _: (DESTROYED, None)
    repo._organ_history = lambda _: {"timeline": []}
    card = repo._organ_card({"mdvs_id": DESTROYED})
    state = card["locationReadiness"]
    assert card["coordinates"] is None and state["state"] == "missing"
    assert state["venueReport"]["reports"][0]["kind"] == "destruction"
    assert state["venueReport"] == repo.get_organ_history_bundle("FTJR-30J3-3")["venueReport"]
    repo.settings.public_source_release_version = "1.5.6"
    assert "venueReport" not in repo._organ_card({"mdvs_id": DESTROYED})["locationReadiness"]
    assert "venueReport" not in repo.get_organ_history_bundle("FTJR-30J3-3")
    with pytest.raises(ValueError):
        repo._public_map_relation(historical_status="unreported")


def test_status_filtered_tile_and_style_bind_the_register_not_just_the_pod():
    c = client(public_map_summary=lambda **kwargs: {"groupCount": 1, "bounds": [13, 51, 13, 51]},
               public_map_tile_features=lambda **kwargs: [])
    project = c.get(f"/api/map/project.geolibre.json?markers={PUBLIC_MAP_MARKER_VERSION}&precision=all&historical_status=destruction").json
    style_url = project["basemapStyleUrl"]
    assert "history_sha256=" + HISTORY_DIGEST in style_url
    assert "historical_status=destruction" in style_url
    response = c.get(style_url + "&source_layout=combined")
    assert response.status_code == 200 and not response.cache_control.immutable
    tile, = response.json["sources"]["source-modavis-combined-places-v1"]["tiles"]
    assert "history_sha256=" + HISTORY_DIGEST in tile
    assert "historical_status=destruction" in tile
    tile = tile.format(z=3, x=4, y=2)
    result = c.get(tile)
    assert result.status_code == 200 and not result.cache_control.immutable
    assert c.get(tile.replace(HISTORY_DIGEST, "expired")).status_code == 404


def test_status_facet_counts_are_global_and_exclude_overlapping_reports(monkeypatch):
    repo = repository()
    repo._organ_facets_cache = None
    repo._organ_facets_cache_lock = nullcontext()
    repo._has_entity_exports = lambda: False
    row = SimpleNamespace(fetchall=lambda: [], fetchone=lambda: {"count": 1000})
    monkeypatch.setattr(public, "connect", lambda _: nullcontext(SimpleNamespace(execute=lambda sql: row)))
    facets = repo.organ_facets()
    counts = {entry["state"]: entry["count"] for entry in facets["historicalStatuses"]}
    assert facets["historySha256"] == HISTORY_DIGEST
    assert counts.keys() == set(HISTORICAL_STATUSES)
    assert counts["reported"] == len(set(historical_status_ids(POD, "reported")))
    assert counts["unreported"] + counts["reported"] == 1000
    assert counts["destruction"] == len(set(historical_status_ids(POD, "destruction")))
    repo._organ_facets_cache = None
    repo.policy.release_version = "1.5.6"
    assert "historicalStatuses" not in repo.organ_facets()


def test_place_and_source_links_are_qualified_per_organ_without_mutating_the_source():
    organ = {"id": DESTROYED}
    other = {"id": "MDVS:ENTY:TEST-0001-A"}
    methods = {"get_public_place": lambda _: {"id": "place:example", "organs": [organ, other]},
               "get_public_source": lambda _: {"organ": organ}}
    current = client(**methods)
    first, second = current.get("/api/places/example").json["organs"]
    assert first["venueReport"]["kind"] == "destruction" and second == other
    assert current.get("/api/public/sources/example").json["organ"] == first
    assert "venueReport" not in organ
    previous = client("1.5.6", **methods)
    assert previous.get("/api/places/example").json["organs"] == [organ, other]
    assert previous.get("/api/public/sources/example").json["organ"] == organ
