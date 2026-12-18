import assert from "node:assert/strict";
import { mkdtemp, mkdir, readFile, writeFile, symlink, rm } from "node:fs/promises";
import { runInNewContext } from "node:vm";
import ts from "typescript";
import { createServer, request } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { geoLibreMiddleware, resolveGeoLibreFile } from "../geolibreRuntime.mjs";
import { areaMapConfiguration, areaMapIdentifier, areaStyle } from "../src/areaMapProject.ts";

test("selecting a historical state retains its edition and feature without reloading the layer", async () => {
  const origin = "https://navigator.test";
  const first = {
    id: "1950", version: "atlas-v1", date: "1950-12-31", credit: { name: "Atlas" },
    url: "/api/map/historical-geography/europe-states/1950.geojson?version=atlas-v1",
  };
  const state = { region: "europe-states", first, show: "first" };
  const feature = {
    type: "Feature", properties: { id: "unit-ddr", name: "GDR", level: "state", kind: "state" },
    geometry: { type: "Polygon", coordinates: [] },
  };
  const requests = [];
  const modules = {};
  for (const name of ["mapViewState", "historicalMapState", "historicalMapLayer"]) {
    const source = await readFile(new URL("../src/" + name + ".ts", import.meta.url), "utf8");
    const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } });
    const exports = {};
    runInNewContext(code.outputText, {
      exports, require: path => modules[path], URL, AbortController, AbortSignal, location: { origin },
      document: { createElement: () => ({}) },
      fetch: async url => {
        requests.push(url.href);
        return Response.json({ type: "FeatureCollection", version: first.version, date: first.date, features: [feature] });
      },
    });
    modules["./" + name] = exports;
  }
  const listeners = new Map(), layers = new Map(), sources = new Map(), messages = [];
  const map = {
    on: (type, fn) => listeners.set(type, fn), once: () => {},
    isStyleLoaded: () => true, isSourceLoaded: id => sources.has(id),
    getStyle: () => ({ layers: [...layers.values()] }),
    addSource: (id, value) => sources.set(id, value), getSource: id => sources.get(id),
    addLayer: layer => layers.set(layer.id, layer), getLayer: id => layers.get(id),
    setFilter: (id, filter) => { layers.get(id).filter = filter; },
    queryRenderedFeatures: () => [{ ...feature, layer: layers.get("navigator-historical-era-first-fill") }],
  };
  const controller = modules["./historicalMapLayer"].attachHistoricalGeography(map,
    (type, message) => messages.push({ type, ...message }));
  await controller.update(state);
  assert.equal(messages.at(-1).state, "ready");
  listeners.get("click")({ point: { x: 8, y: 12 } });
  const selection = messages.at(-1);
  assert.equal(selection.type, "navigator:historical-unit");
  assert.equal(selection.fromClick, true);
  assert.equal(selection.unit.id, "unit-ddr");
  assert.equal(selection.unit.sliceId, first.id);
  assert.equal(selection.unit.sliceVersion, first.version);
  controller.selectUnit("unit-ddr", first.id, "first");
  assert.equal(messages.at(-1).unit.name, "GDR");
  await controller.update(state);
  assert.deepEqual(requests, [origin + first.url]);
});

test("area record pages retain the map selection and keep search and cursor independent", async () => {
  const source = await readFile(new URL("../src/mapAreaRecords.tsx", import.meta.url), "utf8");
  const code = ts.transpileModule(source, { compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX,
  } });
  const exports = {};
  runInNewContext(code.outputText, { exports, require: () => ({}), URL, URLSearchParams });
  const { areaRecordsPath, sitePosition } = exports;
  const project = "https://navigator.test/api/map/project.geolibre.json?markers=2&basemap=2&precision=exact&q=Berlin&historical_status=replaced&history_sha256=pin";
  const cursor = "MDVS:ENTY:ABCD-1234-E";
  const path = areaRecordsPath(project, "locadmin:de", "St. Peter", cursor, "snapshot-id");
  const page = new URL(path, "https://navigator.test");
  assert.equal(page.pathname, "/api/map/records.json");
  assert.deepEqual(Object.fromEntries(page.searchParams), {
    area: "locadmin:de", limit: "12", precision: "exact", q: "Berlin", historical_status: "replaced", history_sha256: "pin",
    record_q: "St. Peter", after: cursor, snapshot: "snapshot-id",
  });
  assert.doesNotMatch(areaRecordsPath(project, "locadmin:de", ""), /record_q|after/);
  assert.deepEqual([...sitePosition({ latitude: 52.51, longitude: 13.41 })], [13.41, 52.51]);
  assert.equal(sitePosition({ latitude: null, longitude: 13.41 }), undefined);
  assert.equal(sitePosition({ latitude: 52.51, longitude: 182 }), undefined);
});

test("the area viewer uses one source with the requested precision and area tile route", () => {
  const id = "locadmin:abc123";
  const root = `/api/areas/${encodeURIComponent(id)}/map`;
  const projectUrl = new URL(`${root}.geolibre.json?precision=exact`, "https://navigator.test");
  const layer = { id: "modavis-reviewed-current-places-v1", type: "vector-tiles", visible: true };
  const project = {
    metadata: { areaId: id, coordinateScope: "exact", remoteGroupedSources: true },
    basemapStyleUrl: `${root}/style.json?precision=exact`, layers: [layer],
  };
  assert.equal(areaMapIdentifier(projectUrl.pathname), id);
  for (const pathname of ["/api/map/project.geolibre.json", "/api/areas/%2F/map.geolibre.json", "/api/areas/%z/map.geolibre.json"]) {
    assert.equal(areaMapIdentifier(pathname), undefined);
  }
  const configuration = areaMapConfiguration(project, projectUrl, id);
  assert.equal(configuration.style.searchParams.get("basemap_detail"), "viewport-v1");
  assert.equal(configuration.sourceId, `source-${layer.id}`);
  assert.throws(() => areaMapConfiguration(project, projectUrl, "locadmin:different"), /Unsupported area/);
  assert.throws(() => areaMapConfiguration({ ...project, basemapStyleUrl: "https://other.test/style.json" }, projectUrl, id), /Unsupported area/);
  const style = {
    version: 8, layers: [], sources: {
      [configuration.sourceId]: { type: "vector", tiles: [`${root}/tiles/{z}/{x}/{y}.mvt?precision=exact`] },
    },
  };
  assert.equal(areaStyle(style, configuration), style);
  style.sources[configuration.sourceId].tiles[0] = `${root}/tiles/{z}/{x}/{y}.mvt?precision=fallback`;
  assert.throws(() => areaStyle(style, configuration), /Unsupported area marker tiles/);
});

test("inline area sites retain identity and organ totals through native clustering below place labels", () => {
  const id = "locadmin:abc123";
  const projectUrl = new URL(`/api/areas/${encodeURIComponent(id)}/map.geolibre.json`, "https://navigator.test");
  const geojson = {
    type: "FeatureCollection", features: [{
      type: "Feature", geometry: { type: "Point", coordinates: [10, 50] },
      properties: { siteGroupId: "example-site", entityCount: 2, coordinateFallback: true },
    }],
  };
  const project = {
    metadata: { areaId: id, coordinateScope: "fallback", remoteGroupedSources: false },
    basemapStyleUrl: "/basemap/assets-v2/style.json",
    layers: [{ id: "modavis-locality-fallback-places-v1", type: "geojson", visible: true, geojson }],
  };
  const configuration = areaMapConfiguration(project, projectUrl, id);
  const style = areaStyle({
    version: 8, layers: [{ type: "symbol", id: "places" }],
    sources: { "navigator-geography": { type: "geojson", data: "full-geography.json" } },
    sprite: "/basemap/sprite",
  }, configuration);
  assert.equal(style.sprite, "https://navigator.test/basemap/sprite");
  assert.match(style.sources["navigator-geography"].data, /geography-overview/);
  const markers = style.sources[configuration.sourceId];
  assert.equal(markers.cluster, true);
  assert.deepEqual(markers.clusterProperties, { entityCount: ["+", ["get", "entityCount"]] });
  assert.equal(markers.data, geojson);
  assert.deepEqual(style.layers.map(({ id }) => id), [
    "navigator-marker-modavis-locality-fallback-places-v1", "navigator-marker-modavis-locality-fallback-places-v1-overview", "places",
  ]);
});

async function fixture(t) {
  const root = await mkdtemp(join(tmpdir(), "navigator-map-test-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const runtime = join(root, "runtime"); await mkdir(runtime); await mkdir(join(runtime, "assets"));
  await writeFile(join(runtime, "index.html"), "<!doctype html><title>Verified synthetic map</title>");
  await writeFile(join(root, "outside.txt"), "not public");
  await symlink(join(root, "outside.txt"), join(runtime, "escape.txt"));
  const mount = join(root, "mounted-runtime"); await symlink(runtime, mount);
  return { root, runtime, mount };
}
async function serve(t, options) {
  const middleware = geoLibreMiddleware(options);
  const server = createServer((req, res) => middleware(req, res, () => { res.statusCode = 404; res.end("next middleware"); }));
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  t.after(() => new Promise(resolve => server.close(resolve)));
  return (path, method = "GET", headers = {}) => new Promise((resolve, reject) => {
    const req = request({ hostname: "127.0.0.1", port: server.address().port, path, method, headers }, res => {
      const chunks = []; res.on("data", data => chunks.push(data)); res.on("end", () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks).toString() }));
    }); req.on("error", reject); req.end();
  });
}

test("verified symlink root serves real files and refuses traversal or escaping descendants", async t => {
  const { root, mount } = await fixture(t);
  assert.equal((await resolveGeoLibreFile(mount, "/geolibre/index.html?embed=1")).status, 200);
  for (const path of ["/geolibre/../outside.txt", "/geolibre/%2e%2e/outside.txt", "/geolibre/assets/%2E%2E/%2e%2e/outside.txt", "/geolibre/escape.txt", "/geolibre/%00", "/geolibre/assets%5c..%5coutside.txt"]) {
    assert.equal((await resolveGeoLibreFile(mount, path)).status, 403, path);
  }
  assert.equal((await resolveGeoLibreFile(mount, "/geolibre/%zz")).status, 400);
  const get = await serve(t, { runtimeRoot: mount, publicIndex: join(root, "absent.html") });
  const blocked = await get("/geolibre/%2e%2e/outside.txt");
  assert.equal(blocked.status, 403); assert.doesNotMatch(blocked.body, /not public|navigator-map-test|outside.txt/);
  assert.equal((await get("/%67eolibre/%2e%2e/outside.txt")).status, 403);
});

test("runtime responses carry executable MIME, HEAD and conditional-cache semantics", async t => {
  const { root, runtime } = await fixture(t);
  const types = { js: "text/javascript", css: "text/css", json: "application/json", wasm: "application/wasm", woff2: "font/woff2", png: "image/png", svg: "image/svg+xml" };
  for (const [extension, type] of Object.entries(types)) {
    await writeFile(join(runtime, "assets", `fixture.${extension}`), "fixture bytes");
    assert.ok((await resolveGeoLibreFile(runtime, `/geolibre/assets/fixture.${extension}`)).mime.startsWith(type));
  }
  const get = await serve(t, { runtimeRoot: runtime, publicIndex: join(root, "absent.html") });
  const first = await get("/geolibre/assets/fixture.js");
  assert.equal(first.status, 200); assert.equal(first.body, "fixture bytes"); assert.match(first.headers["content-type"], /^text\/javascript/);
  const head = await get("/geolibre/assets/fixture.js", "HEAD");
  assert.equal(head.status, 200); assert.equal(head.body, ""); assert.equal(head.headers["content-length"], "13");
  assert.equal((await get("/geolibre/assets/fixture.js", "GET", { "If-None-Match": first.headers.etag })).status, 304);
  assert.equal((await get("/geolibre/index.html", "POST")).status, 405);
});

test("missing runtime keeps the controlled guard and existing public/runtime fallback", async t => {
  const { root, runtime } = await fixture(t);
  const unavailable = await serve(t, { runtimeRoot: join(root, "absent"), publicIndex: join(root, "missing.html") });
  const result = await unavailable("/geolibre/index.html");
  assert.equal(result.status, 503); assert.match(result.body, /Map temporarily unavailable/); assert.doesNotMatch(result.body, /navigator-map-test/);
  assert.equal((await unavailable("/api/health")).body, "next middleware");
  const existing = await serve(t, { runtimeRoot: join(root, "absent"), publicIndex: join(runtime, "index.html") });
  assert.equal((await existing("/geolibre/index.html")).body, "next middleware");
});

test("region counts open large catalogues, expand small areas and give way to detail markers", async t => {
  const origin = "http://navigator.test";
  const messages = [];
  const parent = { postMessage: message => messages.push(message) };
  const windowListeners = new Map();
  let readViewport;
  const globals = {
    location: { origin, pathname: "/map-viewer.html" },
    parent,
    window: {
      addEventListener: (type, listener) => windowListeners.set(type, listener),
      setTimeout(callback) { readViewport = callback; },
      clearTimeout,
      matchMedia: () => ({ matches: true }),
    },
  };
  Object.assign(globalThis, globals);
  t.after(() => { for (const key of Object.keys(globals)) delete globalThis[key]; });
  const { observeNavigatorMap } = await import("../public/geolibre-region-bridge.mjs");
  const area = {
    type: "Feature",
    geometry: { type: "Polygon", coordinates: [[[26, 45], [31, 45], [31, 49], [26, 49], [26, 45]]] },
    properties: {
      id: "locadmin:moldova", title: "Moldova", rank: 0, url: "/areas/moldova",
      label: [28.82328, 46.97122], bounds: [26, 45, 31, 49],
    },
  };
  const projectUrl = `${origin}/api/map/project.geolibre.json?markers=2&basemap=2&precision=exact&q=organ`;
  const snapshot = "a".repeat(64);
  const requestedSites = [];
  let areaSites = [];
  t.mock.method(globalThis, "fetch", async path => {
    const url = new URL(path, origin);
    const boundary = url.pathname === "/api/map/regions.geojson";
    if (!boundary) requestedSites.push(url);
    return { ok: true, json: async () => ({ type: "FeatureCollection", metadata: { areaId: area.properties.id },
      features: boundary ? [area] : areaSites }) };
  });
  const canvas = {
    style: {}, clientWidth: 400, clientHeight: 300, addEventListener() {},
    getBoundingClientRect: () => ({ left: 0, top: 0 }),
  };
  const listeners = new Map();
  const tileListeners = [];
  const sources = new Map();
  const markerLayer = "navigator-marker-modavis-reviewed-current-places-v1";
  const badgeLayer = "navigator-region-count-circle";
  const layers = new Map([[markerLayer, { id: markerLayer, type: "circle" }]]);
  const fits = [];
  let zoom = 7;
  let badgeHit = false;
  let badgeQueries = 0;
  let sites = [];
  const map = {
    getCanvas: () => canvas,
    getCanvasContainer: () => ({ addEventListener: (type, listener) => listeners.set(type, listener) }),
    getStyle: () => ({ layers: [...layers.values()] }),
    getLayer: id => layers.get(id),
    addLayer: layer => layers.set(layer.id, layer),
    getPaintProperty() {},
    setPaintProperty() {},
    getSource: id => sources.get(id),
    addSource: (id, { data }) => sources.set(id, { data, setData(next) { this.data = next; } }),
    on(event, listener) { if (event === "sourcedata") tileListeners.push(listener); },
    loaded: () => false,
    isMoving: () => false,
    getCenter: () => ({ lng: 28.83, lat: 47.02 }),
    getBounds: () => ({ getWest: () => 26, getSouth: () => 45, getEast: () => 31, getNorth: () => 49 }),
    getZoom: () => zoom,
    stop() {},
    cameraForBounds: () => ({ zoom }),
    getBearing: () => 0,
    getPitch: () => 0,
    getRenderWorldCopies: () => false,
    unproject: () => ({ lng: 28.83, lat: 47.02 }),
    project: () => ({ x: 100, y: 100 }),
    queryRenderedFeatures: (pointOrOptions, { layers } = pointOrOptions) => {
      if (layers.includes(badgeLayer)) {
        badgeQueries += 1;
        return badgeHit ? [{ properties: { areaId: area.properties.id } }] : [];
      }
      if (layers.includes("navigator-region-hit")) return [area];
      return sites;
    },
    fitBounds: bounds => fits.push(bounds),
  };
  observeNavigatorMap(map, { projectUrl, getMapSnapshot: () => snapshot });
  await readViewport();
  const region = (event, fields) => windowListeners.get("message")({ origin, source: parent,
    data: { type: "navigator:map-regions", event, id: area.properties.id, projectUrl, ...fields },
  });
  region("choose");
  assert.deepEqual(fits.splice(0), [[[26, 45], [31, 49]]]);
  region("count", { count: "16.9K", siteCount: 16900, canShowSites: false });
  assert.equal(layers.get(badgeLayer).maxzoom, 12);
  assert.equal(layers.get("navigator-region-count-label").maxzoom, 12);
  assert.ok(sources.get("navigator-region-focus").data.features.some(feature => feature.properties.label === "16.9K"));

  const click = (pointerType = "mouse") => listeners.get("click")({
    target: canvas, detail: 1, pointerType, clientX: 100, clientY: 100, stopImmediatePropagation() {},
  });
  click();
  assert.deepEqual(fits, []);
  badgeHit = true;
  click();
  const browse = () => messages.filter(message => message.event === "browse-records");
  assert.equal(browse().length, 1);
  assert.equal(browse()[0].area.url, area.properties.url);
  assert.equal(browse()[0].projectUrl, projectUrl);
  assert.equal(browse()[0].snapshot, snapshot);
  region("request-state");
  region("show-sites", { projectUrl: projectUrl + "&stale=1" });
  assert.equal(browse().length, 1);
  click("touch");
  assert.equal(browse().length, 2);
  region("show-sites");
  assert.equal(browse().length, 3);
  assert.deepEqual(requestedSites, []);
  assert.deepEqual(fits, []);

  zoom = 12;
  const previousBadgeQueries = badgeQueries;
  click();
  assert.equal(badgeQueries, previousBadgeQueries);
  assert.equal(fits.length, 0);

  const cathedral = {
    layer: { id: markerLayer },
    geometry: { type: "Point", coordinates: [28.8345281, 47.0260616] },
    properties: { siteGroupId: "cathedral", entityCount: 1 },
  };
  sites = [cathedral];
  click();
  assert.equal(messages.findLast(message => message.type === "geolibre:event").payload.features[0].properties.siteGroupId, "cathedral");
  assert.equal(fits.length, 0);

  const inspectNext = () => {
    windowListeners.get("message")({ origin, source: parent,
      data: { type: "navigator:map-regions", event: "marker-step", direction: 1 },
    });
    return messages.findLast(message => message.event === "marker").marker;
  };
  sites = [{
    layer: { id: markerLayer },
    geometry: { type: "Point", coordinates: area.properties.label },
    properties: { aggregate: true, point_count: 4, entityCount: 4 },
  }];
  assert.equal(inspectNext().siteCount, 4);

  sites = [cathedral];
  for (const listener of tileListeners) listener({
    dataType: "source",
    sourceId: "source-modavis-combined-places-v1",
    tile: { tileID: { canonical: { z: 12, x: 2376, y: 1440 } } },
  });
  assert.equal(inspectNext().siteGroupId, "cathedral");

  const expandedLayer = "navigator-expanded-area-sites";
  const status = () => messages.findLast(message => message.event === "sites")?.state;
  const settle = () => new Promise(resolve => setImmediate(resolve));
  zoom = 7;
  region("count", { count: "2", siteCount: 2, canShowSites: true });
  click();
  await settle();
  assert.equal(status(), "error");
  assert.deepEqual(sources.get(expandedLayer).data.features, []);
  areaSites = [
    { type: "Feature", geometry: { type: "Point", coordinates: [28.8, 47.0] }, properties: { siteGroupId: "mapsite:public:first", entityCount: 1 } },
    { type: "Feature", geometry: { type: "Point", coordinates: [28.9, 47.1] }, properties: { siteGroupId: "mapsite:public:second", entityCount: 2 } },
  ];
  region("show-sites");
  await settle();
  assert.equal(status(), "visible");
  assert.equal(requestedSites.at(-1).pathname, "/api/map/areas/locadmin%3Amoldova/sites.geojson");
  assert.deepEqual(Object.fromEntries(requestedSites.at(-1).searchParams), { precision: "exact", q: "organ", snapshot });
  assert.deepEqual(fits.at(-1), [[28.8, 47.0], [28.9, 47.1]]);
  assert.equal(sources.get("navigator-region-focus").data.features.length, 1);
  sites = [{ ...sources.get(expandedLayer).data.features[0], layer: { id: expandedLayer } }];
  click("touch");
  const picked = messages.findLast(message => message.type === "geolibre:event").payload.features[0].properties;
  assert.equal(picked.siteGroupId, "mapsite:public:first");
  assert.equal(picked.areaId, area.properties.id);
  region("hide-sites");
  assert.equal(status(), "hidden");
  assert.deepEqual(sources.get(expandedLayer).data.features, []);
  assert.ok(sources.get("navigator-region-focus").data.features.some(feature => feature.properties.label === "2"));
});
