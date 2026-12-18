# Exploring places and historical boundaries

## Start with the map

Select a country on the [organ map](https://navigator.modavis.org/map), then select the number inside its boundary. Up to 24 sites can be shown at their recorded coordinates. For larger selections, open **Browse area records** to search and page through the matching organs. The list retains the map filters. Select **Open map site** to locate a result. A single site can have several documented organs.

## Compare sites with a historical boundary

1. Open [Historical geography for Europe](https://navigator.modavis.org/map?mode=historical&region=europe&date=1950) and select the 1950–1952 edition.
2. Select **Deutsche Demokratische Republik** and follow **View evidence**.
3. Expand **Organs at recorded sites**. Search for Bautzen or move to the next page. In POD 1.6.0 the full selection has 3,148 organ records at 2,503 qualifying sites.
4. To investigate what happened during the period, use the separate dated activities search and inspect the cited evidence.

A recorded site inside a historical boundary does not prove that the instrument existed there during the selected period. Approximate, boundary and conflicting locations are reported separately. A published range may combine observations from several years. The annual CShapes-Europe outlines and the REGIS editions use different source geometries, so totals can differ.

Navigator requests the first 12 records after a confirmed selection. Hovering does not trigger a search. Browsers that request data saving wait for the panel to open. Within one data snapshot, identical analytical polygons can share the same list of qualifying sites. Each result keeps the date, edition, geometry and provenance of its own selection.

## Optional boundary data for local installations

Boundary archives are separate from POD. The application can run without them. The map identifies available dates and sources. The analytical search needs source-resolution polygons. Simplified display shapes alone cannot establish inclusion.

For the example above, obtain the [REGIS / REThM chapter 3 supplement](https://doi.org/10.1007/978-3-032-14932-9_3) by Schweikart et al. (CC BY-NC 4.0) and the [CShapes-Europe GeoJSON](https://icr.ethz.ch/data/cshapes/) by Cederman, Girardin, Müller-Crepon and Pengl (CC BY-NC-SA 4.0). The preparation scripts verify the source editions by digest. Keep the credits and review each source's terms before use or redistribution.

Run from the checkout with the backend Python dependencies and GDAL's `ogr2ogr` available. Use a fresh working directory for the output archives.

```sh
python scripts/prepare_european_boundaries.py regis regis-2026-01.zip regis-europe-geography.zip
python scripts/prepare_cshapes_europe.py CShapes-Europe.geojson cshapes-europe-geography.zip
python scripts/prepare_historical_polygon_index.py regis-2026-01.zip regis-europe-geography.zip CShapes-Europe.geojson historical-source-polygons.zip
export NAVIGATOR_REGIS_ARCHIVE="$PWD/regis-europe-geography.zip"
export NAVIGATOR_CSHAPES_EUROPE_ARCHIVE="$PWD/cshapes-europe-geography.zip"
export NAVIGATOR_HISTORICAL_ANALYSIS_ARCHIVE="$PWD/historical-source-polygons.zip"
```

Set the paths in the backend process before startup. For containers, mount the files read-only and use paths inside the container. For a full installation with all editions in the [archive inventory](../resources/historical-geography.json), run `python scripts/prepare_historical_geography_package.py --source ARCHIVES --output PACKAGE` and set `NAVIGATOR_HISTORICAL_GEOGRAPHY_MANIFEST` to the generated manifest. A configured package must pass its version and integrity checks.
