import type { FeatureCollection } from "geojson";
import type { ExpressionSpecification, GeoJSONSource, LayerSpecification, Map as NativeMap } from "maplibre-gl";
import { colonialCollection, historicalLayerKey, historicalSliceUrl, historicalSourceUrl, type HistoricalDependencyFilter, type HistoricalLayerState,
  type HistoricalSliceRef, type HistoricalSlot, type HistoricalUnit } from "./historicalMapState";

type PlacePoint = { id: string; label: string; coordinates: [number, number]; role?: "modern" | "activity" };
type LoadedSlice = { ref: HistoricalSliceRef; key: string; data: FeatureCollection; region: string };

const slots = ["first", "second"] as const;
const sourceId = (slot: typeof slots[number]) => `navigator-historical-era-${slot}`;
const localityId = "navigator-historical-localities";
const polygonFilter: ExpressionSpecification = ["==", ["geometry-type"], "Polygon"];
const pointFilter: ExpressionSpecification = ["==", ["geometry-type"], "Point"];
const regionalFilter: ExpressionSpecification = ["!=", ["get", "level"], "district"];
const districtFilter: ExpressionSpecification = ["==", ["get", "level"], "district"];
const font = ["Noto Sans Regular"];

function attribution(slice: HistoricalSliceRef) {
  const { credit } = slice;
  const link = (text: string, url?: string) => {
    const anchor = document.createElement("a");
    const href = historicalSourceUrl(url);
    if (!href) return "";
    anchor.href = href;
    anchor.textContent = text;
    return anchor.outerHTML;
  };
  return [
    link(credit.name, credit.url), link(credit.license, credit.licenseUrl),
    link("Sources / Quellen", credit.sourcesUrl), credit.simplified ? "simplified / vereinfacht" : "",
  ].filter(Boolean).join(" · ");
}

function eraLayers(source: string, index: number, precision: HistoricalSliceRef["precision"], region: string): LayerSpecification[] {
  const color = index === 0 ? "#824633" : "#345684";
  const dash: number[] = precision === "approximate-year" ? [3, 2] : index === 1 ? [6, 2] : [1, 0];
  const districtPoints = region === "germany";
  const supplementalPoints = region === colonialCollection;
  const anchors: ExpressionSpecification = districtPoints ? pointFilter : ["all", pointFilter, ["has", "sourceCredit"]];
  const markerZoom = districtPoints ? { minzoom: 7.6 } : { maxzoom: 11 };
  const overview = region === "europe" || region === "europe-states";
  const broadFilter: ExpressionSpecification = overview
    ? ["==", ["get", "level"], region === "europe-states" ? "state" : "country"] : regionalFilter;
  const middleFilter: ExpressionSpecification = ["==", ["get", "level"], "region"];
  return [
    { id: source + "-fill", source, type: "fill", filter: ["all", polygonFilter, broadFilter],
      paint: { "fill-color": color, "fill-opacity": .065 } },
    { id: source + "-line", source, type: "line", filter: ["all", ["!=", ["geometry-type"], "Point"], broadFilter],
      paint: { "line-color": color, "line-width": ["interpolate", ["linear"], ["zoom"], 5, 1, 10, 1.8],
        "line-opacity": .9, "line-dasharray": dash } },
    ...(overview ? [
      { id: source + "-region-fill", source, type: "fill", minzoom: 5.2, filter: ["all", polygonFilter, middleFilter],
        paint: { "fill-color": color, "fill-opacity": 0 } },
      { id: source + "-region-line", source, type: "line", minzoom: 5.2, filter: ["all", polygonFilter, middleFilter],
        paint: { "line-color": color, "line-opacity": .66, "line-width": .75, "line-dasharray": dash } },
      { id: source + "-region-label", source, type: "symbol", minzoom: 7.6, filter: ["all", pointFilter, middleFilter],
        layout: { "text-field": ["get", "name"], "text-font": font, "text-size": 11, "text-max-width": 18 },
        paint: { "text-color": color, "text-halo-color": "#fffaf0", "text-halo-width": 1.4 } },
    ] satisfies LayerSpecification[] : []),
    { id: source + "-district-fill", source, type: "fill", minzoom: 8.5, filter: ["all", polygonFilter, districtFilter],
      paint: { "fill-color": color, "fill-opacity": .025 } },
    { id: source + "-district-line", source, type: "line", minzoom: 8.5, filter: ["all", polygonFilter, districtFilter],
      paint: { "line-color": color, "line-opacity": .68, "line-width": 1.15, "line-dasharray": dash } },
    { id: source + "-highlight", source, type: "line", filter: ["all", polygonFilter, ["==", ["get", "id"], ""]],
      paint: { "line-color": color, "line-width": 3.2 } },
    { id: source + "-label", source, type: "symbol", minzoom: overview ? 4 : 7.6, filter: ["all", pointFilter, broadFilter],
      layout: { "text-field": ["get", "name"], "text-font": font, "text-size": 11, "text-max-width": 18,
        ...(districtPoints ? { "text-anchor": "bottom", "text-offset": [0, -.55] } : {}) },
      paint: { "text-color": color, "text-halo-color": "#fffaf0", "text-halo-width": 1.4 } },
    { id: source + "-district-label", source, type: "symbol", minzoom: 9.3, filter: ["all", pointFilter, districtFilter],
      layout: { "text-field": ["get", "name"], "text-font": font, "text-size": 11, "text-max-width": 18 },
      paint: { "text-color": color, "text-halo-color": "#fffaf0", "text-halo-width": 1.4 } },
    ...(districtPoints || supplementalPoints ? [
      { id: source + "-point", source, type: "circle", ...markerZoom, filter: anchors,
        paint: { "circle-radius": 3, "circle-color": color, "circle-stroke-width": 1, "circle-stroke-color": "#fffaf0" } },
      { id: source + "-point-highlight", source, type: "circle", ...markerZoom,
        filter: ["all", anchors, ["==", ["get", "id"], ""]],
        paint: { "circle-radius": 5, "circle-color": color, "circle-stroke-width": 2, "circle-stroke-color": "#fffaf0" } },
    ] satisfies LayerSpecification[] : []),
  ];
}

function historicalUnit(properties: GeoJSON.Feature["properties"], slice: HistoricalSliceRef, slot: HistoricalSlot,
  geometryType?: string): HistoricalUnit | null {
  if (!properties?.name || !properties.kind) return null;
  return {
    id: String(properties.id ?? properties.sourceCode ?? properties.name), name: String(properties.name),
    kind: String(properties.kind), level: properties.level, sourceCode: properties.sourceCode,
    parentName: properties.parentName, dateLabel: properties.dateLabel, sliceId: slice.id, sliceVersion: slice.version,
    slot, geometryType, nativeKind: properties.nativeKind, sourceRow: properties.sourceRow, sourceLayer: properties.sourceLayer,
    authorityName: properties.authorityName, sourceStatus: properties.sourceStatus,
    validFrom: properties.validFrom, validTo: properties.validTo, boundaryDefined: properties.boundaryDefined,
    sourceCredit: properties.sourceCredit, geometryValidFrom: properties.geometryValidFrom, geometryValidTo: properties.geometryValidTo,
    boundaryNote: properties.boundaryNote, boundaryNoteDe: properties.boundaryNoteDe, dateSourceUrl: properties.dateSourceUrl,
    sourceSha256: properties.sourceSha256, mapBounds: properties.mapBounds, analysisAvailable: properties.analysisAvailable,
  };
}

function dependencyFilter(base: ExpressionSpecification | undefined, dependency: HistoricalDependencyFilter | undefined): ExpressionSpecification | undefined {
  const parts: ExpressionSpecification[] = [];
  if (dependency?.authority) parts.push(["==", ["to-string", ["get", "authorityCode"]], dependency.authority]);
  if (dependency?.status) parts.push(["==", ["get", "sourceStatus"], dependency.status]);
  if (!parts.length) return base;
  return ["all", ...(base ? [base] : []), ...parts];
}

function pointData(points: PlacePoint[]): FeatureCollection {
  return { type: "FeatureCollection", features: points.map(point => ({
    type: "Feature", id: point.id,
    properties: { id: point.id, name: point.label, role: point.role ?? "place" },
    geometry: { type: "Point", coordinates: point.coordinates },
  })) };
}

function validPoints(value: unknown): PlacePoint[] {
  if (!Array.isArray(value) || value.length > 100) return [];
  return value.filter((point): point is PlacePoint => point && typeof point.id === "string" && point.id.length <= 100
    && typeof point.label === "string" && point.label.length <= 160
    && Array.isArray(point.coordinates) && point.coordinates.length === 2
    && point.coordinates.every((number: unknown) => typeof number === "number" && Number.isFinite(number))
    && Math.abs(point.coordinates[0]) <= 180 && Math.abs(point.coordinates[1]) <= 85.052);
}

export function attachHistoricalGeography(map: NativeMap, report: (type: string, payload: object) => void) {
  const cache = new Map<string, FeatureCollection>();
  const installed = new Map<string, string>();
  let pending: AbortController | undefined;
  let view: HistoricalLayerState | null = null;
  let loaded: (LoadedSlice | null)[] = [];
  let acknowledged: string | null = null;
  let points: PlacePoint[] = [];
  let pointsRegion = "";
  let selected: HistoricalUnit[] = [];
  let selectedPlace = "";
  let installing = false;

  function remove(source: string) {
    for (const layer of (map.getStyle().layers ?? []).filter(layer => "source" in layer && layer.source === source).reverse()) {
      map.removeLayer(layer.id);
    }
    if (map.getSource(source)) map.removeSource(source);
    installed.delete(source);
  }

  function installPlaces() {
    if (map.getSource(localityId)) return;
    map.addSource(localityId, { type: "geojson", data: pointData(points) });
    map.addLayer({ id: localityId + "-point", source: localityId, type: "circle",
      paint: { "circle-radius": 4.5,
        "circle-color": ["match", ["get", "role"], "modern", "#527696", "activity", "#8e4a22", "#225c51"],
        "circle-stroke-width": 1.6, "circle-stroke-color": "#fffaf0" } });
    map.addLayer({ id: localityId + "-label", source: localityId, type: "symbol",
      layout: { "text-field": ["get", "name"], "text-font": font, "text-size": 12,
        "text-variable-anchor": ["top", "bottom", "left", "right"], "text-radial-offset": .7, "text-justify": "auto",
        "text-optional": true },
      paint: { "text-color": "#173e36", "text-halo-color": "#fffaf0", "text-halo-width": 1.5 } });
    selectPlace(selectedPlace);
  }

  function selectPlace(id: unknown) {
    selectedPlace = typeof id === "string" && id.length <= 100 ? id : "";
    const layer = localityId + "-point";
    if (map.getLayer(layer)) {
      map.setPaintProperty(layer, "circle-radius", ["case", ["==", ["get", "id"], selectedPlace], 7, 4.5]);
    }
  }

  function setHighlight(units: HistoricalUnit[]) {
    selected = units;
    for (const slot of slots) {
      const source = sourceId(slot);
      const activeUnit = units.find(unit => unit.slot === slot);
      if (map.getLayer(source + "-highlight")) {
        map.setFilter(source + "-highlight", ["all", polygonFilter, ["==", ["get", "id"], activeUnit?.id ?? ""]]);
      }
      if (map.getLayer(source + "-point-highlight")) {
        map.setFilter(source + "-point-highlight", ["all", pointFilter, ["==", ["coalesce", ["get", "id"], ["get", "sourceCode"]], activeUnit?.id ?? ""]]);
      }
    }
  }

  function install() {
    if (installing || !map.isStyleLoaded() || !view) return;
    const next = view;
    const key = historicalLayerKey(next);
    const both = Boolean(next.second && next.show === "both");
    const before = map.getStyle().layers.find(layer => layer.type === "symbol")?.id;
    installing = true;
    try {
      if (!map.getSource(localityId) && pointsRegion === view.region && points.length) installPlaces();
      if (loaded.length !== 2) return;
      let restored = false;
      for (const [index, slot] of slots.entries()) {
        const source = sourceId(slot);
        const entry = loaded[index];
        if (map.getSource(source) && (!entry || installed.get(source) !== entry.key)) remove(source);
        if (!entry || map.getSource(source)) continue;
        const isVisible = !next.second || next.show === "both" || next.show === slot;
        map.addSource(source, { type: "geojson", data: entry.data, attribution: attribution(entry.ref) });
        for (const layer of eraLayers(source, index, entry.ref.precision, entry.region)) {
          if (entry.region === colonialCollection && "filter" in layer) {
            layer.filter = dependencyFilter(layer.filter as ExpressionSpecification, index === 0 ? next.dependencies : next.secondDependencies);
          }
          if (layer.type === "fill" && both) layer.paint = { ...layer.paint, "fill-opacity": 0 };
          if (!isVisible) layer.layout = { ...layer.layout, visibility: "none" };
          map.addLayer(layer, before);
        }
        installed.set(source, entry.key);
        restored = true;
      }
      if (selected.length && restored) setHighlight(selected);
      if (!slots.every((slot, index) => !loaded[index] || map.isSourceLoaded(sourceId(slot)))) return;
      if (acknowledged !== key) report("navigator:historical-geography-state", { key, state: "ready" });
      acknowledged = key;
    } catch {
      loaded = [];
      for (const slot of slots) remove(sourceId(slot));
      report("navigator:historical-geography-state", { key, state: "error" });
    } finally {
      installing = false;
    }
  }

  async function load(ref: HistoricalSliceRef, region: string, signal: AbortSignal): Promise<LoadedSlice> {
    const url = historicalSliceUrl(ref, region, location.origin);
    if (!url) throw new Error("Invalid historical snapshot address");
    const key = url.href;
    let data = cache.get(key);
    if (!data) {
      const response = await fetch(url, { signal, redirect: "error", credentials: "same-origin" });
      if (!response.ok) throw new Error("Historical snapshot unavailable");
      const body = await response.json();
      if (body.type !== "FeatureCollection" || !Array.isArray(body.features)
        || body.version !== ref.version || body.date !== ref.date) throw new Error("Invalid historical snapshot");
      data = body as FeatureCollection;
    }
    signal.throwIfAborted();
    cache.delete(key);
    cache.set(key, data);
    if (cache.size > 4) cache.delete(cache.keys().next().value!);
    return { ref, key, data, region };
  }

  async function update(next: HistoricalLayerState | null) {
    const key = next ? historicalLayerKey(next) : "";
    if (key && key === acknowledged) {
      report("navigator:historical-geography-state", { key, state: "ready" });
      return;
    }
    if (next && view?.region === next.region && view.secondRegion === next.secondRegion && view.first.url === next.first.url
      && view.second?.url === next.second?.url
      && slots.every((slot, index) => !loaded[index] || map.getSource(sourceId(slot))) && acknowledged) {
      view = next;
      setHighlight([]);
      for (const [index, slot] of slots.entries()) {
        const source = sourceId(slot);
        const entry = loaded[index];
        if (!entry) continue;
        const visible = !next.second || next.show === "both" || next.show === slot;
        const dependencies = index === 0 ? next.dependencies : next.secondDependencies;
        if (entry.region === colonialCollection) {
          for (const layer of eraLayers(source, index, entry.ref.precision, entry.region)) {
            if ("filter" in layer) map.setFilter(layer.id, dependencyFilter(layer.filter as ExpressionSpecification, dependencies) ?? null);
          }
        }
        const layers = map.getStyle().layers.filter(layer => "source" in layer && layer.source === source);
        for (const layer of layers) {
          map.setLayoutProperty(layer.id, "visibility", visible ? "visible" : "none");
          if (layer.type === "fill") {
            map.setPaintProperty(layer.id, "fill-opacity", next.show === "both" ? 0
              : layer.id.endsWith("-region-fill") ? 0 : layer.id.endsWith("-district-fill") ? .025 : .065);
          }
        }
      }
      acknowledged = key;
      report("navigator:historical-geography-state", { key, state: "ready" });
      return;
    }
    pending?.abort();
    const regionChanged = view?.region !== next?.region;
    view = next;
    if (regionChanged) {
      const localities = map.getSource(localityId) as GeoJSONSource | undefined;
      if (localities) localities.setData(pointData(pointsRegion === view?.region ? points : []));
    }
    loaded = [];
    acknowledged = null;
    setHighlight([]);
    for (const slot of slots) remove(sourceId(slot));
    if (!next) return;
    const request = new AbortController();
    pending = request;
    report("navigator:historical-geography-state", { key, state: "loading" });
    try {
      const signal = AbortSignal.any([request.signal, AbortSignal.timeout(10000)]);
      const result = await Promise.all([
        load(next.first, next.region, signal),
        next.second ? load(next.second, next.secondRegion ?? next.region, signal) : null,
      ]);
      signal.throwIfAborted();
      loaded = result;
      install();
    } catch {
      if (!request.signal.aborted) report("navigator:historical-geography-state", { key, state: "error" });
    } finally {
      if (pending === request) pending = undefined;
    }
  }

  function updatePlaces(region: string, value: unknown) {
    pointsRegion = region;
    points = validPoints(value);
    if (view?.region !== region) return;
    const source = map.getSource(localityId) as GeoJSONSource | undefined;
    if (source) source.setData(pointData(points));
    else install();
  }

  function reportUnits(units: HistoricalUnit[], fromClick = false) {
    if (!view) return;
    setHighlight(units);
    report("navigator:historical-unit", { region: view.region, key: historicalLayerKey(view), unit: units[0] ?? null, units, fromClick });
  }

  function selectUnit(id: unknown, sliceId: unknown, requestedSlot?: unknown) {
    if (!view || typeof id !== "string" || !id || id.length > 128 || typeof sliceId !== "string") return;
    const index = requestedSlot === "first" || requestedSlot === "second"
      ? slots.indexOf(requestedSlot) : loaded.findIndex(entry => entry?.ref.id === sliceId);
    const slice = loaded[index];
    if (!slice || slice.ref.id !== sliceId) return;
    const dependency = index === 0 ? view.dependencies : view.secondDependencies;
    const feature = slice.data.features.find(({ properties }) => properties
      && String(properties.id ?? properties.sourceCode ?? properties.name) === id
      && (!dependency?.authority || String(properties.authorityCode) === dependency.authority)
      && (!dependency?.status || properties.sourceStatus === dependency.status));
    const unit = historicalUnit(feature?.properties ?? null, slice.ref, slots[index], feature?.geometry.type);
    reportUnits([...selected.filter(item => item.slot !== slots[index]), ...(unit ? [unit] : [])]);
  }

  map.on("styledata", install);
  map.on("idle", install);
  map.once("remove", () => pending?.abort());
  map.on("click", event => {
    if (!view) return;
    const where = event.point;
    const box: [[number, number], [number, number]] = [[where.x - 6, where.y - 6], [where.x + 6, where.y + 6]];
    const locationLayers = [localityId + "-point", localityId + "-label"].filter(id => map.getLayer(id));
    const place = locationLayers.length && map.queryRenderedFeatures(box, { layers: locationLayers })[0];
    if (place && typeof place.properties?.id === "string") {
      reportUnits([], true);
      report("navigator:historical-place", { region: view.region, id: place.properties.id });
      return;
    }
    const units: HistoricalUnit[] = [];
    for (const [index, slot] of slots.entries()) {
      const slice = loaded[index];
      if (!slice || (view.second && view.show !== "both" && view.show !== slot)) continue;
      const source = sourceId(slot);
      const preference = ["-district-label", "-district-fill", "-region-label", "-region-fill", "-label", "-fill"]
        .map(suffix => source + suffix).filter(id => map.getLayer(id));
      if (!preference.length) continue;
      const hits = map.queryRenderedFeatures(where, { layers: preference });
      const pointLayer = source + "-point";
      const hit = preference.map(layer => hits.find(result => result.layer.id === layer)).find(Boolean)
        ?? (map.getLayer(pointLayer) ? map.queryRenderedFeatures(box, { layers: [pointLayer] })[0] : undefined);
      const sourceFeature = hit && slice.region === colonialCollection ? slice.data.features.find(feature =>
        feature.properties?.sourceCredit && feature.properties.id === hit.properties?.id) : undefined;
      const unit = historicalUnit(sourceFeature?.properties ?? hit?.properties ?? null,
        slice.ref, slot, sourceFeature?.geometry.type ?? hit?.geometry.type);
      if (unit) units.push(unit);
    }
    reportUnits(units, true);
  });
  return { update, updatePlaces, selectPlace, selectUnit, clearSelection: () => setHighlight([]) };
}
