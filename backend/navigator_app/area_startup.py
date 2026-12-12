"""Indexed reads from an optional, immutable area projection of the public POD."""

from collections import defaultdict
from contextlib import closing
import json
import math
from pathlib import Path
import sqlite3

from .map_tiles import (
    PUBLIC_MAP_TILE_RAW_MIN_ZOOM, encode_public_map_tile, public_map_tile_bounds,
    public_map_tile_grid_size, web_mercator_xy,
)
from .public_areas import _identifier_from_route
from .venue_evidence import venue_report


CONTRACT = "modavis.navigator.area-startup/v1"
SITE_COLUMNS = ("site_group_id", "latitude", "longitude", "coordinate_fallback",
                "coordinate_precision", "title", "entity_count", "location_count")
CREATE_SCHEMA = """
    create table binding (contract text not null, release text not null, public_core_sha256 text not null);
    create table area (
        identifier text primary key, overview text not null, map_data text not null
    ) without rowid;
    create table site (
        area_id text not null, site_group_id text not null,
        latitude real not null, longitude real not null, coordinate_fallback integer not null,
        coordinate_precision text not null, title text, entity_count integer not null,
        location_count integer not null, primary key (area_id, site_group_id)
    ) without rowid;
    create index site_viewport on site (area_id, coordinate_fallback, latitude, longitude);
    create table tile (
        area_id text not null, precision text not null, zoom integer not null,
        x integer not null, y integer not null, body blob not null,
        primary key (area_id, precision, zoom, x, y)
    ) without rowid;
"""


def area_map_summary(identifier, data):
    return {
        "areaId": identifier,
        "mappedSites": data["group_count"],
        "mapCoordinates": {"exact": data["exact_group_count"], "fallback": data["fallback_group_count"]},
    }


def area_tile_body(conn, identifier, scope, zoom, x, y, *, selectable_grid):
    bounds = public_map_tile_bounds(zoom, x, y)
    grid = public_map_tile_grid_size(zoom)
    raw = grid is None
    # Match the live tile's buffer at site scale and its single-owner edges at overview scale.
    padding_x = bounds.longitude_span / 64 if raw else 0
    padding_y = (bounds.latitude_max - bounds.latitude_min) / 64 if raw else 0
    scope_value = {"exact": 0, "fallback": 1, "all": None}[scope]
    precision = " and coordinate_fallback = ?" if scope_value is not None else ""
    east = "<" if not raw and x < 2**zoom - 1 else "<="
    north = "<" if not raw and y else "<="
    params = [identifier, max(-180, bounds.longitude_min - padding_x),
              min(180, bounds.longitude_max + padding_x), max(-90, bounds.latitude_min - padding_y),
              min(90, bounds.latitude_max + padding_y)]
    if scope_value is not None:
        params.append(scope_value)
    rows = conn.execute(f"""
        select {", ".join(SITE_COLUMNS)} from site
        where area_id = ? and longitude >= ? and longitude {east} ?
          and latitude >= ? and latitude {north} ? {precision}
        order by site_group_id
    """, params)
    if raw:
        features = (dict(row, group_count=1, aggregate=False) for row in rows)
    else:
        cells = defaultdict(list)
        for row in rows:
            _, projected_y = web_mercator_xy(row["longitude"], row["latitude"])
            column = math.floor((row["longitude"] - bounds.longitude_min) / bounds.longitude_span * grid)
            line = math.floor((projected_y - bounds.projected_y_min) / bounds.projected_y_span * grid)
            cells[(row["coordinate_fallback"], min(grid - 1, max(0, column)), min(grid - 1, max(0, line)))].append(row)
        features = (_grid_feature(rows, fallback, selectable_grid)
                    for (fallback, _, _), rows in sorted(cells.items()))
    return encode_public_map_tile(features, bounds=bounds)


def _grid_feature(rows, fallback, selectable):
    size = len(rows)
    precision = {row["coordinate_precision"] for row in rows}
    longitude = [row["longitude"] for row in rows]
    latitude = [row["latitude"] for row in rows]
    return {
        "longitude": math.fsum(longitude) / size, "latitude": math.fsum(latitude) / size,
        "coordinate_fallback": fallback,
        "coordinate_precision": next(iter(precision)) if len(precision) == 1 else
            "mixed locality precision" if fallback else "mixed persisted position precision",
        "entity_count": sum(row["entity_count"] for row in rows),
        "location_count": sum(row["location_count"] for row in rows),
        "group_count": size, "aggregate": not selectable or size > 1,
        **({"site_group_id": rows[0]["site_group_id"], "title": rows[0]["title"]}
           if selectable and size == 1 else {}),
        **({"west": min(longitude), "south": min(latitude), "east": max(longitude), "north": max(latitude)}
           if selectable else {}),
    }


class AreaStartup:
    def __init__(self, path, *, release, public_core_sha256):
        if not public_core_sha256:
            raise ValueError("An area projection requires a verified public core identity")
        self.release = release
        self.uri = Path(path).resolve().as_uri() + "?mode=ro&immutable=1"
        with closing(self.connect()) as conn:
            binding = conn.execute("select contract, release, public_core_sha256 from binding").fetchall()
        if [tuple(row) for row in binding] != [(CONTRACT, release, public_core_sha256)]:
            raise ValueError("The area projection belongs to a different public snapshot")

    def connect(self):
        conn = sqlite3.connect(self.uri, uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def overview(self, identifier, *, include_map=False):
        with closing(self.connect()) as conn:
            row = conn.execute(
                "select overview, map_data from area where identifier = ?", (_identifier_from_route(identifier),)
            ).fetchone()
        if not row:
            return None
        result = json.loads(row["overview"])
        # The projection can predate the supplementary register. Read the
        # current evidence just as we do for subsequent, live catalogue pages.
        for item in result.get("organs", {}).get("items", ()):
            item.pop("venueReport", None)
            item.update(venue_report(item.get("id"), self.release))
        if include_map:
            summary = area_map_summary(result["id"], json.loads(row["map_data"]))
            result["statistics"]["mappedSites"] = summary["mappedSites"]
            result["mapCoordinates"] = summary["mapCoordinates"]
        return result

    def map_data(self, identifier):
        with closing(self.connect()) as conn:
            row = conn.execute("select map_data from area where identifier = ?", (identifier,)).fetchone()
        return json.loads(row["map_data"]) if row else None

    def tile(self, identifier, scope, zoom, x, y, *, selectable_grid):
        with closing(self.connect()) as conn:
            if selectable_grid and zoom < PUBLIC_MAP_TILE_RAW_MIN_ZOOM:
                cached = conn.execute(
                    "select body from tile where area_id = ? and precision = ? and zoom = ? and x = ? and y = ?",
                    (identifier, scope, zoom, x, y),
                ).fetchone()
                if cached:
                    return cached["body"], "area-baked"
            if conn.execute("select 1 from area where identifier = ?", (identifier,)).fetchone():
                return area_tile_body(conn, identifier, scope, zoom, x, y, selectable_grid=selectable_grid), "area-index"
        return None
