import { lazy, RefObject, Suspense, useEffect, useState } from "react";
import type { OpenAreaSite } from "./mapAreaRecords";
import { installMapBridge, mapBridgeChannel, MapMarkerInspector } from "./mapMarkers";
import { jsonRequestCache } from "./requestCache";
import { useUiLocale } from "./uiLocale";

type Region = { id: string; title: string; type: string; url?: string; rank: number; selectable?: boolean };
type DocumentedRegion = Region & { url: string };
const documented = (area: Region | null | undefined): area is DocumentedRegion =>
  Boolean(area?.url && area.selectable !== false);
type Totals = { groupCount: number; mappedOrganCount: number; siteExpansionAvailable?: boolean };
type SiteExpansion = { projectUrl: string; id: string; state: "loading" | "visible" | "error" | "hidden" };
const emptyCounts: Record<string, Totals> = {};
const MapAreaRecords = lazy(() => import("./mapAreaRecords"));

export default function MapRegions({ frameRef, projectUrl, openSite, closeSite }: {
  frameRef: RefObject<HTMLIFrameElement | null>;
  projectUrl: string;
  openSite: OpenAreaSite;
  closeSite: () => void;
}) {
  const { t, locale, formatNumber } = useUiLocale();
  const [areas, setAreas] = useState<Region[]>([]);
  const [hovered, setHovered] = useState<Region | null>(null);
  const [selected, setSelected] = useState<DocumentedRegion | null>(null);
  const [records, setRecords] = useState<{ projectUrl: string; id: string; request: number; snapshot?: string }>();
  const [expansion, setExpansion] = useState<SiteExpansion>();
  const [countScope, setCountScope] = useState<{ projectUrl: string; counts: Record<string, Totals>; failed?: string }>();
  const counts = countScope?.projectUrl === projectUrl ? countScope.counts : emptyCounts;
  const failed = countScope?.projectUrl === projectUrl ? countScope.failed : undefined;
  const expansionState = expansion?.projectUrl === projectUrl && expansion?.id === selected?.id ? expansion.state : undefined;
  const active = selected ?? hovered;
  const activeId = documented(active) ? active.id : undefined;
  const origin = window.location.origin;
  const send = (event: string, fields?: object) => {
    frameRef.current?.contentWindow?.postMessage({ type: mapBridgeChannel, event, projectUrl, ...fields }, origin);
  };

  useEffect(() => {
    const frame = frameRef.current;
    if (!frame) return;
    const receive = (event: MessageEvent) => {
      if (event.origin !== origin || event.source !== frame.contentWindow || event.data?.type !== mapBridgeChannel) return;
      const message = event.data;
      if (message.event === "available" && Array.isArray(message.areas)) {
        setAreas(message.areas);
      } else if (message.event === "hover") {
        setHovered(message.area);
      } else if (message.event === "sites" && typeof message.id === "string" && typeof message.projectUrl === "string"
          && ["loading", "visible", "error", "hidden"].includes(message.state)) {
        setExpansion({ projectUrl: message.projectUrl, id: message.id, state: message.state });
      } else if (message.event === "select" && documented(message.area)) {
        setHovered(null);
        setRecords(value => value?.id === message.area.id ? value : undefined);
        setSelected(message.area);
      } else if (message.event === "browse-records" && message.projectUrl === projectUrl && documented(message.area)) {
        closeSite();
        setSelected(message.area);
        setRecords(value => ({ projectUrl, id: message.area.id, request: (value?.request ?? 0) + 1, snapshot: message.snapshot }));
      } else if (message.event === "selection-cleared") {
        setRecords(undefined);
        setHovered(null);
        setSelected(null);
      }
    };
    window.addEventListener("message", receive);
    const remove = installMapBridge(frame);
    frame.contentWindow?.postMessage({ type: mapBridgeChannel, event: "request-state" }, origin);
    return () => {
      window.removeEventListener("message", receive);
      remove?.();
    };
  }, [frameRef, origin, projectUrl, closeSite]);

  useEffect(() => {
    if (!activeId || counts[activeId] || activeId === failed) return;
    const project = new URL(projectUrl);
    project.searchParams.delete("markers");
    project.searchParams.delete("basemap");
    const path = `/api/map/areas/${encodeURIComponent(activeId)}/summary.json?${project.searchParams}`;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      try {
        const result = await jsonRequestCache.get<Totals>(path, { signal: controller.signal, credentials: "same-origin" });
        if (controller.signal.aborted) return;
        setCountScope((value) => ({
          projectUrl,
          counts: {
            ...Object.fromEntries(Object.entries(value?.projectUrl === projectUrl ? value.counts : {}).slice(-95)),
            [activeId]: result,
          },
          failed: value?.projectUrl === projectUrl && value.failed !== activeId ? value.failed : undefined,
        }));
        send("count", { id: activeId, count: Intl.NumberFormat(locale, { notation: "compact", maximumFractionDigits: 1 }).format(result.groupCount),
          siteCount: result.groupCount, canShowSites: result.siteExpansionAvailable === true });
      } catch {
        if (!controller.signal.aborted) setCountScope((value) => ({
          projectUrl, counts: value?.projectUrl === projectUrl ? value.counts : {}, failed: activeId,
        }));
      }
    }, selected ? 0 : 140);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [activeId, counts, failed, selected, locale, origin, projectUrl]);

  const stats = selected && counts[selected.id];
  const preview = hovered && counts[hovered.id];
  const siteCount = (count: number) => t("map.region.sites", "{count} mapped sites", "{count} kartierte Standorte", { count: formatNumber(count) });
  const available = areas.filter(documented).sort((left, right) => left.title.localeCompare(right.title, locale));
  return <>
    <div className="map-region-bar">
      {available.length > 0 && (
        <select
          value=""
          aria-label={t("map.region.select", "Select an area in this view", "Gebiet in dieser Ansicht auswählen")}
          onChange={(event) => {
            if (event.target.value) send("choose", { id: event.target.value });
          }}
        >
          <option value="" disabled>{t("map.region.placeholder", "Select an area", "Gebiet auswählen")}</option>
          {available.map((area) => <option key={area.id} value={area.id}>{area.title}</option>)}
        </select>
      )}
      {selected ? (
        <div className="map-region-selection" aria-live="polite">
          <a href={selected.url}>{selected.title}</a>
          {stats ? <>
            <span>{siteCount(stats.groupCount)}</span>
            <span>{t("map.region.organs", "{count} organ records", "{count} Orgeldatensätze", { count: formatNumber(stats.mappedOrganCount) })}</span>
            {stats.siteExpansionAvailable ? <>
              <button type="button" className="map-marker-step" aria-disabled={expansionState === "loading"} onClick={() => {
                if (expansionState !== "loading") send(expansionState === "visible" ? "hide-sites" : "show-sites", { id: selected.id });
              }}>{expansionState === "visible" ? t("map.region.hideSites", "Show area count", "Gebietsübersicht anzeigen")
                : expansionState === "loading" ? t("map.region.loadingSites", "Loading mapped sites…", "Kartierte Standorte werden geladen …")
                : t("map.region.showSites", "Show mapped sites", "Kartierte Standorte anzeigen")}</button>
              {expansionState === "error" && <small>{t("map.region.sitesUnavailable", "Mapped sites could not be loaded.", "Kartierte Standorte konnten nicht geladen werden.")}</small>}
            </> : <button className="map-marker-step" type="button" onClick={() => send("show-sites", { id: selected.id })}>
              {t("map.region.browseRecords", "Browse area records", "Orgeln im Gebiet anzeigen")}
            </button>}
          </> : <span>{selected.id === failed
            ? t("map.region.unavailable", "Counts unavailable", "Anzahlen nicht verfügbar")
            : t("map.region.loading", "Loading counts…", "Anzahlen werden geladen …")}</span>}
          <button type="button" aria-label={t("map.region.clear", "Clear area selection", "Gebietsauswahl aufheben")} onClick={() => {
            send("clear");
            setRecords(undefined);
            setHovered(null);
            setSelected(null);
          }}>×</button>
        </div>
      ) : hovered ? <small>{[hovered.title, documented(hovered)
        ? preview && siteCount(preview.groupCount)
        : t("map.region.boundaryOnly", "Boundary only", "Nur Gebietsgrenze")].filter(Boolean).join(" · ")}</small>
        : areas.length > 0 && <small className="map-region-hint">{available.length > 0
          ? t("map.region.hint", "Select an area to zoom. Select its count to see sites or browse records.", "Wählen Sie ein Gebiet, um es zu vergrößern. Die Zahl führt zu den Standorten oder Orgeleinträgen.")
          : t("map.region.hoverHint", "Hover to highlight a boundary.", "Für die Umrisse über ein Gebiet fahren.")}</small>}
      <MapMarkerInspector frameRef={frameRef} />
      {(areas.length > 0 || selected) && <a className="map-region-credits" href="/basemap/assets-v2/region-boundaries-v1.txt" target="_blank" rel="noreferrer">
        {t("map.region.credits", "Boundary credits", "Quellen der Gebietsgrenzen")}
      </a>}
    </div>
    {selected && records?.id === selected.id && records.projectUrl === projectUrl &&
      <Suspense fallback={<p role="status">{t("map.browse.loading", "Loading mapped records…", "Kartierte Datensätze werden geladen…")}</p>}>
        <MapAreaRecords key={records.request} area={selected} projectUrl={projectUrl}
          snapshot={records.snapshot} openSite={openSite} close={() => {
            setRecords(undefined);
            closeSite();
            frameRef.current?.focus({ preventScroll: true });
            frameRef.current?.scrollIntoView({ block: "center" });
          }} />
      </Suspense>}
  </>;
}
