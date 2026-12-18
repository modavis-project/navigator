from contextlib import contextmanager
from types import SimpleNamespace
from urllib.parse import unquote

import pytest
from werkzeug.datastructures import MultiDict

from navigator_app import public_areas
from navigator_app.config import Settings
from navigator_app.db import query_deadline
from navigator_app.public_app import create_public_app
from navigator_app.public_repository import PublicReleaseRepository


LOWER_SAXONY = "locadmin:6d7c300a7d6c613086981f120595002474fa100ae6a77df8"
GERMANY = "locadmin:aa4b70296a6bc8fee0a50762b274af415814793426b7a6f4"
BREMEN_STATE = "locadmin:af6ea5248938f9a55f481a48264a7f1886e56e8ce391b67c"
BREMEN_MUNICIPALITY = "locadmin:360b22fb81e213b0657a66577888514d5792cb4702d84b6e"
HAMBURG = "locadmin:hamburg"
WINTERHUDE = "locadmin:a26265a2d2ef46e15626e6f6c7ccd860da006ea57738dca2"


def indexed_area(identifier, title, role, support=1, place_ids=(), **hierarchy):
    return {"identifier": identifier, "title": title, "role": role, "hierarchy": hierarchy,
            "support": support, "place_ids": place_ids}


@pytest.fixture
def index():
    return public_areas.AreaIndex([
        indexed_area(GERMANY, "Deutschland", "country"),
        indexed_area(LOWER_SAXONY, "Niedersachsen", "region", country="Deutschland"),
        indexed_area("locadmin:unrelated", "Niedersachsen", "region", country="A different country"),
        indexed_area(HAMBURG, "Hamburg", "municipality", support=23, place_ids=["MDVS:LOCN:PLACE-01"], country="Deutschland"),
        indexed_area("locadmin:berks", "Hamburg", "municipality", county="Berks", country="United States"),
        indexed_area(WINTERHUDE, "Winterhude", "district", municipality="Hamburg", country="Deutschland"),
        indexed_area(BREMEN_STATE, "Freie Hansestadt Bremen", "region", country="Deutschland"),
        indexed_area(BREMEN_MUNICIPALITY, "Bremen", "municipality", support=17,
                     region="Freie Hansestadt Bremen", country="Deutschland"),
        indexed_area("locadmin:street", "Organ Street", "street", municipality="Hamburg"),
    ])


def test_lookup_uses_full_names_context_or_a_retained_identifier(index):
    for query in ("Hamburg Winterhude", "winterhude, Hamburg"):
        assert [(area.identifier, field) for area, field in index.matches(query, 6)] == [(WINTERHUDE, "context")]
    assert not index.matches("Hamburg Winter", 6)
    assert not index.matches("Organ Street", 6)
    assert [(area.identifier, field) for area, field in index.matches(WINTERHUDE, 6)] == [(WINTERHUDE, "identifier")]


def test_named_alias_and_ambiguous_names(index):
    [(saxony, field)] = index.matches("lower saxony", 6)
    assert field == "name"
    assert saxony.identifier == LOWER_SAXONY
    assert saxony.link() == {
        "id": LOWER_SAXONY, "title": "Niedersachsen", "type": "region",
        "context": "Deutschland", "url": "/areas/niedersachsen~bXwwCn1sYTCGmB8SBZUAJHT6EArmp334",
    }
    [(german_hamburg, _), (american_hamburg, _)] = index.matches("hamburg", 6)
    assert german_hamburg.identifier == HAMBURG
    assert american_hamburg.link()["context"] == "Berks, United States"
    assert [area.identifier for area, _ in index.matches("Hamburg Berks", 6)] == ["locadmin:berks"]


def test_country_alias_and_bremen_state_and_city(index):
    assert [(area.identifier, field) for area, field in index.matches("Germany", 6)] == [(GERMANY, "name")]
    assert index.by_id[GERMANY].link()["title"] == "Deutschland"
    assert [area.identifier for area, _ in index.matches("Winterhude Hamburg Germany", 6)] == [WINTERHUDE]
    assert [area.identifier for area, _ in index.suggest("Bremen Germany", 6)] == [BREMEN_MUNICIPALITY, BREMEN_STATE]
    assert [area.identifier for area, _ in index.suggest("Bremen", 6)] == [BREMEN_MUNICIPALITY, BREMEN_STATE]
    assert [area.identifier for area, _ in index.matches("State of Bremen", 6)] == [BREMEN_STATE]


def test_short_route_retains_every_identifier_byte_and_survives_label_edits(index):
    area = index.by_id[WINTERHUDE]
    route = unquote(area.link()["url"].removeprefix("/areas/"))
    assert route == "winterhude~omJlotLvRuFWJub2x8zYYNoAbqV3ONyi"
    assert public_areas._identifier_from_route(route) == WINTERHUDE
    assert public_areas._identifier_from_route(route.replace("winterhude", "former-name")) == WINTERHUDE
    assert public_areas._identifier_from_route(route + "!") is None
    assert index.matches(route, 1) == [(area, "identifier")]


def test_finder_suggests_names_and_qualified_prefixes_without_broadening_discovery(index):
    for query in ("haMBurg Wint", "wInt Hamburg", "wint Hamburg Deutschland", "Winterhude, Hamburg, Deutschland"):
        assert [area.identifier for area, _ in index.suggest(query, 6)] == [WINTERHUDE]
    assert index.matches("Hamburg Wint", 6) == []
    assert index.suggest("w", 6) == []
    assert [area.identifier for area, _ in index.suggest("lower sax", 6)] == [LOWER_SAXONY]


def test_startup_warmup_restores_the_budget_and_a_failed_read_can_retry(monkeypatch):
    rows = [indexed_area(HAMBURG, "Hamburg", "municipality", country="Deutschland")]
    reads = []

    class Connection:
        def execute(self, sql, *parameters):
            if sql != public_areas.AREA_INDEX_SQL:
                return SimpleNamespace(fetchone=lambda: {"available": True})
            reads.append(query_deadline.get())
            if len(reads) == 1:
                raise TimeoutError("exhausted startup budget")
            return SimpleNamespace(fetchall=lambda: rows)

    @contextmanager
    def read(_settings):
        yield Connection()

    monkeypatch.setattr(public_areas, "connect", read)
    areas = public_areas.PublicAreas(None)
    with pytest.raises(TimeoutError):
        areas.warm_index()
    assert reads[0] is not None and query_deadline.get() is None
    assert [area.identifier for area, _ in areas.search("Hamburg", 1)] == [HAMBURG]
    areas.warm_index()
    assert reads[1:] == [None]
    assert query_deadline.get() is None


def test_detail_returns_distinct_counts_and_independent_pages(index, monkeypatch):
    observed_queries = []
    organs = [
        {"id": "MDVS:ENTY:TEST-0001-A", "title": "Example Organ"},
        {"id": "MDVS:ENTY:TEST-0002-B", "title": "Second Organ"},
    ]

    class Connection:
        def execute(self, sql, bound):
            observed_queries.append((sql, bound))
            offset = bound["organ_offset"]
            return SimpleNamespace(fetchone=lambda: {
                "parents": [GERMANY], "children": [WINTERHUDE],
                "organ_count": 2, "place_count": 1, "organ_total": len(organs),
                "map_data": {"group_count": 1, "exact_group_count": 1, "fallback_group_count": 0, "inline_groups": []},
                "organs": organs[offset:offset + bound["organ_limit"]],
            })

    @contextmanager
    def read(_settings):
        yield Connection()

    monkeypatch.setattr(public_areas, "connect", read)
    areas = public_areas.PublicAreas(None)
    areas._index = index
    area = areas.detail(HAMBURG, child_offset=1, organ_offset=1)
    assert area["statistics"] == {"organs": 2, "places": 1, "mappedSites": 1}
    assert area["mapCoordinates"] == {"exact": 1, "fallback": 0}
    assert area["children"] == {"items": [], "total": 1, "offset": 1, "limit": 12}
    assert area["organs"] == {
        "items": [{"id": "MDVS:ENTY:TEST-0002-B", "title": "Second Organ", "url": "/organs/TEST-0002-B"}],
        "total": 2, "offset": 1, "limit": 12,
    }
    assert [parent["title"] for parent in area["parents"]] == ["Deutschland"]
    assert observed_queries[0][1] == {
        "identifier": HAMBURG, "inline_limit": public_areas.INLINE_MAP_SITES,
        "organ_offset": 1, "organ_limit": public_areas.ORGAN_PAGE_SIZE,
        "place_ids": ["MDVS:LOCN:PLACE-01"],
    }
    assert "limit %(organ_limit)s offset %(organ_offset)s" in observed_queries[0][0]
    first = areas.detail(HAMBURG, child_offset=0, organ_offset=0)
    assert first["statistics"] == area["statistics"]
    assert [child["id"] for child in first["children"]["items"]] == [WINTERHUDE]
    assert [organ["id"] for organ in first["organs"]["items"]] == ["MDVS:ENTY:TEST-0001-A", "MDVS:ENTY:TEST-0002-B"]
    assert not areas.detail(HAMBURG, child_offset=4, organ_offset=30)["organs"]["items"]
    assert areas.map_data(index.by_id[HAMBURG]) == {
        "group_count": 1, "exact_group_count": 1, "fallback_group_count": 0, "inline_groups": [],
    }
    assert areas.detail("unknown", child_offset=0, organ_offset=0) is None
    assert areas.detail(HAMBURG, child_offset=1, organ_offset=1) == area
    assert len(observed_queries) == 3


def test_area_records_load_without_map_and_are_reused_for_full_detail(index, monkeypatch):
    queries = []
    map_data = {"group_count": 0, "exact_group_count": 0, "fallback_group_count": 0}

    class Connection:
        def execute(self, sql, bound):
            queries.append(sql)
            assert bound["identifier"] == HAMBURG
            if sql == public_areas.AREA_MAP_SQL:
                row = map_data
            else:
                assert sql == public_areas.AREA_DETAIL_WITHOUT_MAP_SQL
                row = {
                    "parents": [GERMANY], "children": [WINTERHUDE],
                    "organ_count": 1, "place_count": 1, "organ_total": 1,
                    "organs": [{"id": "MDVS:ENTY:TEST-0001-A", "title": "Example organ"}],
                }
            return SimpleNamespace(fetchone=lambda: row)

    @contextmanager
    def read(_settings):
        yield Connection()

    monkeypatch.setattr(public_areas, "connect", read)
    areas = public_areas.PublicAreas(None)
    areas._index = index
    detail = areas.detail(HAMBURG, child_offset=0, organ_offset=0, include_map=False)
    assert detail["statistics"] == {"organs": 1, "places": 1}
    assert "mapCoordinates" not in detail
    assert detail["organs"]["items"][0]["url"] == "/organs/TEST-0001-A"
    assert detail["children"]["items"][0]["id"] == WINTERHUDE
    assert queries == [public_areas.AREA_DETAIL_WITHOUT_MAP_SQL]

    def busy_map_lock(_identifier):
        pytest.fail("Cached area records must not wait for a pending map calculation")

    with monkeypatch.context() as context:
        context.setattr(areas, "_projection_lock", busy_map_lock)
        assert areas.detail(HAMBURG, child_offset=0, organ_offset=0, include_map=False) == detail

    full = areas.detail(HAMBURG, child_offset=0, organ_offset=0)
    assert full["statistics"] == {"organs": 1, "places": 1, "mappedSites": 0}
    assert full["mapCoordinates"] == {"exact": 0, "fallback": 0}
    assert full["organs"] == detail["organs"]
    assert full["children"] == detail["children"]
    assert areas.detail(HAMBURG, child_offset=0, organ_offset=0, include_map=False) == detail
    assert areas.map_data(index.by_id[HAMBURG]) == map_data
    assert areas.snapshot_area(index.by_id[HAMBURG]) == {"overview": detail, "map": map_data}
    assert queries == [public_areas.AREA_DETAIL_WITHOUT_MAP_SQL, public_areas.AREA_MAP_SQL]


def test_area_tile_queries_bound_geography_before_documented_membership(monkeypatch):
    observed = []

    class Connection:
        def execute(self, sql, bound):
            observed.append((sql, bound))
            return SimpleNamespace(fetchall=lambda: [])

    @contextmanager
    def read(_settings):
        yield Connection()

    monkeypatch.setattr("navigator_app.public_repository.connect", read)
    repo = PublicReleaseRepository(Settings())
    assert repo.public_map_tile_features(zoom=5, tile_x=16, tile_y=10, coordinate_scope="exact",
                                         area_identifier=HAMBURG) == []
    sql, bound = observed.pop()
    assert "with tile_sites as materialized" in sql
    assert "g.longitude between %(min_lon)s and %(max_lon)s" in sql
    assert "from tile_sites g" in sql
    assert "join lateral" in sql and "limit 1) area_member on true" in sql
    assert "r.source_location_mdvs_id, r.canonical_target_mdvs_id" in sql
    assert bound["identifier"] == HAMBURG
    assert repo.public_map_tile_features(zoom=5, tile_x=16, tile_y=10, coordinate_scope="exact") == []
    assert "tile_sites" not in observed.pop()[0]


def test_area_panel_routes_search_full_membership_and_keep_the_lists_independent(index, monkeypatch):
    child_names = [f"Area {number:02}" for number in range(13)] + ["Rödelsee"]
    children = [
        {"id": f"locadmin:child-{number}", "title": name, "type": "town", "url": f"/areas/child-{number}"}
        for number, name in enumerate(child_names)
    ]
    organs = [
        {"id": f"MDVS:ENTY:{number:04}", "title": f"Example Church Organ {number:02}"}
        for number in range(13)
    ] + [{"id": "MDVS:ENTY:TEST", "title": "Katholische Kirche, Prichsenstadt"}]
    areas = public_areas.PublicAreas(None)
    areas._index = index

    def projection(area, *, organ_offset, include_map):
        assert area.identifier == WINTERHUDE and organ_offset == 0 and include_map is False
        return {"children": children}

    class Connection:
        def execute(self, sql, bound):
            assert sql == public_areas.AREA_ORGAN_SEARCH_SQL
            assert bound["identifier"] == WINTERHUDE
            return SimpleNamespace(fetchall=lambda: organs)

    @contextmanager
    def read(_settings):
        yield Connection()

    monkeypatch.setattr(areas, "_projection", projection)
    monkeypatch.setattr(public_areas, "connect", read)
    repo = SimpleNamespace(assert_ready=lambda: {}, public_areas=areas)
    client = create_public_app(Settings(uri_release_version="1.6.0"), repository=repo).test_client()
    path = "/api" + index.by_id[WINTERHUDE].link()["url"]
    assert all(item["title"] != "Rödelsee" for item in client.get(f"{path}/children").json["items"])
    children_result = client.get(f"{path}/children", query_string={"q": "RODELSEE"}).json
    assert children_result == {"items": children[-1:], "total": 1, "offset": 0, "limit": 12}
    assert client.get(f"{path}/children?q=prichsenstadt").json["total"] == 0
    assert client.get(f"{path}/organs?q=rodel").json["total"] == 0
    organ_result = client.get(f"{path}/organs", query_string={"q": "prichsen KIRCHE"}).json
    assert organ_result["items"] == [
        {"id": "MDVS:ENTY:TEST", "title": "Katholische Kirche, Prichsenstadt", "url": "/organs/TEST"},
    ]
    assert organ_result["total"] == 1
    assert client.get(f"{path}/organs?q=organ&offset=12").json == {
        "items": [{"id": "MDVS:ENTY:0012", "title": "Example Church Organ 12", "url": "/organs/0012"}],
        "total": 13, "offset": 12, "limit": 12,
    }
    assert client.get(f"{path}/organs?q=organ&offset=36").json["total"] == 13
    assert client.get(f"{path}/organs?q=organ&offset=36").json["items"] == []
    assert client.get(f"{path}/organs", query_string={"q": "%_"}).json["total"] == 0
    for query in ("q=one&q=two", "offset=-1", "offset=0&offset=1", "offset=1000001",
                  "q=" + "a" * 201, "include_map=1"):
        assert client.get(f"{path}/organs?{query}").status_code == 400
    assert client.get("/api/areas/locadmin:missing/children").status_code == 404


@pytest.mark.parametrize("args", [
    [("q", "a"), ("q", "b")], [("unknown", "area")], [("q", "x" * 201)],
])
def test_lookup_rejects_ambiguous_or_unbounded_queries(args):
    with pytest.raises(ValueError):
        public_areas.validate_lookup(MultiDict(args))


@pytest.mark.parametrize("args", [
    [("organ_offset", "-1")], [("organ_offset", "0"), ("organ_offset", "1")],
    [("child_offset", "1000001")], [("child_offset", "１")], [("q", "area")],
    [("include_map", "false")], [("include_map", "0"), ("include_map", "1")],
])
def test_detail_rejects_invalid_options(args):
    with pytest.raises(ValueError):
        public_areas.area_detail_options(MultiDict(args))


def test_detail_options_preserve_legacy_defaults_and_accept_map_deferral():
    assert public_areas.area_detail_options(MultiDict()) == {
        "child_offset": 0, "organ_offset": 0, "include_map": True,
    }
    assert public_areas.area_detail_options(MultiDict({"organ_offset": "12", "include_map": "0"})) == {
        "child_offset": 0, "organ_offset": 12, "include_map": False,
    }


def test_area_view_fits_documented_extent_without_an_inferred_polygon():
    bounds = [9.9842, 53.5849, 10.0221, 53.6085]
    view = public_areas.area_map_view(bounds)
    assert view["center"] == [(bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2]
    assert 11 < view["zoom"] <= 14
    assert public_areas.area_map_view([9.9842, 53.5849, 9.9842, 53.5849])["zoom"] == 14


def test_map_area_summary_counts_distinct_organs_at_selected_precision(index):
    area = index.by_id[WINTERHUDE]
    organ_counts = {
        "mapped_organ_count": 6, "exact_mapped_organ_count": 5, "fallback_mapped_organ_count": 3,
    }
    repo = PublicReleaseRepository.__new__(PublicReleaseRepository)
    repo.public_areas = SimpleNamespace(
        resolve=index.by_id.get,
        map_data=lambda _area: {
            "exact_group_count": 4, "fallback_group_count": 2, "mapped_organ_counts": organ_counts,
        },
    )
    exact = repo.public_map_area_summary(WINTERHUDE, coordinate_scope="exact")
    fallback = repo.public_map_area_summary(WINTERHUDE, coordinate_scope="fallback")
    all_sites = repo.public_map_area_summary(WINTERHUDE, coordinate_scope="all")
    assert exact["area"] == area.link()
    assert exact["countsScope"] == "documented_area_membership"
    assert (exact["groupCount"], exact["mappedOrganCount"], exact["fallbackGroupCount"]) == (4, 5, 0)
    assert (fallback["groupCount"], fallback["mappedOrganCount"], fallback["exactGroupCount"]) == (2, 3, 0)
    # One organ can be at multiple sites or have both precision classes.
    assert (all_sites["groupCount"], all_sites["mappedOrganCount"]) == (6, 6)
    assert all_sites["siteExpansionAvailable"] is True
    assert repo.public_map_area_summary("locadmin:unknown", coordinate_scope="all") is None


@pytest.mark.parametrize("lookup", ["indexed", "missing", "legacy"])
def test_area_summary_prefers_verified_counts_and_falls_back_when_absent(index, lookup):
    data = {
        "exact_group_count": 12000, "fallback_group_count": 4931,
        "mapped_organ_counts": {
            "mapped_organ_count": 23941, "exact_mapped_organ_count": 12357,
            "fallback_mapped_organ_count": 11585,
        },
    }
    calls = []

    def compute(area):
        calls.append(area.identifier)
        return data

    repo = PublicReleaseRepository.__new__(PublicReleaseRepository)
    repo.public_areas = SimpleNamespace(resolve=index.by_id.get, map_data=compute)
    entries = {"indexed": data, "missing": None, "legacy": {"group_count": 16931, "mapped_organ_counts": {"entity_count": 25000}}}
    repo.area_startup = SimpleNamespace(map_data={GERMANY: entries[lookup]}.get)
    for scope, groups, organs in (("all", 16931, 23941), ("exact", 12000, 12357), ("fallback", 4931, 11585)):
        summary = repo.public_map_area_summary(GERMANY, coordinate_scope=scope)
        assert summary["siteExpansionAvailable"] is False
        assert (summary["groupCount"], summary["mappedOrganCount"]) == (groups, organs)
    assert calls == ([] if lookup == "indexed" else [GERMANY] * 3)


def test_map_area_summary_reuses_map_catalogue_filters(index):
    repo = PublicReleaseRepository.__new__(PublicReleaseRepository)
    calls = []

    def counts(area, clauses, params):
        calls.append((area.identifier, clauses, params))
        return {"exact_group_count": 1, "fallback_group_count": 0, "exact_mapped_organ_count": 2}

    repo.public_areas = SimpleNamespace(resolve=index.by_id.get, filtered_map_counts=counts)
    repo.area_startup = SimpleNamespace(map_data=lambda _: pytest.fail("filtered counts must use the catalogue"))
    summary = repo.public_map_area_summary(WINTERHUDE, coordinate_scope="exact", query="Organ", source="fixture")
    assert (summary["groupCount"], summary["mappedOrganCount"]) == (1, 2)
    identifier, clauses, params = calls[0]
    assert identifier == WINTERHUDE
    assert any("organ_search_document" in clause for clause in clauses)
    assert any("source_membership" in clause for clause in clauses)
    assert params["source"] == "fixture"

@pytest.mark.parametrize("count,available", [(0, False), (24, True), (25, False)])
def test_map_area_summary_advertises_only_small_nonempty_expansions(index, count, available):
    repo = PublicReleaseRepository.__new__(PublicReleaseRepository)
    repo.public_areas = SimpleNamespace(resolve=index.by_id.get, map_data=lambda _area: {
        "exact_group_count": count, "fallback_group_count": 0,
        "mapped_organ_counts": {"exact_mapped_organ_count": 31},
    })
    summary = repo.public_map_area_summary(WINTERHUDE, coordinate_scope="exact")
    assert summary["siteExpansionAvailable"] is available


def map_site_fixture(site, *, fallback=False, count=2):
    return {"site_group_id": site, "longitude": 10.1, "latitude": 53.6, "title": "Fixture site",
            "coordinate_fallback": int(fallback), "coordinate_precision": "locality" if fallback else "venue",
            "entity_count": count, "location_count": count + 1}


def test_area_site_expansion_uses_the_sidecar_and_bounds_filtered_queries(index, monkeypatch):
    venue = map_site_fixture("mapsite:venue")
    locality = map_site_fixture("mapsite:locality", fallback=True)
    small = {"group_count": 2, "exact_group_count": 1, "fallback_group_count": 1,
             "inline_groups": [venue, locality]}
    non_inline = {"group_count": 25, "exact_group_count": 24, "fallback_group_count": 1,
                  "inline_groups": None}
    zero = {"group_count": 0, "exact_group_count": 0, "fallback_group_count": 0, "inline_groups": []}
    available = {WINTERHUDE: small, GERMANY: non_inline, HAMBURG: zero}
    monkeypatch.setattr("navigator_app.area_startup.AreaStartup", lambda *_args, **_kwargs: SimpleNamespace(map_data=available.get))
    calls = []

    def grouped(area, *, coordinate_scope, **filters):
        calls.append((area.identifier, coordinate_scope, {key: value for key, value in filters.items() if value}))
        return [map_site_fixture(f"mapsite:{number}") for number in range(25)] if filters.get("query") == "Broad" else [venue]

    def unprepared(_area):
        pytest.fail("Provided map projection should avoid the unprepared query")

    repo = SimpleNamespace(assert_ready=lambda: {}, source_release_version="1.6.0",
                           snapshot_binding=lambda: {"publicCoreSha256": "a" * 64},
                           release_context=lambda: {"releaseVersion": "1.6.0"},
                           public_areas=SimpleNamespace(resolve=index.by_id.get, map_data=unprepared),
                           public_map_area_site_groups=grouped,
                           public_map_area_summary=lambda _identifier, **_filters: {"siteExpansionAvailable": True})
    settings = Settings(uri_release_version="1.6.0", area_startup_db_path="fixture")
    client = create_public_app(settings, repository=repo).test_client()
    pin = client.get("/api/release-context").json["readSnapshot"]
    endpoint = "/api/map/areas/" + WINTERHUDE
    result = client.get(endpoint + "/sites.geojson", query_string={"precision": "all", "snapshot": pin})
    assert result.status_code == 200 and result.headers["X-Navigator-Area-Startup"] == "snapshot"
    assert result.json["type"] == "FeatureCollection"
    assert result.json["metadata"]["areaId"] == WINTERHUDE
    assert [feature["properties"]["siteGroupId"] for feature in result.json["features"]] == ["mapsite:locality", "mapsite:venue"]
    assert [feature["properties"]["entityCount"] for feature in result.json["features"]] == [2, 2]
    exact = client.get(endpoint + "/sites.geojson?precision=exact").json
    assert exact["metadata"]["exactGroupCount"] == 1 and exact["metadata"]["fallbackGroupCount"] == 0
    assert exact["features"][0]["geometry"]["coordinates"] == [10.1, 53.6]
    assert client.get(f"/api/map/areas/{HAMBURG}/sites.geojson?precision=all").json["features"] == []
    assert client.get(f"/api/map/areas/{GERMANY}/sites.geojson?precision=all").status_code == 413
    assert not calls

    filtered = {"precision": "exact", "q": "Church", "builder": "Bach", "source": "fixture", "snapshot": pin}
    result = client.get(endpoint + "/sites.geojson", query_string=filtered)
    assert result.status_code == 200 and "X-Navigator-Area-Startup" not in result.headers
    assert result.json["metadata"]["featureCount"] == 1
    assert calls[-1] == (WINTERHUDE, "exact", {"query": "Church", "builder": "Bach", "source": "fixture"})
    filtered["q"] = "Broad"
    too_many = client.get(endpoint + "/sites.geojson", query_string=filtered)
    assert too_many.status_code == 413 and too_many.json["maximumSites"] == 24
    assert client.get(f"/api/map/areas/{GERMANY}/sites.geojson?precision=exact").status_code == 200
    assert calls[-1] == (GERMANY, "exact", {})
    assert client.get("/api/map/areas/locadmin:unknown/sites.geojson").status_code == 404
    assert client.get(endpoint + "/sites.geojson?precision=all&precision=exact").status_code == 400
    assert client.get(endpoint + "/sites.geojson?area=wrong").status_code == 400
    assert client.get(endpoint + "/sites.geojson", query_string={"snapshot": "b" * 64}).status_code == 404
    assert client.get(endpoint + "/summary.json", query_string={"snapshot": pin}).status_code == 200


def test_map_site_members_use_the_same_documented_area_for_total_and_page(index, monkeypatch):
    site = "mapsite:venue"
    observed = []
    inside = {"organ_mdvs_id": "MDVS:ENTY:INSIDE", "title": "Inside organ"}
    outside = {"organ_mdvs_id": "MDVS:ENTY:OUTSIDE", "title": "Outside organ"}

    class Connection:
        def execute(self, sql, bound):
            observed.append((sql, bound.copy()))
            scoped = public_areas.AREA_MAP_MEMBER_EXISTS in sql
            return SimpleNamespace(fetchone=lambda: map_site_fixture(site, count=1 if scoped else 2),
                                   fetchall=lambda: [inside] if scoped else [inside, outside])

    @contextmanager
    def connect(_settings):
        yield Connection()

    monkeypatch.setattr("navigator_app.public_repository.connect", connect)
    repo = PublicReleaseRepository(Settings())
    repo.public_areas = SimpleNamespace(resolve=index.by_id.get)
    unscoped = repo.public_map_group_members(site, source="fixture")
    assert unscoped["total"] == 2 and len(unscoped["items"]) == 2
    assert all("identifier" not in bound for _, bound in observed)
    observed.clear()
    scoped = repo.public_map_group_members(site, area_identifier=WINTERHUDE, source="fixture")
    assert scoped["total"] == 1 and [item["organMdvsId"] for item in scoped["items"]] == [inside["organ_mdvs_id"]]
    assert all(public_areas.AREA_MAP_MEMBER_EXISTS in sql and bound["identifier"] == WINTERHUDE
               and bound["source"] == "fixture" for sql, bound in observed)
    with pytest.raises(ValueError, match="unknown public map area"):
        repo.public_map_group_members(site, area_identifier="locadmin:unknown")


def test_browse_area_records_preserves_scope_and_validates_cursor():
    requests = []

    def records(**kwargs):
        requests.append(kwargs)
        return {"items": [], "total": 0} if kwargs["area_identifier"] == GERMANY else None

    repo = SimpleNamespace(assert_ready=lambda: {}, source_release_version="1.6.0",
                           snapshot_binding=lambda: {"publicCoreSha256": "a" * 64},
                           release_context=lambda: {"releaseVersion": "1.6.0"},
                           public_map_records=records)
    client = create_public_app(Settings(uri_release_version="1.6.0"), repository=repo).test_client()
    path = "/api/map/records.json"
    pin = client.get("/api/release-context").json["readSnapshot"]
    filters = {"area": GERMANY, "q": "Kirche", "precision": "exact",
               "snapshot": pin, "record_q": "Bremen", "after": "MDVS:ENTY:ABCD-1234-E"}
    assert client.get(path, query_string=filters).json["items"] == []
    request, = requests
    assert request["area_identifier"] == GERMANY and request["coordinate_scope"] == "exact"
    assert request["record_query"] == "Bremen" and request["query"] == "Kirche"
    assert request["after"] == filters["after"] and request["limit"] == 12
    for extra in ({"after": "invalid"}, {"limit": 25}, {"area": ""}, {"bbox": "0,0,1,1"}):
        assert client.get(path, query_string={**filters, **extra}).status_code == 400
    assert client.get(path, query_string=[("area", GERMANY), ("area", HAMBURG)]).status_code == 400
    assert client.get(path, query_string={**filters, "snapshot": "stale"}).status_code == 404
    assert len(requests) == 1
    assert client.get(path, query_string={"area": "locadmin:unknown"}).status_code == 404


def test_large_areas_probe_ordered_labels_and_keep_exact_coordinate_membership(monkeypatch):
    seen = []
    records = [
        {"mdvs_id": f"MDVS:ENTY:{number}", "label": f"Organ {number}", "site_group_id": f"site:{number}",
         "site_title": f"Venue {number}", "longitude": 10, "latitude": 51,
         "coordinate_source": "record", "coordinate_fallback": 0, "coordinate_precision": "venue"}
        for number in range(3)
    ]
    probe = records

    class Connection:
        def execute(self, sql, params, **options):
            seen.append((sql, params, options))
            return SimpleNamespace(fetchall=lambda: probe if "probe_limit)s" in sql else records[:2])

    @contextmanager
    def connect(_):
        yield Connection()

    monkeypatch.setattr("navigator_app.public_repository.connect", connect)
    repo = PublicReleaseRepository(Settings())
    area = SimpleNamespace(identifier="locadmin:country", link=lambda: {"id": "locadmin:country"})
    places = [f"place:{i}" for i in range(24000)]
    repo.public_areas = SimpleNamespace(
        resolve=lambda identifier: area,
        index=lambda: SimpleNamespace(candidate_places={area.identifier: places}),
    )
    args = {"area_identifier": area.identifier, "coordinate_scope": "exact", "after": "MDVS:ENTY:PREVIOUS"}
    page = repo.public_map_records(**args, limit=2)
    assert page["area"] == area.link() and page["next"] == records[1]["mdvs_id"]
    (sql, params, options), = seen
    assert "area_site_members" not in sql and "limit %(probe_limit)s" in sql
    assert "order by o.sort_label, o.mdvs_id" in sql and "anchor.mdvs_id = %(after)s" in sql
    assert "c.source_organ_mdvs_id = m.source_organ_mdvs_id" in sql
    assert "r.route_id = c.place_route_id" in sql and "place_administrative_containment" in sql
    assert params["identifier"] == area.identifier and params["coordinate_fallback"] == 0
    assert options == {"prepare": False}

    # Exactly a page of matches cannot establish that the cursor is exhausted.
    seen.clear()
    probe = records[:2]
    del args["after"]
    page = repo.public_map_records(**args, limit=2)
    assert page["next"] is None and len(seen) == 2
    assert "from area_site_members m" in seen[1][0] and seen[1][1]["place_ids"] == places

    seen.clear()
    repo.public_map_records(**args, limit=2, record_query="Berlin")
    assert len(seen) == 2 and "area_member on true" in seen[1][0]
    for sql, params, _ in seen:
        assert "ILIKE %(record_q)s" in sql and params["record_q"] == "%Berlin%"
        assert "place_administrative_containment" in sql and "place_ids" not in params
