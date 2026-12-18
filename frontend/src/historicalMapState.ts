import { parseMapCamera } from "./mapViewState";

export type HistoricalCredit = {
  name: string;
  url: string;
  license: string;
  licenseUrl: string;
  edition?: string;
  sourcesUrl?: string;
  simplified: boolean;
};

export type HistoricalSlice = {
  id: string;
  version: string;
  year: number;
  endYear?: number;
  date: string;
  dateLabel: string;
  precision: "day" | "year" | "approximate-year" | "year-range";
  level: string;
  available: boolean;
  retained?: boolean;
  url: string;
  credit: HistoricalCredit;
};

export type HistoricalRegion = {
  id: string;
  title: string;
  titleDe?: string;
  scope?: string;
  scopeDe?: string;
  group?: string;
  extent: string;
  bounds: [number, number, number, number];
  available: boolean;
  milestones: { year: number; label: string; labelDe?: string; sourceUrl: string }[];
  slices: HistoricalSlice[];
  retainedSlices?: HistoricalSlice[];
};

export type HistoricalPlaceLanguage = "present" | "ro" | "de" | "hu";
export type HistoricalVisibility = "both" | "first" | "second";
export type HistoricalSlot = "first" | "second";
export type HistoricalSliceRef = Pick<HistoricalSlice, "id" | "version" | "date" | "precision" | "url" | "credit">;
export const colonialCollection = "colonial-territories";
export type HistoricalDependencyFilter = { authority?: string; status?: string };
export type HistoricalDependencyFacets = {
  authorities: { code: string; name: string; nameDe?: string; count: number }[];
  statuses: { value: string; label?: string; labelDe?: string; count: number }[];
  powerProfiles?: { code: string; name: string; nameDe: string; firstYear: number; lastYear: number;
    years?: number[]; snapshots?: { year: number; date: string }[] }[];
};

export type HistoricalLayerState = {
  region: string;
  first: HistoricalSliceRef;
  second: HistoricalSliceRef | null;
  secondRegion?: string;
  dependencies?: HistoricalDependencyFilter;
  secondDependencies?: HistoricalDependencyFilter;
  show: HistoricalVisibility;
};

export type HistoricalUnit = {
  id: string;
  name: string;
  kind: string;
  level?: string;
  sourceCode?: string;
  parentName?: string;
  dateLabel?: string;
  sliceId: string;
  slot?: HistoricalSlot;
  sliceVersion?: string;
  nativeKind?: string;
  sourceRow?: string;
  sourceLayer?: string;
  authorityName?: string;
  sourceStatus?: string;
  validFrom?: string;
  validTo?: string;
  boundaryDefined?: boolean;
  geometryType?: string;
  sourceCredit?: HistoricalCredit;
  geometryValidFrom?: string;
  geometryValidTo?: string;
  boundaryNote?: string;
  boundaryNoteDe?: string;
  dateSourceUrl?: string;
  sourceSha256?: string;
  mapBounds?: [number, number, number, number];
  analysisAvailable?: boolean;
};

export function readHistoricalLanguage(value: string | null): HistoricalPlaceLanguage {
  return value === "ro" || value === "de" || value === "hu" ? value : "present";
}

export function readHistoricalVisibility(value: string | null): HistoricalVisibility {
  return value === "first" || value === "second" ? value : "both";
}

export function historicalLayerKey(state: HistoricalLayerState) {
  return JSON.stringify([state.region, state.first.id, state.first.version, state.second?.id, state.second?.version,
    state.show, state.secondRegion, state.dependencies, state.secondDependencies]);
}

const dependencyLabels: Record<string, [string, string]> = {
  colony: ["Colony", "Kolonie"],
  protectorate: ["Protectorate", "Protektorat"],
  occupied: ["Occupied territory", "Besetztes Gebiet"],
  mandate: ["Mandate", "Mandatsgebiet"],
  administered: ["Administered territory", "Verwaltetes Gebiet"],
  leased: ["Leased territory", "Pachtgebiet"],
};

export function readHistoricalDependencyFilter(region: string | undefined, authority: string | null, status: string | null) {
  if (region !== colonialCollection) return undefined;
  return {
    authority: authority && /^[0-9]{1,6}$/.test(authority) ? authority : undefined,
    status: status && Object.keys(dependencyLabels).includes(status) ? status : undefined,
  };
}

export function historicalDependencyLabel(value: string, locale: string) {
  return dependencyLabels[value]?.[locale === "de" ? 1 : 0] ?? value;
}

export function pinnedHistoricalSlice(region: HistoricalRegion | undefined, id: string | null, version: string | null) {
  return [...(region?.slices ?? []), ...(version ? region?.retainedSlices ?? [] : [])]
    .find(slice => slice.available && slice.id === id && (!version || slice.version === version));
}

export function historicalSliceUrl(value: HistoricalSliceRef, region: string, origin: string) {
  if (!/^[a-z][a-z-]{1,39}$/.test(region) || !/^[0-9]{4}$/.test(value.id)
    || !/^[a-z0-9][a-z0-9_.-]{1,79}$/.test(value.version)) return null;
  const expected = new URL(`/api/map/historical-geography/${region}/${value.id}.geojson`, origin);
  expected.searchParams.set("version", value.version);
  try {
    return new URL(value.url, origin).href === expected.href ? expected : null;
  } catch {
    return null;
  }
}

export function historicalSourceUrl(value: string | undefined) {
  if (!value) return undefined;
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : undefined;
  } catch {
    return undefined;
  }
}

export function historicalDateLabel(slice: Pick<HistoricalSlice, "date" | "precision" | "year"> & { dateLabel?: string }, locale: string) {
  if (slice.precision === "year-range" && slice.dateLabel) return slice.dateLabel;
  const day = /^\d{4}-\d{2}-\d{2}$/.test(slice.date) ? new Date(slice.date) : null;
  if (slice.precision === "day" && day && Number.isFinite(day.getTime())) {
    return new Intl.DateTimeFormat(locale, { dateStyle: "long", timeZone: "UTC" }).format(day);
  }
  if (slice.precision === "approximate-year") return `${locale.startsWith("de") ? "um" : "c."} ${slice.year}`;
  return String(slice.year);
}


export function historicalFrameAddress(referenceStyleUrl?: string, camera?: string | null) {
  const url = new URL("/map-viewer.html", window.location.origin);
  url.searchParams.set("mode", "historical");
  url.searchParams.set("url", "/api/map/project.geolibre.json?basemap=2&markers=3&precision=exact");
  if (referenceStyleUrl) url.searchParams.set("style", referenceStyleUrl);
  if (camera && parseMapCamera(camera)) url.searchParams.set("view", camera);
  return url.href;
}

export function historicalRegionLabel(region: HistoricalRegion, locale: string) {
  if (!locale.startsWith("de")) return region.title;
  if (region.titleDe) return region.titleDe;
  if (region.id === "germany") return "Deutschland";
  if (region.id === "southern-transylvania") return "Südliches Siebenbürgen";
  return region.title;
}
