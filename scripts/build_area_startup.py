#!/usr/bin/env python3
"""Build a read-only area startup database from a bound public POD reader."""

import argparse
from contextlib import closing
import json
import math
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import NamedTemporaryFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from navigator_app.area_startup import CONTRACT, CREATE_SCHEMA, SITE_COLUMNS, area_tile_body
from navigator_app.config import load_settings
from navigator_app.map_tiles import PUBLIC_MAP_TILE_RAW_MIN_ZOOM, WEB_MERCATOR_HALF_WORLD, web_mercator_xy
from navigator_app.public_areas import area_map_view
from navigator_app.public_repository import PublicReleaseRepository


def first_view_tiles(extent):
    west, south, east, north = extent
    _, bottom = web_mercator_xy(west, south)
    _, top = web_mercator_xy(east, north)
    initial = math.floor(area_map_view(extent)["zoom"])
    for z in range(max(0, initial - 1), min(initial + 3, PUBLIC_MAP_TILE_RAW_MIN_ZOOM - 1) + 1):
        size = 2**z
        x0 = max(0, math.floor(size * (west + 180) / 360))
        x1 = min(size - 1, math.floor(size * (east + 180) / 360))
        y0 = max(0, math.floor(size * (1 - top / WEB_MERCATOR_HALF_WORLD) / 2))
        y1 = min(size - 1, math.floor(size * (1 - bottom / WEB_MERCATOR_HALF_WORLD) / 2))
        # Cover the full starting view on different screen sizes and keep
        # detailed tiles on demand for unusually wide or tall extents.
        if (x1 - x0 + 1) * (y1 - y0 + 1) <= 64:
            for x in range(x0, x1 + 1):
                for y in range(y0, y1 + 1):
                    yield z, x, y


def build(repo, areas, output):
    repo.assert_ready()
    binding = repo.snapshot_binding()
    core = binding.get("publicCoreSha256")
    release = binding["sourceReleaseVersion"]
    if not core:
        raise ValueError("The projection needs the verified public core identity")
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, suffix=".sqlite", delete=False) as pending:
        temporary = Path(pending.name)
    try:
        with closing(sqlite3.connect(temporary)) as conn:
            conn.row_factory = sqlite3.Row
            conn.executescript(CREATE_SCHEMA)
            conn.execute("insert into binding values (?, ?, ?)", (CONTRACT, release, core))
            for area in areas:
                data = repo.public_areas.snapshot_area(area)
                map_data = data["map"]
                conn.execute("insert into area values (?, ?, ?)", (
                    area.identifier, json.dumps(data["overview"], ensure_ascii=False),
                    json.dumps(map_data, ensure_ascii=False),
                ))
                sites = conn.executemany("insert into site values (?, ?, ?, ?, ?, ?, ?, ?, ?)", (
                    (area.identifier, *(row[column] for column in SITE_COLUMNS))
                    for row in repo.public_areas.snapshot_sites(area)
                )).rowcount
                if sites != map_data["group_count"]:
                    raise ValueError(f"{area.identifier}: map summary and site projection differ")
                if map_data["inline_groups"] is None:
                    for precision in ("exact", "fallback"):
                        if not map_data[f"{precision}_group_count"]:
                            continue
                        for z, x, y in first_view_tiles(map_data[f"{precision}_bounds"]):
                            body = area_tile_body(conn, area.identifier, precision, z, x, y, selectable_grid=True)
                            conn.execute("insert into tile values (?, ?, ?, ?, ?, ?)", (area.identifier, precision, z, x, y, body))
                print(f"{area.title}: {sites} sites", flush=True)
            conn.commit()
            if conn.execute("pragma quick_check").fetchone()[0] != "ok":
                raise ValueError("Area projection integrity check failed")
        temporary.chmod(0o444)
        # A concurrent builder or accepted artifact owns an existing destination.
        os.link(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--area", action="append", default=[], help="Canonical area ID or public area slug")
    parser.add_argument("--countries", action="store_true", help="Include every indexed country")
    parser.add_argument("--large-regions", type=int, default=0, help="Include this many regions or counties by place support")
    args = parser.parse_args()
    if args.large_regions < 0 or not (args.area or args.countries or args.large_regions):
        parser.error("Choose areas to include")
    repo = PublicReleaseRepository(load_settings())
    index = repo.public_areas.index()
    selected = {}
    for identifier in args.area:
        area = repo.public_areas.resolve(identifier)
        if area is None:
            parser.error(f"Unknown area: {identifier}")
        selected[area.identifier] = area
    if args.countries:
        selected.update((area.identifier, area) for area in index.by_id.values() if area.role == "country")
    if args.large_regions:
        regions = sorted((area for area in index.by_id.values() if area.role in {"region", "county"}),
                         key=lambda area: (-area.support, area.identifier))
        selected.update((area.identifier, area) for area in regions[:args.large_regions])
    build(repo, sorted(selected.values(), key=lambda area: area.identifier), args.output)


if __name__ == "__main__":
    main()
