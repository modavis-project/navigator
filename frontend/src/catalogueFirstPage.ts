import type { DigitalScoreList, EventListResponse, LiteratureList, OrganFacets, OrganListResponse, PersonListResponse, ReleaseContext, TuningSystemList } from "./api";
import type { CatalogResponse as VirtualInstrumentCatalogue } from "./virtualInstruments";

type CatalogueResponses = {
  organs: OrganListResponse & { exploreBuilders?: OrganFacets["builders"] };
  people: PersonListResponse;
  events: EventListResponse;
  scores: DigitalScoreList;
  literature: LiteratureList;
  temperaments: TuningSystemList;
  "virtual-instruments": VirtualInstrumentCatalogue;
  "stop-wordings": {
    family: "stops";
    title: string;
    group: string;
    description: string;
    publicCoreSha256: string;
    total: number;
    offset: number;
    limit: number;
    hasMore: boolean;
    items: { key: string; label: string; occurrences: number; href: string }[];
  };
};
type Catalogue = keyof CatalogueResponses;

export const ORGAN_PAGE_SIZE = 50;
export const PERSON_PAGE_SIZE = 18;
export const EVENT_PAGE_SIZE = 12;
export const SCORE_PAGE_SIZE = 36;
export const LITERATURE_PAGE_SIZE = 20;
export const TEMPERAMENT_PAGE_SIZE = 6;
export const VIRTUAL_INSTRUMENT_PAGE_SIZE = 12;

const catalogues = {
  organs: { path: "/organs", limit: ORGAN_PAGE_SIZE },
  people: { path: "/persons", limit: PERSON_PAGE_SIZE },
  events: { path: "/events", limit: EVENT_PAGE_SIZE },
  scores: { path: "/scores", limit: SCORE_PAGE_SIZE },
  literature: { path: "/literature", limit: LITERATURE_PAGE_SIZE },
  temperaments: { path: "/temperaments", limit: TEMPERAMENT_PAGE_SIZE },
  "virtual-instruments": { path: "/virtual-instruments", limit: VIRTUAL_INSTRUMENT_PAGE_SIZE },
  "stop-wordings": { path: "/vocab/usage/stops", limit: 30 },
} as const;

const firstPages = new Map<Catalogue, { snapshot: string; promise: Promise<unknown> }>();

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function facetLists(facets: unknown, keys: string[]): boolean {
  return record(facets) && keys.every(key => Array.isArray(facets[key]));
}

function validFirstPage(page: Catalogue, value: unknown): boolean {
  const { limit } = catalogues[page];
  if (!record(value) || value.offset !== 0 || value.limit !== limit
      || typeof value.total !== "number" || !Number.isSafeInteger(value.total) || value.total < 0
      || !Array.isArray(value.items) || value.items.length !== Math.min(value.total, limit)
      || !value.items.every(record)) {
    return false;
  }
  if (page === "people") {
    return record(value.page) && record(value.counts) && record(value.filters)
      && facetLists(value.facets, ["sources", "publicationStates", "roles", "entityClasses", "sortOptions"]);
  }
  if (page === "scores") {
    return value.mode === "surface" && value.sort === "analyzed"
      && facetLists(value.facets, ["collections", "formats", "evidence", "analysis"])
      && value.items.every(item => typeof item.scoreId === "string" && item.evidenceStrength === "strong"
        && record(item.collection) && Array.isArray(item.formats));
  }
  if (page === "literature") {
    return value.mode === "surface" && value.sort === "newest"
      && facetLists(value.facets, ["collections", "publicationTypes", "containerTypes", "confidences", "authors", "venues"])
      && value.items.every(item => typeof item.literatureId === "string" && record(item.source) && Array.isArray(item.authors));
  }
  if (page === "temperaments") {
    return value.mode === "surface" && facetLists(value.facets, ["groups", "precision", "commentary"])
      && value.items.every(item => typeof item.id === "string" && record(item.precision) && record(item.commentary)
        && Array.isArray(item.toneOrder) && Array.isArray(item.centValues));
  }
  if (page === "virtual-instruments") {
    return record(value.counts) && Array.isArray(value.reviewQueues)
      && facetLists(value.facets, ["producers", "platforms", "accessCategories", "countries", "granularities", "sortOptions"])
      && value.items.every(item => typeof item.id === "string" && record(item.relationships) && record(item.relationships.organDecision)
        && [item.platforms, item.localAvailability, item.availability, item.physicalInstrument].every(record));
  }
  if (page === "stop-wordings") {
    return value.family === "stops" && value.query === "" && value.sort === "frequency"
      && typeof value.title === "string" && typeof value.description === "string" && typeof value.group === "string"
      && typeof value.publicCoreSha256 === "string" && /^[a-f0-9]{64}$/.test(value.publicCoreSha256)
      && value.hasMore === (value.total > limit)
      && value.items.every(item => typeof item.key === "string" && typeof item.label === "string"
        && typeof item.href === "string" && item.href.startsWith("/vocab/usage/stops?")
        && typeof item.occurrences === "number" && Number.isSafeInteger(item.occurrences) && item.occurrences > 0);
  }
  return true;
}

async function readFirstPage(page: Catalogue, snapshot: string): Promise<unknown> {
  try {
    const response = await fetch(`/catalogue-first-page/v1/${page}.json`, {
      credentials: "same-origin",
      redirect: "error",
      signal: AbortSignal.timeout(1500),
    });
    if (!response.ok || !response.headers.get("Content-Type")?.includes("application/json")) return null;

    const body: unknown = await response.json();
    const snapshotKey = page === "stop-wordings" ? "readSnapshot" : "catalogueSnapshot";
    if (!record(body) || body.version !== 1 || body.page !== page || body[snapshotKey] !== snapshot
        || !validFirstPage(page, body.response)) {
      return null;
    }
    const builders = body.exploreBuilders;
    if (page === "organs" && record(body.response) && Array.isArray(builders) && builders.length <= 4
        && builders.every(item => record(item) && typeof item.builder === "string" && item.builder.trim()
          && item.builder !== "Builder unknown" && typeof item.count === "number" && Number.isSafeInteger(item.count) && item.count > 0)) {
      return { ...body.response, exploreBuilders: builders };
    }
    return body.response;
  } catch {
    return null;
  }
}

export async function readPreparedCataloguePage<T extends Catalogue>(
  page: T,
  context: ReleaseContext | null,
  signal: AbortSignal,
): Promise<CatalogueResponses[T] | null> {
  const snapshot = page === "stop-wordings" ? context?.readSnapshot : context?.catalogueSnapshot;
  if (context?.dataProfile !== "pod-1.5-public" || !context.readOnly
      || context.capabilities?.includes("authentication")
      || typeof snapshot !== "string" || !/^[a-f0-9]{64}$/.test(snapshot)) return null;
  let entry = firstPages.get(page);
  if (entry?.snapshot !== snapshot) {
    entry = { snapshot, promise: readFirstPage(page, snapshot) };
    firstPages.set(page, entry);
  }
  const initial = await entry.promise as CatalogueResponses[T] | null;
  signal.throwIfAborted();
  return initial;
}

export async function loadCataloguePage<T extends Catalogue>(
  page: T,
  context: ReleaseContext | null,
  defaultSelection: boolean,
  signal: AbortSignal,
  load: () => Promise<CatalogueResponses[T]>,
): Promise<CatalogueResponses[T]> {
  const path = window.location.pathname.replace(/\/+$/, "");
  const catalogueRoute = path === catalogues[page].path
    || (page === "organs" && path === "")
    || (page === "people" && path === "/people");
  if (defaultSelection && catalogueRoute && !window.location.search) {
    const initial = await readPreparedCataloguePage(page, context, signal);
    if (initial) return initial;
  }
  signal.throwIfAborted();
  return load();
}
