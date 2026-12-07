import type { FeatureCollection, Point } from "geojson";
import type { StyleSpecification } from "maplibre-gl";

const areaSiteLayers = ["modavis-reviewed-current-places-v1", "modavis-locality-fallback-places-v1"];

const localBasemap = "/basemap/assets-v2/style.json";

export function areaMapIdentifier(pathname: string): string | undefined {
  const segment = /^\/api\/areas\/([^/]+)\/map\.geolibre\.json$/.exec(pathname)?.[1];
  if (!segment || segment.length > 240) return undefined;
  try {
    const id = decodeURIComponent(segment);
    return id.length <= 120 && /^locadmin:[a-z0-9]+(?::[a-z0-9_-]+)*$/.test(id) ? id : undefined;
  } catch {
    return undefined;
  }
}

interface AreaProjectLayer {
  id: string;
  visible: boolean;
  type: string;
  geojson?: FeatureCollection<Point>;
}

interface AreaMapProject {
  basemapStyleUrl: string;
  metadata: { areaId?: string; coordinateScope?: string; remoteGroupedSources?: boolean };
  layers: AreaProjectLayer[];
}

export function areaMapConfiguration(project: AreaMapProject, projectUrl: URL, areaId: string) {
  const { coordinateScope, remoteGroupedSources } = project.metadata;
  const fallback = coordinateScope === "fallback";
  const layerId = areaSiteLayers[Number(fallback)];
  const layer = project.layers.find(candidate => candidate.id === layerId && candidate.visible);
  const style = new URL(project.basemapStyleUrl, projectUrl.origin);
  const areaPath = projectUrl.pathname.replace(/\.geolibre\.json$/, "");
  const inline = !remoteGroupedSources;
  if (project.metadata.areaId !== areaId || (coordinateScope !== "exact" && !fallback)
      || (projectUrl.searchParams.has("precision") && projectUrl.searchParams.get("precision") !== coordinateScope)
      || !layer || style.origin !== projectUrl.origin
      || style.pathname !== (inline ? localBasemap : areaPath + "/style.json")
      || (inline ? layer.type !== "geojson" || layer.geojson?.type !== "FeatureCollection"
        : layer.type !== "vector-tiles" || style.searchParams.get("precision") !== coordinateScope)) {
    throw new Error("Unsupported area map project");
  }
  if (!inline) style.searchParams.set("basemap_detail", "viewport-v1");
  return {
    style, sourceId: "source-" + layerId, layerId,
    tilePrefix: areaPath + "/tiles/", fallback, geojson: inline ? layer.geojson : undefined,
  };
}

export function areaStyle(style: StyleSpecification, configuration: ReturnType<typeof areaMapConfiguration>) {
  const { geojson, sourceId, tilePrefix, fallback, layerId } = configuration;
  if (style?.version !== 8) throw new Error("Unsupported area map style");
  if (!geojson) {
    const source = style.sources[sourceId];
    if (source?.type !== "vector" || source.tiles?.length !== 1) throw new Error("Missing area marker tiles");
    const tile = new URL(source.tiles[0], configuration.style.origin);
    if (tile.origin !== configuration.style.origin || decodeURI(tile.pathname) !== decodeURI(tilePrefix + "{z}/{x}/{y}.mvt")
        || tile.searchParams.get("precision") !== (fallback ? "fallback" : "exact")) {
      throw new Error("Unsupported area marker tiles");
    }
    return style;
  }
  if (typeof style.sprite === "string") style.sprite = new URL(style.sprite, configuration.style).href;
  const geography = style.sources["navigator-geography"];
  if (geography?.type === "geojson") {
    geography.data = "/basemap/assets-v2/geography-overview-v1.geojson";
    geography.maxzoom = 5;
  }
  style.sources[sourceId] = {
    type: "geojson", data: geojson, cluster: true, clusterRadius: 42, clusterMaxZoom: 12,
    clusterProperties: { entityCount: ["+", ["get", "entityCount"]] },
  };
  const marker = {
    type: "circle" as const, source: sourceId,
    paint: {
      "circle-color": fallback ? "#c38b3e" : "#34756c",
      "circle-stroke-color": "#fffdf6", "circle-stroke-width": 1.7,
    },
  };
  const markerId = "navigator-marker-" + layerId;
  const firstLabel = style.layers.findIndex(layer => layer.type === "symbol");
  style.layers.splice(firstLabel < 0 ? style.layers.length : firstLabel, 0,
    { ...marker, id: markerId, filter: ["!", ["has", "point_count"]], paint: { ...marker.paint, "circle-radius": 6 } },
    { ...marker, id: markerId + "-overview", filter: ["has", "point_count"], paint: { ...marker.paint, "circle-radius": 13 } },
  );
  return style;
}
