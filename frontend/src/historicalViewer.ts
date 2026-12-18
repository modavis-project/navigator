import type { Map as MapLibreMap, MapOptions, Marker, StyleSpecification } from "maplibre-gl";
import { attachHistoricalGeography } from "./historicalMapLayer";
import { parseMapCamera } from "./mapViewState";

type Position = [number, number];

export async function startHistoricalMap(
  parameters: URLSearchParams, stylePath: string, organSource: string,
  send: (type: string, payload?: object) => void,
  projectBounds: (value: unknown) => [Position, Position] | undefined,
  validCenter: (value: unknown) => value is Position,
  MarkerClass: typeof Marker, createMap: (options: MapOptions) => MapLibreMap,
) {
  const reference = parameters.get("style");
  const url = new URL(reference || "/basemap/assets-v2/style.json", location.origin);
  if (url.origin !== location.origin || (reference && url.pathname !== stylePath)) {
    throw new Error("Unsupported historical reference map");
  }
  const response = await fetch(url, { credentials: "same-origin", redirect: "error", signal: AbortSignal.timeout(15000) });
  if (!response.ok) throw new Error("Historical reference map unavailable");
  const style: StyleSpecification = await response.json();
  delete style.sources[organSource];
  style.layers = style.layers.filter(layer => !("source" in layer) || layer.source !== organSource)
    .map(layer => layer.type === "line" && /boundary|boundaries/.test(layer.id)
      ? { ...layer, paint: { ...layer.paint, "line-opacity": .35 } }
      : layer);
  const view = parseMapCamera(parameters.get("view"));
  const map = createMap({
    container: "map", style, center: view?.center ?? [15, 50], zoom: view?.zoom ?? 4,
    bearing: view?.bearing, pitch: view?.pitch, attributionControl: false,
  });
  await new Promise<void>((resolve, reject) => {
    const timeout = window.setTimeout(() => {
      map.remove();
      reject(new Error("Historical basemap unavailable"));
    }, 16000);
    map.once("load", () => { window.clearTimeout(timeout); resolve(); });
  });
  const projection = (type: "mercator" | "globe") => {
    if (map.getProjection()?.type !== type) map.setProjection({ type });
  };
  if (view) projection(view.projection);
  const layer = attachHistoricalGeography(map, send);
  let marker: Marker | null = null;
  map.on("moveend", () => send("navigator:map-view", { camera: {
    center: map.getCenter().toArray(), zoom: map.getZoom(), bearing: map.getBearing(), pitch: map.getPitch(),
    projection: map.getProjection()?.type === "globe" ? "globe" : "mercator",
  } }));
  window.addEventListener("message", ({ origin, source, data }) => {
    if (origin !== location.origin || source !== parent || parent === window || !data) return;
    if (data.type === "navigator:historical-geography") layer.update(data.layer);
    if (data.type === "navigator:historical-places" && typeof data.region === "string") layer.updatePlaces(data.region, data.points);
    if (data.type === "navigator:historical-place-selection") layer.selectPlace(data.id);
    if (data.type === "navigator:historical-unit-clear") layer.clearSelection();
    if (data.type === "navigator:historical-unit-select") layer.selectUnit(data.id, data.sliceId, data.slot);
    if (data.type === "navigator:historical-geography-focus") {
      const extent = projectBounds(data.bounds);
      if (extent) {
        projection("mercator");
        map.fitBounds(extent, { padding: 38, maxZoom: data.detailed === true ? 13 : 8, duration: 0, bearing: 0, pitch: 0 });
      }
    }
    if (data.type === "navigator:historical-place-focus" && validCenter(data.position)) {
      projection("mercator");
      map.jumpTo({ center: data.position, zoom: Math.max(map.getZoom(), 10), bearing: 0, pitch: 0 });
    }
    if (data.type === "navigator:historical-organ-focus") {
      marker?.remove();
      marker = null;
      if (validCenter(data.position) && (data.mode === "current" || data.mode === "activity")) {
        const element = document.createElement("span");
        element.className = "historical-organ-position is-" + data.mode;
        element.setAttribute("aria-hidden", "true");
        marker = new MarkerClass({ element }).setLngLat(data.position).addTo(map);
        projection("mercator");
        map.jumpTo({ center: data.position, zoom: Math.max(map.getZoom(), 11), bearing: 0, pitch: 0 });
      }
    }
  });
  send("geolibre:ready");
}
