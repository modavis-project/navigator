import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";
import ts from "typescript";

const app = await readFile(new URL("../src/App.tsx", import.meta.url), "utf8");
const api = await readFile(new URL("../src/api.ts", import.meta.url), "utf8");
const catalogue = await readFile(new URL("../src/catalogueFirstPage.ts", import.meta.url), "utf8");
const requestCache = await readFile(new URL("../src/requestCache.ts", import.meta.url), "utf8");
const releaseBootstrap = await readFile(new URL("../src/releaseBootstrap.ts", import.meta.url), "utf8");
const surfaces = await readFile(new URL("../src/surfaces.ts", import.meta.url), "utf8");
const releaseGuide = await readFile(new URL("../src/releaseGuide.tsx", import.meta.url), "utf8");
const temperaments = await readFile(new URL("../src/Temperaments.tsx", import.meta.url), "utf8");

test("instance discovery revalidates a previous deployment's browser cache", async () => {
  const current = { capabilities: ["catalog", "entity_exports"], readSnapshot: "new" };
  const stale = { capabilities: ["catalog"] };
  const requests = [];
  const shared = { AbortSignal, AbortController, DOMException, setTimeout, clearTimeout, fetch: async (url, options) => {
    requests.push({ url, options });
    return { ok: true, text: async () => JSON.stringify(options.cache === "no-cache" ? current : stale) };
  } };
  const cacheContext = { exports: {}, ...shared };
  vm.runInNewContext(ts.transpileModule(requestCache, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText, cacheContext);
  const context = { exports: {}, ...shared, require: name => {
    assert.equal(name, "./requestCache");
    return cacheContext.exports;
  } };
  vm.runInNewContext(ts.transpileModule(api, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText, context);
  const result = await context.exports.fetchReleaseContext();
  assert.equal(requests[0].url, "/api/release-context");
  assert.equal(requests[0].options.cache, "no-cache");
  assert.equal(requests[0].options.signal.aborted, false);
  assert.deepEqual(JSON.parse(JSON.stringify(result)), current);
  await context.exports.publicGetJson("/api/temperaments");
  assert.equal(requests[1].options.headers["X-MODAVIS-POD-Snapshot"], current.readSnapshot);
});

test("the startup HTML accepts only complete active public release metadata", () => {
  const runtime = { exports: {} };
  vm.runInNewContext(ts.transpileModule(releaseBootstrap, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText, runtime);
  const context = {
    dataProfile: "pod-1.5-public", releaseState: "public_release_active", publicationAuthorized: true,
    releaseVersion: "1.6.0", publicationLabel: "Public dataset", readOnly: true,
    readSnapshot: "a".repeat(64), guideUrl: "/about/release", documentationUrl: "",
    documentationPolicy: "See the dataset record.", title: "About the data", summary: "Browse records.",
    changeFocus: "Explore areas.", capabilities: ["map"], limitations: [], countDefinitions: [],
  };
  const read = body => runtime.exports.readReleaseBootstrap({
    getElementById: id => {
      assert.equal(id, "navigator-release-bootstrap");
      return { matches: () => true, textContent: JSON.stringify(body) };
    },
  });
  const legacy = { version: 1, context };
  assert.equal(read(legacy).context.readSnapshot, context.readSnapshot);
  assert.equal(read(legacy).globalCounts, undefined);
  const globalCounts = { organs: 20, sourceEvidence: 30, withMedia: 10, mapped: 15 };
  const current = { version: 2, context, globalCounts };
  assert.deepEqual(JSON.parse(JSON.stringify(read(current))), { context, globalCounts });
  for (const badContext of [
    { ...context, readSnapshot: "unknown" }, { ...context, publicationAuthorized: false },
    { ...context, capabilities: ["authentication"] }, { ...context, countDefinitions: undefined },
  ]) {
    assert.equal(read({ ...current, context: badContext }), null);
  }
  for (const badCounts of [undefined, { ...globalCounts, mapped: -1 }, { ...globalCounts, organs: "20" }]) {
    assert.equal(read({ ...current, globalCounts: badCounts }), null);
  }
});

test("release context carries the public data profile and capability contract", () => {
  assert.match(api, /dataProfile\?: string/);
  assert.match(api, /capabilities\?: string\[\]/);
  assert.match(api, /catalogueSnapshot\?: string/);
  assert.match(surfaces, /surfaceAvailableForCapabilities/);
  assert.match(surfaces, /contribute: "contributions"/);
  assert.match(surfaces, /vmi: "virtual_instruments"/);
});

const snapshot = "a".repeat(64);
const publicRelease = { catalogueSnapshot: snapshot, dataProfile: "pod-1.5-public", readOnly: true };
const compiledCatalogue = ts.transpileModule(catalogue, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;

function catalogueLoader(path, fetch) {
  const context = { exports: {}, window: { location: new URL(path, "https://navigator.example") }, fetch, AbortSignal };
  vm.runInNewContext(compiledCatalogue, context);
  return context.exports.loadCataloguePage;
}

const firstPageCases = [
  { page: "organs", path: "/", limit: 50 },
  { page: "organs", path: "/organs", limit: 50 },
  { page: "people", path: "/persons", limit: 18 },
  { page: "events", path: "/events", limit: 12 },
  { page: "scores", path: "/scores", limit: 36 },
  { page: "literature", path: "/literature", limit: 20 },
  { page: "temperaments", path: "/temperaments", limit: 6 },
  { page: "virtual-instruments", path: "/virtual-instruments", limit: 12 },
];

function firstPagePacket(page, limit) {
  const view = {
    people: { page: {}, counts: {}, filters: {},
      facets: { sources: [], publicationStates: [], roles: [], entityClasses: [], sortOptions: [] } },
    scores: { mode: "surface", sort: "analyzed", facets: { collections: [], formats: [], evidence: [], analysis: [] },
      items: [{ scoreId: "score", evidenceStrength: "strong", collection: {}, formats: [] }] },
    literature: { mode: "surface", sort: "newest",
      facets: { collections: [], publicationTypes: [], containerTypes: [], confidences: [], authors: [], venues: [] },
      items: [{ literatureId: "publication", source: {}, authors: [] }] },
    temperaments: { mode: "surface", facets: { groups: [], precision: [], commentary: [] },
      items: [{ id: "temperament", precision: {}, commentary: {}, toneOrder: [], centValues: [] }] },
    "virtual-instruments": { counts: {}, reviewQueues: [],
      facets: { producers: [], platforms: [], accessCategories: [], countries: [], granularities: [], sortOptions: [] },
      items: [{ id: "instrument", relationships: { organDecision: {} }, platforms: {}, localAvailability: {}, availability: {}, physicalInstrument: {} }] },
  };
  return {
    version: 1, catalogueSnapshot: snapshot, page,
    response: {
      offset: 0, limit, total: 1, items: [{ id: "example" }],
      ...view[page],
    },
  };
}

test("public default catalogues reuse the exact snapshot first page", async () => {
  for (const { page, path, limit } of firstPageCases) {
    const packet = firstPagePacket(page, limit);
    const requests = [];
    const load = catalogueLoader(path, async (url, options) => {
      requests.push(url);
      assert.equal(options.credentials, "same-origin");
      return Response.json(packet);
    });
    const fallback = () => assert.fail("The validated first page should replace the live list request");
    const signal = new AbortController().signal;
    const [first, second] = await Promise.all([
      load(page, publicRelease, true, signal, fallback),
      load(page, publicRelease, true, signal, fallback),
    ]);
    assert.deepEqual(first, packet.response);
    assert.equal(first, second);
    assert.deepEqual(requests, [`/catalogue-first-page/v1/${page}.json`]);
  }
});

test("filtered, paginated, record, and restricted views use their own live requests", async () => {
  for (const [page, path, release, isDefault] of [
    ["organs", "/?q=Hamburg+Winterhude", publicRelease, true],
    ["organs", "/applications", publicRelease, true],
    ["organs", "/organs?offset=50", publicRelease, true],
    ["organs", "/organs?virtual_instrument=yes", publicRelease, true],
    ["organs", "/organs", publicRelease, false],
    ["people", "/people", publicRelease, true],
    ["people", "/people/ABCD-1234-X", publicRelease, true],
    ["people", "/persons?q=builder", publicRelease, true],
    ["events", "/events?type=transfer&route=both", publicRelease, true],
    ["events", "/events", { ...publicRelease, readOnly: false }, true],
    ["events", "/events", { ...publicRelease, capabilities: ["authentication"] }, true],
    ["scores", "/scores?offset=36", publicRelease, true],
    ["scores", "/scores?evidence_strength=all", publicRelease, true],
    ["literature", "/literature?year_from=1800", publicRelease, true],
    ["temperaments", "/temperaments?sort=occurrences_desc", publicRelease, true],
    ["virtual-instruments", "/virtual-instruments?country=Germany", publicRelease, true],
  ]) {
    const load = catalogueLoader(path, () => assert.fail("A nondefault view must not acquire a first page"));
    assert.equal(await load(page, release, isDefault, new AbortController().signal, async () => "live"), "live");
  }
});

test("score preloads reject a different scope or malformed card data", async () => {
  const packet = firstPagePacket("scores", 36);
  for (const item of [
    { ...packet.response.items[0], evidenceStrength: "candidate" },
    { ...packet.response.items[0], formats: null },
  ]) {
    const load = catalogueLoader("/scores", () => Response.json({
      ...packet, response: { ...packet.response, items: [item] },
    }));
    assert.equal(await load("scores", publicRelease, true, new AbortController().signal, async () => "live"), "live");
  }
});

test("invalid or missing catalogue assets fall back to the live first page", async () => {
  const packet = firstPagePacket("organs", 50);
  for (const response of [
    new Response(null, { status: 404 }),
    new Response("<!doctype html>"),
    Response.json({ ...packet, catalogueSnapshot: "b".repeat(64) }),
    Response.json({ ...packet, page: "events" }),
    Response.json({ ...packet, response: { ...packet.response, offset: 50 } }),
  ]) {
    const load = catalogueLoader("/organs", async () => response);
    assert.equal(await load("organs", publicRelease, true, new AbortController().signal, async () => "live"), "live");
  }
});

test("Explore accepts validated optional builder shortcuts with the organ first page", async () => {
  const packet = firstPagePacket("organs", 50);
  for (const exploreBuilders of [[{ builder: "A workshop", count: 14 }], [{ builder: "Invalid", count: -1 }]]) {
    const load = catalogueLoader("/", () => Response.json({ ...packet, exploreBuilders }));
    const result = await load("organs", publicRelease, true, new AbortController().signal,
      () => assert.fail("Optional builder metadata must not block valid organ rows"));
    const expected = exploreBuilders[0].count > 0 ? { ...packet.response, exploreBuilders } : packet.response;
    assert.deepEqual(JSON.parse(JSON.stringify(result)), expected);
  }
});

test("an abandoned preload does not start a live catalogue request", async () => {
  let finish;
  const load = catalogueLoader("/events", () => new Promise(resolve => { finish = resolve; }));
  const controller = new AbortController();
  const pending = load("events", publicRelease, true, controller.signal, () => assert.fail("Aborted navigation"));
  controller.abort();
  finish(new Response(null, { status: 404 }));
  await assert.rejects(pending, { name: "AbortError" });
});

test("public profile removes unsupported navigation and actor controls", () => {
  assert.match(app, /PUBLIC_PRIMARY_SURFACES\.filter\(\(item\) => surfaceAvailableForCapabilities/);
  assert.match(app, /PUBLIC_COLLECTION_SURFACES\.filter\(\(item\) => surfaceAvailableForCapabilities/);
  assert.match(app, /publicCapabilities\.includes\("authentication"\)/);
  assert.match(app, /publicCapabilities\.includes\("vocabulary"\)/);
  assert.match(app, /capabilities\.includes\("contributions"\)/);
  assert.match(app, /capabilities\.includes\("research"\)/);
  assert.match(app, /capabilities\.includes\("media"\)/);
  assert.match(app, /mediaCapabilityAvailable/);
  assert.match(app, /publicProjection=\{publicDatasetProfile\}/);
  assert.match(app, /<option value="stops">\{t\("organs.filters.mostStops", "Most documented stops", "Meiste dokumentierte Register"\)\}<\/option>/);
  assert.match(app, /Stop count indicates instrument scale, but it is not a pipe count/);
  assert.match(app, /!publicProjection && <option key="recent" value="recent"/);
  assert.match(app, /publicDatasetProfile \? datasetPublicationLabel : "Closed alpha"/);
  assert.match(app, /publicDatasetProfile \? t\("explore.about", "About the data", "Über die Daten"\) : "How to use the alpha"/);
  assert.match(app, /releaseContext && !publicDatasetProfile && activeSection !== "release-guide"/);
  assert.match(releaseGuide, /context\.dataProfile === "pod-1\.5-public"/);
  assert.match(releaseGuide, /What the public Navigator includes/);
  assert.match(releaseGuide, /Dataset and reproducibility details/);
  assert.match(releaseGuide, /What is not shown publicly/);
  assert.doesNotMatch(app, /Choose a reliable starting point for this alpha release/);
});

test("catalogue route synchronization uses requested filters and sort", () => {
  assert.match(app, /normalizeOrganCatalogFilters\(requestedOrganFilters, publicDatasetProfile, mediaCapabilityAvailable\)/);
  assert.match(app, /normalizeOrganCatalogSort\(requestedOrganSort, publicDatasetProfile, mediaCapabilityAvailable\)/);
  assert.match(app, /!sameOrganFilters\(nextOrganFilters, requestedOrganFilters\)\) setRequestedOrganFilters\(nextOrganFilters\)/);
  assert.match(app, /nextOrganSort !== requestedOrganSort\) setRequestedOrganSort\(nextOrganSort\)/);
});

test("unsupported direct routes return to Explore after capability discovery", () => {
  assert.match(app, /surfaceAvailableForCapabilities\(activeSection, publicCapabilities\)/);
  assert.match(app, /window\.history\.replaceState\(null, "", SECTION_PATHS\.explore\)/);
});

test("public literature and tuning systems remain linked without reviewer evidence", () => {
  assert.match(surfaces, /id: "literature"[\s\S]*?label: "Literature"/);
  assert.match(surfaces, /id: "temperaments"[\s\S]*?label: "Tuning systems"/);
  assert.match(temperaments, /function CentVectorSparkline/);
  assert.match(temperaments, /function TemperamentFingerprint/);
  assert.match(temperaments, /Equal temperament is the reference circle/);
  assert.match(temperaments, /!publicProjection && record\.sourceRecordId/);
  assert.match(temperaments, /activeTab === "overview" && !publicProjection/);
  assert.match(temperaments, /!publicProjection && <section className="panel-block">[\s\S]*?Provenance documents and entity refs/);
});

test("public media and literature actions remain bounded and human-readable", () => {
  assert.match(app, /const pageSize = 24/);
  assert.match(app, /aria-label=\{t\("organ\.media\.grid\.pages", "Media pages", "Medienseiten"\)\}/);
  assert.match(app, /item\.publicAccessLinks\?\.\[0\]/);
  assert.doesNotMatch(app, />IIIF manifest<\/a>/);
});
