from navigator_app.map_projection import organ_context_geolibre_project, public_site_groups_geojson


def test_source_grid_point_is_a_fallback_in_the_organ_map():
    group = dict(site_group_id="test-grid", longitude=11.5, latitude=51.0,
                 coordinate_fallback=True, coordinate_precision="source_grid_cell",
                 entity_count=1, location_count=1, title="Example church")
    project = organ_context_geolibre_project(
        public_site_groups_geojson([group], coordinate_scope="all"),
        organ_mdvs_id="MDVS:ENTY:TEST-0001-A", organ_title="Example organ",
    )
    scope = project["metadata"]
    assert scope["sourceGridCoordinateCount"] == scope["fallbackCoordinateCount"] == 1
    assert scope["exactCoordinateCount"] == 0
    layer = next(layer for layer in project["layers"] if layer["id"] == scope["layerIds"]["current"][1])
    point, = layer["geojson"]["features"]
    assert point["geometry"]["coordinates"] == [11.5, 51.0]
    assert point["properties"]["coordinatePrecision"] == "source_grid_cell"
    assert point["properties"]["coordinateFallback"] is True
