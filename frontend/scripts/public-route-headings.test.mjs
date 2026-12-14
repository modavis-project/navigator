import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import test from "node:test";
import vm from "node:vm";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";
import { localizePageFaq, pageFaq } from "../src/pageFaqContent.ts";
import { PUBLIC_COLLECTION_SURFACES, PUBLIC_PRIMARY_SURFACES } from "../src/surfaces.ts";
import { publicPageLabel, relatedApplicationNames } from "../src/uiLabels.ts";
import { testUiLocale } from "./ui-locale-test-support.mjs";
import { LoadingContent, UpdatingContent } from "./loading-content-test-support.mjs";

const require = createRequire(import.meta.url);
function load(name, pathname, search = "", stubs = {}) {
  const filename = name.endsWith(".ts") ? name : `${name}.tsx`;
  const source = readFileSync(new URL(`../src/${filename}`, import.meta.url), "utf8");
  const location = { pathname, search, origin: "https://navigator.test" };
  const context = {
    exports: {}, AbortController, URL, URLSearchParams, location, window: { location }, document: { title: "Navigator" },
    require: id => {
      if (Object.hasOwn(stubs, id)) return stubs[id];
      if (id === "./VenueReport") return load("VenueReport", pathname, search).exports;
      if (id === "./uiLocale") return load("uiLocale", pathname, search).exports;
      if (id === "./LoadingContent") return { LoadingContent, UpdatingContent };
      if (id === "./activityVocabularySearch") return {
        ActivityVocabularyInput: () => null,
        restoreActivityVocabularyDraft: query => query,
      };
      if (id === "./entityExport") return {
        useEntityPageTab: () => ({ activeTab: "overview", selectTab: () => {} }),
        EntityPageTabs: () => null,
        EntityTabPanel: ({ activeTab, tab, children }) => activeTab === tab ? children : null,
        EntityExportPanel: () => null,
      };
      if (id === "./publicExperience") return { IdentifierCopy: () => null };
      if (id === "./reviewerPresentation") return load("reviewerPresentation.ts", pathname, search).exports;
      if (id.startsWith("./")) return {};
      return require(id);
    },
  };
  vm.runInNewContext(ts.transpileModule(source, { compilerOptions: {
    target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX,
  } }).outputText, context);
  return context;
}
const render = (component, props = {}) => renderToStaticMarkup(createElement(component, props));
const assertPageHeading = (html, title) => {
  assert.equal([...html.matchAll(/<h1\b/g)].length, 1);
  assert.ok(html.includes(`<h1>${title}</h1>`), `Expected page heading: ${title}`);
};
const release = {
  title: "Pipe Organ Dataset", summary: "Public source evidence", changeFocus: "Explore records",
  limitations: [], countDefinitions: [], documentationPolicy: "Retained dataset evidence", releaseVersion: "1.6",
};

test("the API guide links both forms of the public reference", () => {
  const module = load("publicApiGuide", "/about/api");
  const html = render(module.exports.PublicApiGuide);
  assertPageHeading(html, "Navigator API guide");
  assert.match(html, /href="\/about\/api\?reference=1"/);
  assert.match(html, /href="\/navigator-api\.md" download=""/);
  for (const section of ["api-rest", "api-graphql", "api-reuse"]) {
    assert.ok(html.includes(`href="#${section}"`) && html.includes(`id="${section}"`));
  }
});

test("the tracked API reference renders tables, runnable examples and valid section links", () => {
  const module = load("publicApiReference", "/about/api", "?reference=1");
  const markdown = readFileSync(new URL("../public/navigator-api.md", import.meta.url), "utf8");
  const html = render(module.exports.PublicApiReferenceBody, { markdown });
  assert.match(html, /<table>/);
  assert.match(html, /<h2 id="graphql">GraphQL<\/h2>/);
  assert.match(html, /OrganAndPage/);
  assert.match(html, /Vox Humana\|8/);
  for (const [, anchor] of html.matchAll(/href="#([^"]+)"/g)) assert.ok(html.includes(`id="${anchor}"`), anchor);
  for (const row of markdown.split("\n").filter(line => line.startsWith("|"))) {
    assert.equal([...row.matchAll(/\|/g)].length, 3, row);
  }
  const untrusted = render(module.exports.PublicApiReferenceBody, { markdown: "## Links\n\n[x](javascript:alert(1)) <script>alert(1)</script>" });
  assert.doesNotMatch(untrusted, /href="javascript:|<script>/);
});

test("the German API reference preserves endpoint contracts, executable examples and section links", () => {
  const module = load("publicApiReference", "/about/api", "?reference=1");
  const english = readFileSync(new URL("../public/navigator-api.md", import.meta.url), "utf8");
  const german = readFileSync(new URL("../public/navigator-api.de.md", import.meta.url), "utf8");
  const endpointPaths = markdown => Array.from(markdown.matchAll(/`(\/[^`]+)`/g), match => match[1]).sort();
  const runnableExamples = markdown => Array.from(markdown.matchAll(/^```\w*\n([\s\S]+?)^```$/gm), match =>
    match[1].replace(/^# .*\n/gm, ""));
  const renderedSections = html => Array.from(html.matchAll(/<h[23] id="([^"]+)"/g), match => match[1]);
  const englishHtml = render(module.exports.PublicApiReferenceBody, { markdown: english });
  const germanHtml = render(module.exports.PublicApiReferenceBody, { markdown: german });
  assert.deepEqual(endpointPaths(german), endpointPaths(english));
  assert.deepEqual(runnableExamples(german), runnableExamples(english));
  assert.deepEqual(renderedSections(germanHtml), renderedSections(englishHtml));
  assert.match(germanHtml, /<h2 id="runtime-discovery">Verfügbare Funktionen prüfen<\/h2>/);
  for (const [, anchor] of germanHtml.matchAll(/href="#([^"]+)"/g)) assert.ok(germanHtml.includes(`id="${anchor}"`), anchor);
  for (const row of german.split("\n").filter(line => line.startsWith("|"))) {
    assert.equal([...row.matchAll(/\|/g)].length, 3, row);
  }
});

test("the public release guide owns its page h1 and the reviewer guide retains h2", () => {
  const module = load("releaseGuide", "/about/release");
  const publicHtml = render(module.exports.ReleaseGuideArea, { context: { ...release, dataProfile: "pod-1.5-public" } });
  assertPageHeading(publicHtml, release.title);
  assert.equal([...publicHtml.matchAll(/<h2\b/g)].length, 3);
  assert.doesNotMatch(publicHtml, /<h3\b/);
  assert.match(publicHtml, /href="\/about\/sources"/);
  assert.doesNotMatch(publicHtml, /zenodo\.org\/records\/22677893/);
  const published = { ...release, dataProfile: "pod-1.5-public", releaseVersion: "1.6.0", documentationUrl: "https://doi.org/10.5281/zenodo.22308263" };
  const publishedHtml = render(module.exports.ReleaseGuideArea, { context: published });
  assert.match(publishedHtml, /href="https:\/\/zenodo\.org\/records\/22677893">Archived Navigator 1\.0\.0 and installation files for POD 1\.6\.0<\/a>/);
  const privateHtml = render(module.exports.ReleaseGuideArea, { context: { ...release, dataProfile: "reviewer" } });
  assert.match(privateHtml, /<h2>Pipe Organ Dataset<\/h2>/);
  assert.doesNotMatch(privateHtml, /<h1\b/);
});

test("the sources guide groups collection links and purposes under accessible headings", () => {
  const catalogue = { releaseVersion: "1.6.0", categories: [
    { id: "organs", label: { en: "Organ collections", de: "Orgelsammlungen" }, sources: [
      { id: "catalogue", name: { en: "Organ Catalogue", de: "Orgelkatalog" }, purpose: { en: "Organ records", de: "Orgeldatensätze" }, url: "https://catalogue.example/", recordCount: 1234 },
    ] },
    { id: "maps", label: { en: "Maps", de: "Karten" }, sources: [
      { id: "map-data", name: { en: "Map data", de: "Kartendaten" }, purpose: { en: "Displays borders", de: "Stellt Grenzen dar" } },
    ] },
  ] };
  const module = load("publicSourcesGuide", "/about/sources", "", {
    "./usePublicRecord": { useRecord: path => {
      assert.equal(path, "/api/about/sources");
      return { data: catalogue };
    } },
  });
  const html = render(module.exports.PublicSourcesGuide);
  assert.equal([...html.matchAll(/<h1\b/g)].length, 1);
  assert.match(html, /<h1[^>]*>Sources used in Navigator<\/h1>/);
  assert.match(html, /aria-label="Source categories"/);
  assert.match(html, /href="#sources-organs"/);
  assert.match(html, /aria-labelledby="sources-organs"><h2 id="sources-organs">Organ collections<\/h2>/);
  assert.match(html, /href="https:\/\/catalogue\.example\/">Organ Catalogue<\/a>/);
  assert.match(html, /1,234 source records/);
  assert.match(html, /<dd>Organ records<\/dd>/);
  assert.match(html, /<dt>Map data<\/dt><dd>Displays borders<\/dd>/);
});

test("area overview renders the catalogue and map control while compact map counts are pending", () => {
  const area = {
    id: "locadmin:abc123", title: "Example area", type: "country", url: "/areas/example", parents: [],
    statistics: { organs: 100, places: 32, mappedSites: null },
    children: { total: 0, items: [], offset: 0, limit: 12 },
    organs: { total: 100, items: [{ id: "example", title: "Example organ", url: "/organs/example" }], offset: 0, limit: 12 },
  };
  const paths = [];
  const module = load("publicAreas", area.url, "", { "./usePublicRecord": { useRecord: path => {
    if (path) paths.push(path);
    return { data: path === "/api/areas/example?include_map=0" ? area : null };
  } } });
  const html = render(module.exports.PublicAreaPage, { id: "example" });
  assertPageHeading(html, area.title);
  assert.deepEqual(paths, ["/api/areas/example?include_map=0", "/api/areas/locadmin%3Aabc123/map/summary.json"]);
  assert.match(html, /Example organ/);
  assert.match(html, /Map of organ locations/);
  assert.match(html, /Cite or export selection/);
  assert.doesNotMatch(html, /<iframe/);
  assert.match(html, /<nav[^>]*aria-label="Organ result pages"/);
  assert.match(html, /href="\/areas\/example\?organ_offset=12#area-organs"/);
});

test("the public virtual instrument catalogue owns its page h1 without changing private heading depth", () => {
  const module = load("virtualInstruments", "/virtual-instruments");
  assertPageHeading(render(module.exports.VirtualInstrumentsArea, { publicProjection: true }), "Virtual instruments");
  const privateHtml = render(module.exports.VirtualInstrumentsArea, { publicProjection: false });
  assert.match(privateHtml, /<h2>Virtual instruments<\/h2>/);
  assert.doesNotMatch(privateHtml, /<h1\b/);
});

test("a public virtual instrument record names the instrument in its single page h1", () => {
  const module = load("virtualInstruments", "/virtual-instruments/EXAMPLE");
  const instrument = {
    id: "MDVS:VMIN:EXAMPLE", title: "Example virtual instrument", kind: {},
    relationships: { canonicalOrganRelations: [] }, platforms: { all: [] },
    availability: {}, evidence: {}, physicalInstrument: { location: {} },
  };
  assertPageHeading(render(module.PublicVirtualInstrumentDetail, { instrument, releaseVersion: "1.6", onBack: () => {} }), instrument.title);
});

test("the documentation hub has a meaningful page h1 before its data finishes loading", () => {
  const module = load("documentation", "/docs");
  assertPageHeading(render(module.exports.DocumentationArea), "Citable documentation begins with an approved release.");
});

test("the vocabulary hub has its own page h1", () => {
  const module = load("vocabularyHub", "/vocab");
  assertPageHeading(render(module.exports.VocabularyHub), "Terms, definitions and recorded uses");
});

test("terminology collection and term routes each name the active view in a single h1", () => {
  const collection = load("vocabularyHub", "/vocab/usage/stops");
  assertPageHeading(render(collection.exports.VocabularyUsage, { family: "stops" }), "Stops");
  const term = load("vocabularyHub", "/vocab/usage/stops", "?term=Vox+Humana");
  assertPageHeading(render(term.exports.VocabularyUsage, { family: "stops" }), "Vox Humana");
});

test("the stop-name story title, breadcrumb and FAQ identify the documented location", () => {
  const path = "/use-cases/regional-organ-stop-names";
  const app = readFileSync(new URL("../src/App.tsx", import.meta.url), "utf8");
  const routeTitle = app.split("\n").find(line => line.includes(`"${path}": "`))?.split('"')[3];
  assert.equal(routeTitle, "Organ stop names by documented location");
  for (const [locale, title] of [
    ["en", "Organ stop names by documented location"],
    ["de", "Registerbezeichnungen nach Standort laut Quelle"],
  ]) {
    const ui = testUiLocale(locale);
    const story = load("useCases", path, "", {"./uiLocale": {useUiLocale: () => ui}});
    assertPageHeading(render(story.exports.UseCasesArea), title);
    assert.equal(publicPageLabel(ui.t, path, "use-cases", routeTitle), title);
    assert.equal(localizePageFaq(pageFaq(path), ui.t).label, title);
  }
});

test("related applications show their names in the breadcrumb and localize card actions", () => {
  const applications = [
    ["orgrec", "OrgRec"], ["orgmap", "OrgMap"], ["vao-standard", "VAO Standard"],
    ["vao-cli", "VAO CLI"], ["vaoxr", "vaoXR"], ["vao-blender", "VAO Blender"],
    ["vao-unity", "VAO Unity"], ["ontology-network", "MODAVIS Ontology Network"],
  ];
  for (const [locale, action] of [["en", "About"], ["de", "Mehr zu"]]) {
    const ui = testUiLocale(locale);
    const stubs = {
      "./uiLocale": { useUiLocale: () => ui },
      "./uiLabels": { relatedApplicationNames },
    };
    const catalogue = render(load("relatedApplications", "/applications", "", stubs).exports.RelatedApplications);
    for (const [slug, name] of applications) {
      const path = `/applications/${slug}`;
      assert.match(catalogue, new RegExp(`href="${path}"`));
      assert.ok(catalogue.includes(`<span class="application-card-footer">${action} ${name} `), path);
      assert.equal(publicPageLabel(ui.t, path, "explore", "Explore"), name);
      assert.equal(publicPageLabel(ui.t, `${path}/`, "explore", "Explore"), name);
      const detail = render(load("relatedApplications", path, "", stubs).exports.RelatedApplications);
      assertPageHeading(detail, name);
    }
  }
});

test("virtual instrument aliases retain export resource fragments and history state", async () => {
  const canonicalPath = "/virtual-instruments/G7T3-YP55-5";
  const context = "?tab=export&resource=https%3A%2F%2Fw3id.org%2Fmodavis%2Fdataset#catalogue-source";
  for (const path of ["/virtual-instruments/MDVS%3AVMIN%3AG7T3-YP55-5", `${canonicalPath}/`, canonicalPath]) {
    const effects = [];
    const calls = [];
    const requests = [];
    const priorHistory = { from: "/virtual-instruments?producer=Pipeloops" };
    const module = load("virtualInstruments", path, "", {
      react: {
        useState: initial => [typeof initial === "function" ? initial() : initial, () => {}],
        useMemo: read => read(),
        useRef: current => ({ current }),
        useEffect: effect => effects.push(effect),
      },
      "./api": { publicGetJson: async path => {
        requests.push(path);
        return { virtualInstrument: { canonicalUrl: canonicalPath } };
      } },
    });
    module.window.location = new URL(path + context, "https://navigator.test");
    module.window.addEventListener = () => {};
    module.window.history = {
      state: priorHistory,
      replaceState: (state, _title, url) => calls.push({ state, url }),
    };
    module.exports.VirtualInstrumentsArea({ publicProjection: true, releaseContext: null });
    effects.forEach(effect => effect());
    await new Promise(setImmediate);
    assert.equal(requests.length, 1, path);
    assert.deepEqual(calls, path === canonicalPath ? [] : [{ state: priorHistory, url: canonicalPath + context }], path);
  }
});

test("virtual instrument pages distinguish single organs, unresolved evidence and composite specifications", () => {
  const cases = [
    ["G7T3-YP55-5", "Papenburg St Antonius Walcker", "E. F. Walcker", "Single real pipe organ", "single_site", null],
    ["AZS2-DJ7C-C", "1928 E. M. Skinner Dry Edition", "E. M. Skinner", "Single real pipe organ", "single_site", null],
    ["R0AZ-RB4S-S", "1681 Richborn, Buttforde", "Joachim Richborn", "Single real pipe organ", "single_site", "VS5E-JGHY-Y"],
    ["CT9X-8CFT-T", "Paramount 341", "Wurlitzer source ranks / Paramount virtual specification", "Composite/extended virtual theatre organ", "multiple_sites", null],
    ["NSQ8-VXF9-9", "108-V5-S Orgue Abbey, église Saint-Roch", "Abbey", "Modeled virtual instrument", "fictional_or_composite", null],
  ];
  for (const [id, title, builder, recordingBasis, type, target] of cases) {
    const path = `/virtual-instruments/${id}`;
    const module = load("virtualInstruments", path);
    const instrument = {
      id: `MDVS:VMIN:${id}`, title, kind: { recordingBasis }, platforms: { all: [] }, availability: {}, evidence: {},
      physicalInstrument: { builder, location: { type }, stopsOrRanks: type === "multiple_sites" ? "41 ranks" : null },
      relationships: { canonicalOrganRelations: [{
        representedOrganLabel: title,
        targetOrganMdvsId: target ? `MDVS:ENTY:${target}` : null,
        targetOrganTitle: target ? "Reformierte Kirche (Marienkirche), Buttforde" : null,
        resolutionState: target ? "accepted_canonical_organ_relation" : "unresolved_evidence_only",
      }] },
    };
    const html = render(module.PublicVirtualInstrumentDetail, { instrument, releaseVersion: "1.6.0", onBack: () => {} });
    assertPageHeading(html, title);
    if (target) {
      assert.ok(html.includes(`<a href="/organs/${target}">Reformierte Kirche (Marienkirche), Buttforde</a>`));
      assert.doesNotMatch(html, /No confirmed link/);
    } else {
      assert.match(html, /No confirmed link to a specific organ record/);
      assert.doesNotMatch(html, /href="\/organs\//);
    }
    if (type === "multiple_sites") {
      assert.match(html, /Source instruments and catalogue specification/);
      assert.match(html, /Source-organ evidence/);
      assert.match(html, /Stops \/ ranks in catalogue<\/dt><dd>41 ranks<\/dd>/);
      assert.doesNotMatch(html, /The physical instrument/);
    } else if (type === "fictional_or_composite") {
      assert.match(html, /Documented model or inspiration/);
    } else {
      assert.match(html, /The physical instrument/);
    }
  }
});

test("a legacy pipe-position reference preserves detail link context on canonicalization", async () => {
  const organId = "MDVS:ENTY:S8E6-3W8Q-Q";
  const componentId = "fixture:octave";
  const referenceId = "pipepos:v1:26a2cb8c2885fb3f00d1e33d8978d887";
  const canonicalReference = "pipepos:v2:1f9b840da8cec53fbd111fba0dc88a98";
  const base = `/organs/${encodeURIComponent(organId)}/components/${encodeURIComponent(componentId)}/pipe-positions/`;
  const canonicalPath = base + encodeURIComponent(canonicalReference);
  const viewContext = "?lang=de#pipe-position-record";
  const effects = [];
  const calls = [];
  const requests = [];
  const priorHistory = { from: `/organs/S8E6-3W8Q-Q?tab=specification` };
  const module = load("PipePositionDetailPage", base + encodeURIComponent(referenceId), "", {
    react: {
      useState: initial => [initial, () => {}],
      useMemo: read => read(),
      useEffect: effect => effects.push(effect),
    },
    "./api": { fetchFunctionalPipePositionDetail: async (...ids) => {
      requests.push(ids);
      return { canonicalPath, position: { label: "Octave 4′ · C4" } };
    } },
  });
  module.window.location = new URL(base + encodeURIComponent(referenceId) + viewContext, "https://navigator.test");
  module.window.history = { state: priorHistory, replaceState: (state, _title, url) => calls.push({ state, url }) };
  module.exports.PipePositionDetailPage({ organId, componentId, referenceId });
  effects.forEach(effect => effect());
  await new Promise(setImmediate);
  assert.deepEqual(requests, [[organId, componentId, referenceId]]);
  assert.deepEqual(calls, [{ state: priorHistory, url: canonicalPath + viewContext }]);
});

test("temperament citations distinguish shared BDO commentary from publication links", () => {
  const commentary = "https://bund-deutscher-orgelbaumeister.de/stimmungen/data/2hKi2.htm";
  const projection = {
    id: "2hKi2", title: "Kirnberger 2", source: { key: "bdo_tuning_systems" },
    precision: { label: "Rounded" }, commentary: { available: true }, centValues: [], toneOrder: [], toneRows: [],
    derivedIntervals: { fifths: [], majorThirds: [], absoluteCents: [], relativeToA: [] },
    literature: ["Lange", "Kelletat", "Dupont", "Devie", "Tessmer"].map((author, index) => ({
      citationText: author, entityId: `ent:bdo_tuning_systems:2hKi2:literature:${index}`,
      sourceUrl: commentary, sourcePath: `commentary.literature_entries[${index}]`, sourcePageIsProvenance: true,
    })),
  };
  const directUrl = "https://publisher.example.test/literature/reference";
  const directCitation = { citationText: "Publication link fixture", sourceUrl: directUrl, sourcePageIsProvenance: false };
  for (const [locale, commentaryLabel, directLabel] of [
    ["en", "BDO commentary citing these works", "Open publication link"],
    ["de", "BDO-Erläuterungen mit diesen Literaturangaben", "Link zur Publikation öffnen"],
  ]) {
    for (const publicProjection of [true, false]) {
      let stateIndex = 0;
      const record = { ...projection, publicProjection, literature: [...projection.literature, directCitation] };
      const module = load("Temperaments", "/temperaments/2hKi2", "?tab=technical", {
        react: {
          useState: initial => [stateIndex++ === 1 ? record : typeof initial === "function" ? initial() : initial, () => {}],
          useRef: current => ({ current }),
          useEffect: () => {},
        },
        "./uiLocale": { useUiLocale: () => testUiLocale(locale) },
        "./routeParameters": { positiveRouteInt: () => 0 },
        "./temperamentOccurrences": { temperamentCatalogueHref: () => "/temperaments", occurrenceScope: () => "all" },
        "./formatting": { formatInteger: value => String(value) },
      });
      const html = render(module.exports.TemperamentDetailPage, { tuningId: "2hKi2" });
      assert.equal(html.split(`href="${commentary}"`).length - 1, 1);
      assert.ok(html.includes(`>${commentaryLabel}</a>`));
      assert.ok(html.includes(`href="${directUrl}" target="_blank" rel="noreferrer">${directLabel}</a>`));
      for (const item of projection.literature) assert.ok(html.includes(`<strong>${item.citationText}</strong>`));
      assert.equal(html.includes("commentary.literature_entries[0]"), !publicProjection);
    }
  }
});

test("each Connoisseur catalogue row links to its own distributor product and SKU", () => {
  const module = load("virtualInstruments", "/virtual-instruments/T8ST-CSD8-8");
  const historicPublisher = "https://www.keymediaproductions.com/";
  const sourceUrls = ["https://www.hauptwerk.com/instruments/", historicPublisher];
  const editions = [
    ["T8ST-CSD8-8", "3-11", "KMP-CS-311", "3d1e47db17fa060df02e46844db413868ce60f5383141aa0c3da7586182c155f"],
    ["3Q9S-HFNV-V", "3-19", "KMP-CS-319", "daea48962dec2cf4a3accf76d003935395a935b1f2719888025aea46b2fb8cf8"],
    ["3VDP-22ED-D", "3-27", "KMP-CS-327", "353d0018da30c23e128abb0aba1bbf2ebb7ee2a44d6ba26252cc138500d2f1f1"],
    ["ZCR8-7X32-2", "3-35", "KMP-CS-335", "47483eba384e6a83d0681a9696a51c89caa9cb6836c07bfd09f2ca7f33f91c68"],
  ];
  const view = (instrument) => render(module.PublicVirtualInstrumentDetail, { instrument, releaseVersion: "1.6.0", onBack: () => {} });
  for (const [id, edition, sku, rowSha256] of editions) {
    const instrument = {
      id: `MDVS:VMIN:${id}`, title: `Connoisseur Series ${edition}`, producer: "KeyMedia Productions",
      kind: {}, platforms: { all: [] }, availability: {}, physicalInstrument: { location: {} },
      relationships: { canonicalOrganRelations: [] }, evidence: { rowSha256, sourceUrls },
    };
    const html = view(instrument);
    assert.ok(html.includes(`<dt>Distributor SKU</dt><dd>${sku}</dd>`));
    const products = [...html.matchAll(/href="(https:\/\/www\.hauptwerk\.com\/hauptwerk-store\/[^"]+)"[^>]*>Hauptwerk Store product page/g)];
    assert.deepEqual(products.map(match => match[1]), [`https://www.hauptwerk.com/hauptwerk-store/keymedia-productions-connoisseur-series-${edition}/`]);
    const provenance = html.match(/<summary>Source links recorded in the dataset<\/summary>(.*?)<\/details>/)?.[1];
    for (const url of sourceUrls) assert.ok(provenance?.includes(`href="${url}"`));
    const changedRow = view({ ...instrument, evidence: { ...instrument.evidence, rowSha256: editions.find(([other]) => other !== id)[3] } });
    const differentRecord = view({ ...instrument, id: "MDVS:VMIN:UNREVIEWED" });
    for (const unreviewed of [changedRow, differentRecord]) {
      assert.doesNotMatch(unreviewed, /Hauptwerk Store product page|Distributor SKU/);
      assert.ok(unreviewed.includes(`href="${historicPublisher}"`));
    }
  }
});

test("Featured records is the last collection and appears only once in navigation", () => {
  const collections = PUBLIC_COLLECTION_SURFACES.map(item => item.id);
  assert.equal(collections.at(-1), "featured");
  assert.equal(collections.filter(id => id === "featured").length, 1);
  assert.ok(!PUBLIC_PRIMARY_SURFACES.some(item => item.id === "featured"));
});

test("featured records have localised headings, links and shareable topic selections", () => {
  for (const [locale, title] of [["en", "Featured records"], ["de", "Ausgewählte Einträge"]]) {
    const ui = testUiLocale(locale);
    const page = search => render(load("FeaturedRecords", "/featured", search, {
      "./uiLocale": { useUiLocale: () => ui },
    }).exports.default);
    const all = page("");
    assertPageHeading(all, title);
    assert.equal(publicPageLabel(ui.t, "/featured", "featured", "Featured records"), title);
    assert.equal(page("?topic=unknown"), all);
    const links = html => Array.from(html.matchAll(/href="([^"]+)"/g), match => match[1].replaceAll("&amp;", "&"));
    const destinations = links(all);
    assert.ok(destinations.length >= 16);
    assert.equal(new Set(destinations).size, destinations.length);
    assert.ok(destinations.every(url => /^\/(organs|events|people|organizations|areas|historical-places|temperaments|virtual-instruments|scores|vocab)\//.test(url) || /^\/connections\?focus=MDVS%3AENTY%3A/.test(url) || url === "/connections?overview=all"));
    const topics = ["history", "evidence", "people", "places", "music"];
    const filtered = topics.map(topic => page("?topic=" + topic));
    assert.deepEqual(filtered.flatMap(links).sort(), destinations.sort());
    assert.match(filtered[0], /MF06-JGKW-W\?tab=history/);
    assert.match(filtered[0], /MM6K-16R2-2/);
    assert.match(filtered[0], /WCJG-ESPJ-J/);
    assert.doesNotMatch(filtered[0], /BWV 644/);
    assert.match(filtered[1], /S31R-NHKY-Y\?tab=specification/);
    assert.match(filtered[2], /Andreas Silbermann/);
    assert.match(filtered[2], locale === "de" ? /Netzwerkübersicht/ : /Network overview/);
    assert.ok(links(filtered[2]).includes("/connections?overview=all"));
    assert.ok(links(filtered[2]).includes("/connections?focus=MDVS%3AENTY%3AHP7R-VT8E-E&type=actor&layer=shared&overview=focus"));
    assert.match(filtered[3], /Kitzingen/);
    assert.match(filtered[4], /BWV 644/);
    assert.match(filtered[4], locale === "de" ? /Virtuelles Instrument/ : /Virtual instrument/);
  }
});
