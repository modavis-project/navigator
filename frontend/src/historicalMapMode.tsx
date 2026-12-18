import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { HistoricalPlaces, type HistoricalPlacePoint } from "./historicalPlaces";
import type { HistoricalOrganLocation } from "./historicalOrganSearch";
import { historicalDateLabel, historicalFrameAddress, historicalLayerKey, historicalRegionLabel, pinnedHistoricalSlice,
  readHistoricalDependencyFilter, readHistoricalLanguage, readHistoricalVisibility, historicalSourceUrl,
  type HistoricalLayerState, type HistoricalRegion, type HistoricalSlice, type HistoricalUnit,
  type HistoricalVisibility } from "./historicalMapState";
import { formatMapCamera, initialMapHash, parseMapCamera } from "./mapViewState";
import { useRecord } from "./usePublicRecord";
import { useUiLocale } from "./uiLocale";
import "./historicalGeography.css";

const HistoricalFeatureList = lazy(() => import("./historicalFeatureInspector"));
const DependencyPicker = lazy(() => import("./historicalDependencyPicker"));
const UnitEvidence = lazy(() => import("./historicalUnitEvidence"));
const SelectionSummary = lazy(() => import("./historicalUnitEvidence").then(module => ({ default: module.SelectionSummary })));
const EraRange = lazy(() => import("./historicalEraRange"));
const SpainCoveragePicker = lazy(() => import("./historicalSpainCoveragePicker"));
const EditionCredit = lazy(() => import("./historicalEditionCredit"));

type HistoricalAvailability = { regions: HistoricalRegion[]; referenceStyleUrl?: string; catalogue?: string; pod?: string };
type FrameStatus = "loading" | "ready" | "error";
type LayerStatus = { key: string; state: FrameStatus };

function chooseRange(slices: HistoricalSlice[], params: URLSearchParams) {
  const first = slices[0]?.year ?? 0;
  const last = slices.reduce((year, slice) => Math.max(year, slice.endYear ?? slice.year), first);
  const year = (value: string | null, fallback: number) => value && /^[1-9]\d{3}$/.test(value) ? Number(value) : fallback;
  const from = year(params.get("from"), first);
  const to = year(params.get("to"), last);
  return from <= to ? { from, to } : { from: to, to: from };
}

function overlapsRange(slice: HistoricalSlice, from: number, to: number) {
  return (slice.endYear ?? slice.year) >= from && slice.year <= to;
}

function belongsToSpain(region: HistoricalRegion | undefined) {
  return region?.id === "spain" || region?.group === "spain-municipal";
}

function CollectionPicker({ regions, selected, label, emptyLabel, choose }: {
  regions: HistoricalRegion[]; selected?: HistoricalRegion; label: string; emptyLabel: string; choose: (value: string) => void;
}) {
  const { t, intlLocale } = useUiLocale();
  const [choosingMunicipal, setChoosingMunicipal] = useState(false);
  const national = regions.find(item => item.id === "spain");
  const municipal = regions.filter(item => item.group === "spain-municipal").sort((a, b) =>
    historicalRegionLabel(a, intlLocale).localeCompare(historicalRegionLabel(b, intlLocale), intlLocale));
  const spain = belongsToSpain(selected);
  const municipalDetail = spain && (selected?.group === "spain-municipal" || choosingMunicipal);
  return <>
    <label>{label}
      <select value={spain ? "spain" : selected?.id ?? ""} onChange={event => {
        setChoosingMunicipal(false);
        const value = event.currentTarget.value;
        choose(value === "spain" ? national?.id ?? municipal[0]?.id ?? "" : value);
      }}>
        <option value="">{emptyLabel}</option>
        {regions.filter(item => !belongsToSpain(item)).map(item =>
          <option key={item.id} value={item.id}>{historicalRegionLabel(item, intlLocale)}</option>)}
        {(national || municipal.length > 0) && <option value="spain">{t("historical.spain.name", "Spain", "Spanien")}</option>}
      </select>
    </label>
    {spain && <Suspense fallback={null}><SpainCoveragePicker national={national} municipal={municipal}
      municipalDetail={municipalDetail} selected={selected} setChoosingMunicipal={setChoosingMunicipal} choose={choose} /></Suspense>}
  </>;
}

function ScopeDescription({ region }: { region: HistoricalRegion }) {
  const { t, locale } = useUiLocale();
  if (region.scope) return locale === "de" ? region.scopeDe ?? region.scope : region.scope;
  return t("map.era.sourceScope", "Dates and levels depend on the source.", "Grenzstände und Ebenen hängen von der Quelle ab.");
}

function sliceOption(slice: HistoricalSlice) {
  return slice.retained ? `${slice.id}@${slice.version}` : slice.id;
}

function hasSpatialOverlap(a: HistoricalRegion, b: HistoricalRegion) {
  return Math.max(a.bounds[0], b.bounds[0]) < Math.min(a.bounds[2], b.bounds[2])
    && Math.max(a.bounds[1], b.bounds[1]) < Math.min(a.bounds[3], b.bounds[3]);
}

export function HistoricalGeographyMap() {
  const { t, intlLocale } = useUiLocale();
  const { data, error, retry } = useRecord<HistoricalAvailability>("/api/map/historical-geography");
  const [params, setParams] = useState(() => new URLSearchParams(window.location.search));
  const [frameAttempt, setFrameAttempt] = useState(0);
  const [frameStatus, setFrameStatus] = useState<FrameStatus>("loading");
  const [layerStatus, setLayerStatus] = useState<LayerStatus | null>(null);
  const [inspection, setInspection] = useState<{ key: string; units: HistoricalUnit[] }>({ key: "", units: [] });
  const [showFeatureLists, setShowFeatureLists] = useState(false);
  const [slide, setSlide] = useState<number | null>(null);
  const [shared, setShared] = useState<"copied" | string | null>(null);
  const frameRef = useRef<HTMLIFrameElement>(null);
  const returnToOrgan = useRef<HTMLButtonElement>(null);
  const [organLocation, setOrganLocation] = useState<{
    key: string; id: string; slot: HistoricalUnit["slot"]; point: HistoricalOrganLocation; trigger: HTMLButtonElement;
  } | null>(null);
  const cameraHash = useRef(initialMapHash(window.location.hash).get("map"));
  const [frameCamera, setFrameCamera] = useState(cameraHash.current);
  const framedRegion = useRef<string | null>(null);
  const pointsRef = useRef<{ region: string; points: HistoricalPlacePoint[] } | null>(null);
  const restoredArea = useRef("");

  const regions = data?.regions ?? [];
  const requestedRegion = params.get("region");
  const region = requestedRegion ? regions.find(item => item.id === requestedRegion)
    : regions.find(item => item.id === "europe" && item.available)
      ?? regions.find(item => item.id === "southern-transylvania" && item.available)
      ?? regions.find(item => item.available) ?? regions[0];
  const editions = useMemo(() => [...(region?.slices ?? []), ...(region?.retainedSlices ?? [])].filter(slice => slice.available)
    .sort((a, b) => a.year - b.year || Number(Boolean(a.retained)) - Number(Boolean(b.retained))), [region]);
  const index = useMemo(() => [...(region?.slices ?? []), ...(region?.retainedSlices ?? [])].sort((a, b) => a.year - b.year), [region]);
  const { from, to } = chooseRange(index, params);
  const dates = useMemo(() => editions.filter(slice => overlapsRange(slice, from, to)), [editions, from, to]);
  const requestedDate = params.get("date");
  const requestedCompare = params.get("compare");
  const requestedFirst = pinnedHistoricalSlice(region, requestedDate, params.get("edition"));
  const first = requestedDate ? requestedFirst && overlapsRange(requestedFirst, from, to) ? requestedFirst : undefined
    : dates.find(item => !item.retained) ?? dates[0];
  const compareRegions = region ? regions.filter(item => item.available && item.id !== region.id && hasSpatialOverlap(region, item)) : [];
  const compareRegion = params.has("compareRegion") ? compareRegions.find(item => item.id === params.get("compareRegion")) : region;
  const compareDates = compareRegion === region ? dates : [...(compareRegion?.slices ?? []), ...(compareRegion?.retainedSlices ?? [])].filter(item => item.available);
  const candidate = pinnedHistoricalSlice(compareRegion, requestedCompare, params.get("compareEdition"));
  const second = candidate && compareDates.includes(candidate) && (compareRegion !== region || candidate !== first) ? candidate : undefined;
  const show = second ? readHistoricalVisibility(params.get("show")) : "first";
  const language = readHistoricalLanguage(params.get("names"));
  const regionId = region?.id ?? "";
  const compareRegionId = compareRegion?.id;
  const catalogue = params.get("catalogue") ?? data?.catalogue;
  const pod = params.get("pod") ?? data?.pod;
  const bounds = region?.bounds;
  const dependency = useMemo(() => readHistoricalDependencyFilter(regionId, params.get("authority"), params.get("status")), [params, regionId]);
  const compareDependency = useMemo(() => readHistoricalDependencyFilter(compareRegionId, params.get("compareAuthority"),
    params.get("compareStatus")), [params, compareRegionId]);
  const layer = useMemo<HistoricalLayerState | null>(() => regionId && first
    ? { region: regionId, first, second: second ?? null, secondRegion: second ? compareRegionId : undefined, show,
      dependencies: dependency, secondDependencies: second ? compareDependency : undefined } : null,
  [regionId, first, second, compareRegionId, show, dependency, compareDependency]);
  const key = layer ? historicalLayerKey(layer) : "";
  const active = frameStatus === "ready" && layerStatus?.key === key ? layerStatus.state : "loading";
  const requestedArea = params.get("feature") ?? params.get("unit");
  const requestedCompareArea = params.get("compareFeature");
  const legacySecond = !params.has("feature") && !!second && params.get("unitDate") === second.id && params.get("unitDate") !== first?.id;
  const selectedUnits = inspection.key === key ? inspection.units : [];
  const selectedPlace = selectedUnits.length ? null : params.get("place");
  const currentOrganLocation = organLocation?.key === key && selectedUnits.some(unit => unit.id === organLocation.id && unit.slot === organLocation.slot)
    ? organLocation : null;
  const currentIndex = first ? dates.indexOf(first) : -1;
  const selectedIndex = slide ?? Math.max(0, currentIndex);
  const sliderSlice = dates[selectedIndex] ?? first;
  const visibleBoundary = show === "second" ? second : first;


  const post = useCallback((type: string, message: object = {}) => {
    frameRef.current?.contentWindow?.postMessage({ type, ...message }, window.location.origin);
  }, []);

  useEffect(() => {
    if (organLocation && !currentOrganLocation) setOrganLocation(null);
    if (frameStatus !== "ready") return;
    const point = currentOrganLocation?.point;
    post("navigator:historical-organ-focus", point ?? {});
    if (point) {
      frameRef.current?.scrollIntoView({ block: "center" });
      returnToOrgan.current?.focus({ preventScroll: true });
    }
  }, [currentOrganLocation, frameStatus, organLocation, post]);

  const change = useCallback((fields: Record<string, string | undefined>) => {
    setShared(null);
    setSlide(null);
    setParams(previous => {
      const next = new URLSearchParams(previous);
      for (const [field, value] of Object.entries(fields)) {
        if (value) next.set(field, value);
        else next.delete(field);
      }
      return next;
    });
  }, []);

  const selectUnits = useCallback((units: HistoricalUnit[]) => {
    const feature = units.find(unit => unit.slot === "first")?.id;
    const compareFeature = units.find(unit => unit.slot === "second")?.id;
    // The map already applied this selection or is receiving the command below.
    restoredArea.current = JSON.stringify([key, feature ?? null, compareFeature ?? null, false]);
    setInspection({ key, units });
    change({ feature, compareFeature, place: undefined, unit: undefined, unitDate: undefined });
  }, [change, key]);

  useEffect(() => {
    const sameFrame = (event: MessageEvent) => event.origin === window.location.origin
      && event.source === frameRef.current?.contentWindow;
    const receive = (event: MessageEvent) => {
      if (!sameFrame(event)) return;
      const message = event.data;
      if (message?.type === "geolibre:ready") setFrameStatus("ready");
      if (message?.type === "geolibre:error") setFrameStatus("error");
      if (message?.type === "navigator:historical-geography-state") setLayerStatus(message);
      if (message?.type === "navigator:historical-unit" && message.key === key) {
        const units = message.units ?? (message.unit ? [message.unit] : []);
        if (message.fromClick) selectUnits(units);
        else setInspection({ key, units });
      }
      if (message?.type === "navigator:historical-place" && message.region === regionId) {
        change({ place: message.id, unit: undefined, unitDate: undefined, feature: undefined, compareFeature: undefined });
      }
      if (message?.type === "navigator:map-view" && message.camera
        && (cameraHash.current || framedRegion.current)) cameraHash.current = formatMapCamera(message.camera);
    };
    window.addEventListener("message", receive);
    return () => window.removeEventListener("message", receive);
  }, [change, key, regionId, selectUnits]);

  useEffect(() => {
    if (active !== "ready" || (!requestedArea && !requestedCompareArea)) return;
    const request = JSON.stringify([key, requestedArea, requestedCompareArea, legacySecond]);
    if (restoredArea.current === request) return;
    restoredArea.current = request;
    if (first && requestedArea && !legacySecond) post("navigator:historical-unit-select", { id: requestedArea, sliceId: first.id, slot: "first" });
    const other = requestedCompareArea ?? (legacySecond ? requestedArea : null);
    if (second && other) post("navigator:historical-unit-select", { id: other, sliceId: second.id, slot: "second" });
  }, [active, key, post, requestedArea, requestedCompareArea, legacySecond, first, second]);

  useEffect(() => {
    if (!data || frameStatus !== "loading") return;
    const timer = window.setTimeout(() => setFrameStatus("error"), 34000);
    return () => window.clearTimeout(timer);
  }, [data, frameStatus, frameAttempt]);

  useEffect(() => {
    if (frameStatus !== "ready") return;
    if (regionId && bounds && regionId !== framedRegion.current) {
      if (framedRegion.current !== null || !parseMapCamera(cameraHash.current)) {
        post("navigator:historical-geography-focus", { bounds });
      }
      framedRegion.current = regionId;
    }
    post("navigator:historical-geography", { layer });
    const localities = pointsRef.current;
    if (localities?.region === regionId && layer) post("navigator:historical-places", localities);
  }, [bounds, frameStatus, layer, post, regionId]);

  const onPoints = useCallback((points: HistoricalPlacePoint[]) => {
    pointsRef.current = { region: regionId, points };
    if (frameStatus === "ready") post("navigator:historical-places", pointsRef.current);
  }, [frameStatus, post, regionId]);

  const onPlaceFocus = useCallback((position: [number, number]) => {
    post("navigator:historical-place-focus", { position });
  }, [post]);

  const onPlaceSelection = useCallback((id: string | null) => {
    if (id) {
      setInspection({ key: "", units: [] });
      post("navigator:historical-unit-clear");
    }
    change({ place: id ?? undefined, unit: undefined, unitDate: undefined, feature: undefined, compareFeature: undefined });
  }, [change, post]);

  useEffect(() => {
    if (frameStatus === "ready") post("navigator:historical-place-selection", { id: selectedPlace });
  }, [frameStatus, post, selectedPlace]);

  function chooseRegion(value: string) {
    const next = regions.find(item => item.id === value);
    const switchingWithinSpain = belongsToSpain(region) && belongsToSpain(next);
    const matchingDate = switchingWithinSpain && first ? pinnedHistoricalSlice(next, first.id, null) : undefined;
    const comparisonSource = switchingWithinSpain && next && compareRegion && second && hasSpatialOverlap(next, compareRegion)
      ? compareRegion : undefined;
    const matchingComparison = comparisonSource && (comparisonSource !== next || second !== matchingDate) ? second : undefined;
    change({ region: value, date: matchingDate?.id, edition: matchingDate?.version,
      compareRegion: matchingComparison && comparisonSource !== next ? comparisonSource?.id : undefined,
      compare: matchingComparison?.id, compareEdition: matchingComparison?.version,
      from: undefined, to: undefined, show: matchingComparison ? show : undefined, place: undefined, unit: undefined, unitDate: undefined,
      feature: undefined, compareFeature: undefined, authority: undefined, status: undefined,
      compareAuthority: undefined, compareStatus: undefined });
    setInspection({ key: "", units: [] });
  }

  function chooseDate(slice: HistoricalSlice) {
    change({
      date: slice.id, edition: slice.version, unit: undefined, unitDate: undefined, feature: undefined, compareFeature: undefined,
      ...(compareRegion === region && second === slice ? { compare: undefined, compareEdition: undefined, show: undefined } : {}),
    });
  }

  function chooseTimeWindow(low: number, high: number) {
    const available = editions.filter(slice => overlapsRange(slice, low, high));
    const date = first && available.includes(first) ? first : available[0];
    const comparator = second && (compareRegion !== region || (available.includes(second) && date !== second)) ? second : undefined;
    change({ from: String(low), to: String(high), date: date?.id, edition: date?.version,
      compare: comparator?.id, compareEdition: comparator?.version, show: comparator ? show : undefined,
      unit: undefined, unitDate: undefined, feature: undefined, compareFeature: undefined });
  }

  function shareUrl() {
    const url = new URL(window.location.href);
    url.search = params.toString();
    url.searchParams.set("mode", "historical");
    if (regionId) url.searchParams.set("region", regionId);
    if (first) {
      url.searchParams.set("date", first.id);
      url.searchParams.set("edition", first.version);
    }
    if (second) {
      url.searchParams.set("compare", second.id);
      url.searchParams.set("compareEdition", second.version);
      if (compareRegionId && compareRegionId !== regionId) url.searchParams.set("compareRegion", compareRegionId);
    }
    if (catalogue) url.searchParams.set("catalogue", catalogue);
    if (pod) url.searchParams.set("pod", pod);
    if (selectedPlace && selectedUnits.length === 0) url.searchParams.set("place", selectedPlace);
    else url.searchParams.delete("place");
    url.searchParams.delete("unit");
    url.searchParams.delete("unitDate");
    url.searchParams.delete("feature");
    url.searchParams.delete("compareFeature");
    for (const unit of selectedUnits) {
      url.searchParams.set(unit.slot === "second" ? "compareFeature" : "feature", unit.id);
    }
    if (cameraHash.current) {
      const hash = initialMapHash(url.hash);
      hash.set("map", cameraHash.current);
      hash.delete("area");
      url.hash = hash.toString();
    }
    return url;
  }

  // Keep the address of the dated selection usable without creating history
  // entries for a series of slider commits. Camera changes are copied on demand.
  useEffect(() => {
    const address = new URL(window.location.href);
    const query = new URLSearchParams(params);
    query.set("mode", "historical");
    if (regionId && first) {
      query.set("region", regionId);
      query.set("date", first.id);
      query.set("edition", first.version);
      if (second) query.set("compareEdition", second.version);
    }
    address.search = query.toString();
    if (address.href !== window.location.href) window.history.replaceState(window.history.state, "", address);
  }, [params, regionId, first, second]);

  const dateTitle = (slice: HistoricalSlice) => historicalDateLabel(slice, intlLocale);
  const dateOptionTitle = (slice: HistoricalSlice) => slice.retained
    ? `${dateTitle(slice)} · ${slice.credit.edition ?? slice.version}` : dateTitle(slice);
  const selectedUnavailable = Boolean(requestedDate && !first);
  const compareUnavailable = Boolean(requestedCompare && !second);
  const milestones = region?.milestones.filter(item => item.year >= from && item.year <= to) ?? [];
  const resetFrame = () => {
    setFrameCamera(cameraHash.current);
    setFrameStatus("loading");
    setLayerStatus(null);
    setOrganLocation(null);
    setFrameAttempt(attempt => attempt + 1);
    framedRegion.current = null;
    restoredArea.current = "";
  };
  const copy = () => {
    const url = shareUrl().href;
    void Promise.resolve().then(() => navigator.clipboard.writeText(url)).then(
      () => setShared("copied"), () => setShared(url));
  };
  const heading = t("map.era.mode", "Historical geography", "Historische Geografie");

  const selectFeature = (unit: HistoricalUnit) => {
    selectUnits([...selectedUnits.filter(item => item.slot !== unit.slot), unit]);
    post("navigator:historical-unit-select", { id: unit.id, sliceId: unit.sliceId, slot: unit.slot });
  };

  const clearFeatures = () => {
    selectUnits([]);
    post("navigator:historical-unit-clear");
  };

  return <section className="historical-era" aria-label={heading}>
    <div className="historical-era-controls">
      {error ? <p role="alert">{t("map.era.manifestError", "Historical coverage could not be loaded.", "Die historische Abdeckung konnte nicht geladen werden.")}{" "}
        <button type="button" className="secondary" onClick={retry}>{t("map.retry", "Try again", "Erneut versuchen")}</button></p>
        : !data ? <p role="status">{t("map.era.manifestLoading", "Loading historical coverage…", "Historische Abdeckung wird geladen …")}</p> : <>
        <div className="historical-era-pickers">
          <CollectionPicker regions={regions} selected={region} label={t("map.era.region", "Region", "Region")}
            emptyLabel={t("map.era.chooseRegion", "Choose a region", "Region auswählen")} choose={chooseRegion} />
          {regionId === "southern-transylvania" && <label>{t("map.era.language", "Place labels", "Ortsnamen")}
            <select value={language} onChange={event => change({ names: event.currentTarget.value })}>
              <option value="present">{t("map.era.presentNames", "Present-day names", "Heutige Namen")}</option>
              <option value="de">{t("map.era.deNames", "German", "Deutsch")}</option>
              <option value="ro">{t("map.era.roNames", "Romanian", "Rumänisch")}</option>
              <option value="hu">{t("map.era.huNames", "Hungarian", "Ungarisch")}</option>
            </select>
          </label>}
          {index.length > 1 && <Suspense fallback={null}>
            <EraRange key={`${regionId}:${from}:${to}`} from={from} to={to} change={chooseTimeWindow} />
          </Suspense>}
        </div>
        {!region && requestedRegion && <p role="alert">{t("map.era.unknownRegion", "This historical region is unavailable.", "Diese historische Region ist nicht verfügbar.")}</p>}
        {region && !editions.length && <p role="status">{t("map.era.noSource", "This region has no boundary archive available in this installation.",
          "Für diese Region ist in dieser Installation kein Grenzarchiv verfügbar.")}</p>}
        {editions.length > 0 && !dates.length && <p role="status">{t("map.era.emptyRange", "No documented boundary dates fall within this era range.",
          "In diesem Zeitraum stehen keine belegten Grenzstände zur Verfügung.")}</p>}
        {region && <p className="historical-era-scope"><ScopeDescription region={region} /></p>}
        {dates.length > 0 && <div className="historical-era-dates">
          <label>{t("map.era.dateSlider", "Boundary timeline", "Zeitleiste der Grenzen")}{sliderSlice && <span className="historical-era-date-value" aria-hidden="true">{dateTitle(sliderSlice)}</span>}
            <input type="range" min={0} max={dates.length - 1} step={1} value={selectedIndex}
              disabled={dates.length < 2}
              aria-valuetext={sliderSlice ? dateTitle(sliderSlice) : undefined}
              onChange={event => setSlide(Number(event.currentTarget.value))}
              onKeyUp={event => {
                if (["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "PageUp", "PageDown"].includes(event.key)) {
                  const target = dates[Number(event.currentTarget.value)];
                  if (target) chooseDate(target);
                }
              }}
              onPointerUp={event => { const target = dates[Number(event.currentTarget.value)]; if (target) chooseDate(target); }}
              onBlur={() => { if (slide !== null && dates[slide]) chooseDate(dates[slide]); }} />
          </label>
          <label>{t("map.era.date", "Boundary date", "Grenzstand")}
            <select value={first ? sliceOption(first) : ""} onChange={event => {
              const next = dates.find(slice => sliceOption(slice) === event.currentTarget.value);
              if (next) chooseDate(next);
            }}>
              {!first && <option value="">{t("map.era.chooseDate", "Choose a documented date", "Belegten Grenzstand wählen")}</option>}
              {dates.map(slice => <option key={sliceOption(slice)} value={sliceOption(slice)}>{dateOptionTitle(slice)}</option>)}
            </select>
          </label>
          <div className="historical-era-steps">
            <button type="button" className="secondary" disabled={currentIndex <= 0}
              onClick={() => chooseDate(dates[currentIndex - 1])}>{t("map.era.previousDate", "Previous date", "Vorheriger Stand")}</button>
            <button type="button" className="secondary" disabled={currentIndex < 0 || currentIndex >= dates.length - 1}
              onClick={() => chooseDate(dates[currentIndex + 1])}>{t("map.era.nextDate", "Next date", "Nächster Stand")}</button>
          </div>
          {compareRegions.length > 0 && <CollectionPicker key={regionId} regions={compareRegions}
            selected={compareRegion !== region ? compareRegion : undefined}
            label={t("historical.compare.source", "Comparison collection", "Vergleichssammlung")}
            emptyLabel={t("historical.compare.same", "Same collection", "Gleiche Sammlung")} choose={value => change({
              compareRegion: value || undefined, compare: undefined, compareEdition: undefined,
              show: undefined, compareFeature: undefined, unit: undefined, unitDate: undefined, compareAuthority: undefined, compareStatus: undefined,
            })} />}
          {(compareDates.some(item => compareRegion !== region || item !== first) || requestedCompare) && <label>{t("map.era.compare", "Compare with", "Vergleichen mit")}
            <select value={second ? sliceOption(second) : ""} onChange={event => {
              const selection = compareDates.find(slice => sliceOption(slice) === event.currentTarget.value);
              change({ compare: selection?.id, compareEdition: selection?.version, show: selection ? "both" : undefined,
                unit: undefined, unitDate: undefined, compareFeature: undefined });
            }}>
              <option value="">{t("map.era.noCompare", "No comparison", "Kein Vergleich")}</option>
              {compareDates.filter(slice => compareRegion !== region || slice !== first).map(slice =>
                <option key={sliceOption(slice)} value={sliceOption(slice)}>{dateOptionTitle(slice)}</option>)}
            </select>
          </label>}
          {second && <label>{t("map.era.show", "Show boundaries", "Grenzen anzeigen")}
            <select value={show} onChange={event => change({ show: event.currentTarget.value as HistoricalVisibility,
              unit: undefined, unitDate: undefined, feature: undefined, compareFeature: undefined })}>
              <option value="both">{t("map.era.both", "Both dates", "Beide Grenzstände")}</option>
              <option value="first">{first && dateTitle(first)}</option>
              <option value="second">{dateTitle(second)}</option>
            </select>
          </label>}
        </div>}
        {first && dependency && <Suspense fallback={null}><DependencyPicker key={`${regionId}:${first.id}:${first.version}`} region={regionId} slice={first}
          value={dependency} slot="A" choose={value => {
            const other = selectedUnits.find(unit => unit.slot === "second");
            change({ authority: value.authority, status: value.status, feature: undefined,
              compareFeature: other?.id, unit: undefined, unitDate: undefined });
          }} /></Suspense>}
        {second && compareDependency && compareRegionId && <Suspense fallback={null}><DependencyPicker key={`comparison:${compareRegionId}:${second.id}:${second.version}`}
          region={compareRegionId} slice={second} value={compareDependency} slot="B" choose={value => {
            const other = selectedUnits.find(unit => unit.slot !== "second");
            change({ compareAuthority: value.authority, compareStatus: value.status,
              compareFeature: undefined, feature: other?.id, unit: undefined, unitDate: undefined });
          }} /></Suspense>}
        {second && compareRegion && compareRegion !== region && <p className="historical-era-scope">
          {t("historical.compare.coverage", "Coverage and administrative levels may differ.", "Abdeckung und Verwaltungsebenen können sich unterscheiden.")}{" "}
          <ScopeDescription region={compareRegion} />
        </p>}
        {(selectedUnavailable || compareUnavailable) && <p role="alert">{t("map.era.editionUnavailable",
          "A requested boundary edition is unavailable in this range. Choose a documented date from the list.",
          "Eine angeforderte Grenzausgabe ist in diesem Zeitraum nicht verfügbar. Wählen Sie einen belegten Stand aus der Liste.")}</p>}
        {milestones.length > 0 && <details className="historical-era-milestones">
          <summary>{t("map.era.milestones", "Changes between snapshots", "Änderungen zwischen den Grenzständen")}</summary>
          <ul>{milestones.map(item => <li key={item.year}>
            {item.year} · <a href={historicalSourceUrl(item.sourceUrl)}>{intlLocale.startsWith("de") ? item.labelDe ?? item.label : item.label}</a>
          </li>)}</ul>
        </details>}
      </>}
    </div>
    {data && <div className="historical-era-map" aria-busy={frameStatus === "loading"}>
      <iframe ref={frameRef} key={frameAttempt} src={historicalFrameAddress(data.referenceStyleUrl, frameCamera)} title={heading}
        className={frameStatus === "ready" ? "is-ready" : ""} allowFullScreen />
      <span className="sr-only" role="status">{selectedUnits.map(unit => unit.name).join(" · ")}</span>
      {selectedUnits.length > 0 && <Suspense fallback={null}><SelectionSummary units={selectedUnits} comparison={Boolean(second)} /></Suspense>}
      {frameStatus !== "ready" && <div className="historical-era-placeholder">
        {frameStatus === "loading" ? <p role="status">{t("map.era.loadingBasemap", "Loading the map…", "Die Karte wird geladen …")}</p>
          : <p role="alert">{t("map.era.mapUnavailable", "The map could not be loaded.", "Die Karte konnte nicht geladen werden.")}{" "}
            <button type="button" className="secondary" onClick={resetFrame}>{t("map.retry", "Try again", "Erneut versuchen")}</button></p>}
      </div>}
    </div>}
    <div className="historical-era-foot">
      <div>
        {first && <Suspense fallback={null}><ul className="historical-era-credits">
          {(show !== "second" || !second) && <EditionCredit slice={first} />}
          {second && show !== "first" && <EditionCredit slice={second} secondary />}
        </ul></Suspense>}
        {frameStatus === "ready" && layer && active !== "ready" && (active === "error" ? <p role="alert">
          {t("map.era.layerError", "The selected historical boundaries could not be loaded.", "Die gewählten historischen Grenzen konnten nicht geladen werden.")}{" "}
          <button type="button" className="secondary" onClick={() => {
            setLayerStatus(null);
            post("navigator:historical-geography", { layer });
          }}>{t("map.retry", "Try again", "Erneut versuchen")}</button></p>
          : <p role="status">{t("map.historical.loading", "Loading historical boundaries…", "Historische Grenzen werden geladen …")}</p>)}
        {region && active === "ready" && <p className="historical-era-scope">
          {region.id === "germany"
            ? t("map.era.pickDistrict", "Zoom in and select a district point or label.", "Vergrößern Sie die Karte und wählen Sie einen Kreispunkt oder eine Kreisbezeichnung.")
            : t("map.era.pickUnit", "Select an area or place to see its evidence.", "Wählen Sie ein Gebiet oder einen Ort, um die Belege zu sehen.")}
        </p>}
      </div>
      <div className="historical-era-map-actions">
        {bounds && <button type="button" className="secondary" disabled={frameStatus !== "ready"}
          onClick={() => post("navigator:historical-geography-focus", { bounds })}>{t("map.era.focus", "Show region", "Region anzeigen")}</button>}
        <button type="button" className="secondary" disabled={!first || selectedUnavailable || compareUnavailable}
          onClick={copy}>{t("map.era.copy", "Copy historical view", "Historische Ansicht kopieren")}</button>
        {currentOrganLocation && <div className="historical-organ-map-focus">
          <strong role="status">{currentOrganLocation.point.label}</strong>
          <button type="button" className="secondary" ref={returnToOrgan} onClick={() => currentOrganLocation.trigger.focus()}>
            {t("historical.organs.backToResult", "Return to evidence result", "Zum Belegergebnis zurückkehren")}</button>
        </div>}
        {shared === "copied" && <span role="status">{t("map.copiedLink", "Map link copied.", "Kartenlink kopiert.")}</span>}
        {shared && shared !== "copied" && <input readOnly value={shared}
          aria-label={t("map.era.viewLink", "Historical view link", "Link zur historischen Ansicht")}
          onFocus={event => event.currentTarget.select()} />}
      </div>
    </div>
    {first && region && <details className="historical-era-milestones" onToggle={event => setShowFeatureLists(event.currentTarget.open)}>
      <summary>{t("historical.features.open", "Inspect and search boundary features", "Grenzbelege ansehen und durchsuchen")}</summary>
      {showFeatureLists && <Suspense fallback={<p role="status">{t("historical.features.loading", "Loading features…", "Gebiete werden geladen …")}</p>}>
        <div className="historical-feature-panels">
        <HistoricalFeatureList key={`${regionId}:${first.version}:${first.id}:${dependency?.authority ?? ""}:${dependency?.status ?? ""}`}
          region={region} slice={first} slot="first" dependency={dependency} selected={selectedUnits.find(unit => unit.slot === "first")?.id} onSelect={selectFeature} />
        {second && compareRegion && <HistoricalFeatureList
          key={`comparison:${compareRegionId}:${second.version}:${second.id}:${compareDependency?.authority ?? ""}:${compareDependency?.status ?? ""}`}
          region={compareRegion} slice={second} slot="second" dependency={compareDependency} selected={selectedUnits.find(unit => unit.slot === "second")?.id}
          onSelect={selectFeature} />}
        </div>
      </Suspense>}
    </details>}
    <Suspense fallback={null}><div className="historical-feature-panels">{selectedUnits.map(unit => {
      const slice = unit.slot === "second" ? second : first;
      const sourceRegion = unit.slot === "second" ? compareRegionId : regionId;
      return slice && sourceRegion && <UnitEvidence key={`${unit.slot}:${sourceRegion}:${slice.version}:${slice.id}:${unit.id}:${pod}`} unit={unit} slice={slice}
        region={sourceRegion} pod={pod} canLocate={frameStatus === "ready"} close={clearFeatures}
        locateBoundary={() => {
          post("navigator:historical-geography-focus", { bounds: unit.mapBounds, detailed: true });
          frameRef.current?.scrollIntoView({ block: "center" });
          frameRef.current?.focus({ preventScroll: true });
        }}
        locate={(point, trigger) => setOrganLocation({ key, id: unit.id, slot: unit.slot, point, trigger })}
        clearLocation={mode => setOrganLocation(previous =>
          previous?.id === unit.id && previous.slot === unit.slot && previous.point.mode === mode ? null : previous)} />;
    })}</div></Suspense>
    {regionId && <HistoricalPlaces key={regionId} region={regionId} year={visibleBoundary?.year} language={language}
      catalogue={catalogue} onPoints={onPoints} selectedPlaceId={selectedPlace} onSelect={onPlaceSelection} onFocus={onPlaceFocus} />}
  </section>;
}
