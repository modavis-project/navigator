import json
import sqlite3

import mapbox_vector_tile
import pytest

from navigator_app.area_startup import AreaStartup, CONTRACT, CREATE_SCHEMA, area_tile_body


IDENTIFIER = "locadmin:85dbadd1549f7b5ec74e7d8edc9e8b76b292e03671e5f958"
SLUG = "belgië-belgique-belgien~hdut0VSfe17HTn2O3J6LdrKS4DZx5flY"
CORE = "a" * 64


@pytest.fixture
def projection(tmp_path):
    database = tmp_path / "area-startup.sqlite"
    conn = sqlite3.connect(database)
    conn.row_factory = sqlite3.Row
    with conn:
        conn.executescript(CREATE_SCHEMA)
        conn.execute("insert into binding values (?, ?, ?)", (CONTRACT, "1.6.0", CORE))
        conn.execute("insert into area values (?, ?, ?)", (
            IDENTIFIER, json.dumps({"id": IDENTIFIER, "statistics": {"organs": 3}}),
            json.dumps({"group_count": 2, "exact_group_count": 1, "fallback_group_count": 1}),
        ))
        conn.executemany("insert into site values (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (IDENTIFIER, "site:exact", 50.85, 4.35, 0, "venue", "Venue", 2, 2),
            (IDENTIFIER, "site:fallback", 50.86, 4.36, 1, "locality", "Locality", 1, 1),
            ("locadmin:other", "site:other", 50.85, 4.35, 0, "venue", "Other area", 99, 99),
        ])
        tile = area_tile_body(conn, IDENTIFIER, "exact", 5, 16, 10, selectable_grid=True)
        conn.execute("insert into tile values (?, ?, ?, ?, ?, ?)", (IDENTIFIER, "exact", 5, 16, 10, tile))
    conn.close()
    return database


def test_area_projection_is_snapshot_bound_and_resolves_canonical_slug(projection):
    with pytest.raises(ValueError, match="different public snapshot"):
        AreaStartup(projection, release="1.6.0", public_core_sha256="b" * 64)
    reader = AreaStartup(projection, release="1.6.0", public_core_sha256=CORE)
    assert reader.overview(SLUG)["statistics"] == {"organs": 3}
    complete = reader.overview(SLUG, include_map=True)
    assert complete["statistics"]["mappedSites"] == 2
    assert complete["mapCoordinates"] == {"exact": 1, "fallback": 1}
    assert reader.overview("locadmin:missing") is None


def test_area_tiles_use_baked_and_indexed_paths_with_identical_scope(projection):
    reader = AreaStartup(projection, release="1.6.0", public_core_sha256=CORE)
    tile, source = reader.tile(IDENTIFIER, "exact", 5, 16, 10, selectable_grid=True)
    assert source == "area-baked"
    props = mapbox_vector_tile.decode(tile)["organ_sites"]["features"][0]["properties"]
    assert props["siteGroupId"] == "site:exact" and props["entityCount"] == 2
    tile, source = reader.tile(IDENTIFIER, "fallback", 5, 16, 10, selectable_grid=True)
    assert source == "area-index"
    props = mapbox_vector_tile.decode(tile)["organ_sites"]["features"][0]["properties"]
    assert props["siteGroupId"] == "site:fallback" and props["coordinateFallback"] is True
    tile, source = reader.tile(IDENTIFIER, "exact", 5, 16, 10, selectable_grid=False)
    props = mapbox_vector_tile.decode(tile)["organ_sites"]["features"][0]["properties"]
    assert source == "area-index" and props["aggregate"] is True
    assert reader.tile("locadmin:missing", "exact", 5, 16, 10, selectable_grid=True) is None


def test_prepared_organ_page_refreshes_only_supplementary_evidence(projection):
    current = "MDVS:ENTY:FTJR-30J3-3"
    stale = "MDVS:ENTY:TEST-0001-A"
    data = {"organs": {"items": [{"id": current}, {"id": stale, "venueReport": {"kind": "loss"}}]}}
    with sqlite3.connect(projection) as conn:
        conn.execute("update area set overview = ? where identifier = ?", (json.dumps(data), IDENTIFIER))
    conn.close()
    reader = AreaStartup(projection, release="1.6.0", public_core_sha256=CORE)
    reported, other = reader.overview(SLUG)["organs"]["items"]
    assert reported["venueReport"]["kind"] == "destruction"
    assert other == {"id": stale}
