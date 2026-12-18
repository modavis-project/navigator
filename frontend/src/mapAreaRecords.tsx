import { useId, useLayoutEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, MapPin, Search } from "lucide-react";
import { LoadingContent } from "./LoadingContent";
import { VenueReport, type VenueEvidence } from "./VenueReport";
import { mapPositionKind, mapPositionTitle } from "./mapPositionPresentation";
import { useRecord } from "./usePublicRecord";
import { useUiLocale } from "./uiLocale";
import "./mapAreaRecords.css";

type Site = { id: string; approximate: boolean; precision?: string | null; longitude?: number; latitude?: number };
type RecordPage = {
  items: Array<{ id: string; title: string; url: string; site: Site; venueReport?: VenueEvidence }>;
  next: string | null;
  total: number | null;
};
export type OpenAreaSite = (site: Site, center: [number, number], areaId: string, opener: HTMLButtonElement) => void;

const limit = 12;
const mapFilters = ["precision", "q", "builder", "source", "location_state", "historical_status", "history_sha256",
  "conflict_scope", "specification_state", "event_type", "virtual_instrument", "temperament", "temperament_scope"];

export function areaRecordsPath(projectUrl: string, area: string, query: string, after?: string, snapshot?: string) {
  const project = new URL(projectUrl);
  const params = new URLSearchParams({ area, limit: String(limit) });
  for (const key of mapFilters) {
    const value = project.searchParams.get(key);
    if (value) params.set(key, value);
  }
  if (snapshot) params.set("snapshot", snapshot);
  if (query) params.set("record_q", query);
  if (after) params.set("after", after);
  return "/api/map/records.json?" + params;
}

export function sitePosition({ latitude, longitude }: Site): [number, number] | undefined {
  if (typeof latitude === "number" && typeof longitude === "number" && Math.abs(latitude) <= 85.052 && Math.abs(longitude) <= 180) {
    return [longitude, latitude];
  }
}

function Results({ path, index, areaId, openSite, changePage }: {
  path: string; index: number; areaId: string; openSite: OpenAreaSite; changePage: (cursor?: string) => void;
}) {
  const { t, formatNumber } = useUiLocale();
  const { data, error, retry } = useRecord<RecordPage>(path);
  if (error) return <p role="alert">{t("map.browse.failed", "Mapped records could not be loaded.", "Kartierte Datensätze konnten nicht geladen werden.")}{" "}
    <button className="secondary" type="button" onClick={retry}>{t("map.retry", "Try again", "Erneut versuchen")}</button>
  </p>;
  if (!data) return <LoadingContent kind="rows" count={3} label={t("map.browse.loading", "Loading mapped records…", "Kartierte Datensätze werden geladen…")} />;
  const { items, total, next } = data;
  const start = index * limit + 1;
  const end = start + items.length - 1;
  const count = total ?? (next ? null : end);
  return <>
    {items.length ? <ul className="map-browse-records">{items.map(record => {
      const { site } = record;
      const center = sitePosition(site);
      return <li key={record.id}>
        <a href={record.url}>{record.title}</a>
        <VenueReport compact evidence={record.venueReport} />
        <div>
          <small>{mapPositionTitle(t, mapPositionKind(site.approximate, site.precision), null)}</small>
          {center && <button className="secondary" type="button" onClick={event => openSite(site, center, areaId, event.currentTarget)}>
            <MapPin size={15} aria-hidden="true" />{t("map.browse.openSite", "Open map site", "Kartenstandort öffnen")}
            <span className="sr-only"> · {record.title}</span>
          </button>}
        </div>
      </li>;
    })}</ul> : <p role="status">{t("map.browse.empty", "No mapped records match this selection.", "Für diese Auswahl gibt es keine kartierten Datensätze.")}</p>}
    {(index > 0 || next) ? <nav className="map-browse-pagination" aria-label={t("map.browse.pages", "Mapped record pages", "Seiten kartierter Datensätze")}>
      <button type="button" className="secondary" disabled={!index} onClick={() => changePage()}>
        <ChevronLeft size={16} aria-hidden="true" />{t("map.browse.previous", "Previous", "Zurück")}
      </button>
      {items.length > 0 && <span role="status">{count == null ? formatNumber(start) + "–" + formatNumber(end)
        : t("map.browse.range", "{start}–{end} of {total}", "{start}–{end} von {total}",
          { start: formatNumber(start), end: formatNumber(end), total: formatNumber(count) })}</span>}
      <button type="button" className="secondary" disabled={!next} onClick={() => next && changePage(next)}>
        {t("map.browse.next", "Next", "Weiter")}<ChevronRight size={16} aria-hidden="true" />
      </button>
    </nav> : items.length > 0 && <p role="status">{t("map.browse.count",
      "{count, plural, one {# mapped record} other {# mapped records}}",
      "{count, plural, one {# kartierter Datensatz} other {# kartierte Datensätze}}", { count: items.length })}</p>}
  </>;
}

export default function MapAreaRecords({ area, projectUrl, snapshot, openSite, close }: {
  area: { id: string; title: string; url: string }; projectUrl: string; snapshot?: string;
  openSite: OpenAreaSite; close: () => void;
}) {
  const { t } = useUiLocale();
  const heading = useRef<HTMLHeadingElement>(null);
  const titleId = useId();
  const allRecords = /^\/areas\/[\w%:~-]+$/.test(area.url) ? area.url + "#area-organs" : undefined;
  const [input, setInput] = useState("");
  const [query, setQuery] = useState("");
  const [cursors, setCursors] = useState<string[]>([]);
  const path = areaRecordsPath(projectUrl, area.id, query, cursors[cursors.length - 1], snapshot);
  useLayoutEffect(() => {
    const reveal = () => {
      heading.current?.focus({ preventScroll: true });
      heading.current?.scrollIntoView({ block: "start" });
    };
    if (document.fullscreenElement instanceof HTMLIFrameElement) void document.exitFullscreen().then(reveal, reveal);
    else reveal();
  }, [path]);
  const filter = (value: string) => { setInput(value); setQuery(value.trim()); setCursors([]); };
  return <section className="map-area-records" aria-labelledby={titleId}
    onKeyDown={event => {
      if (event.key === "Escape" && !(event.target instanceof HTMLInputElement && event.target.value)) close();
    }}>
    <header>
      <h3 ref={heading} id={titleId} tabIndex={-1}>{t("map.browse.title", "Mapped records in {area}", "Kartierte Orgeln in {area}", { area: area.title })}</h3>
      <button type="button" className="secondary" onClick={close}>{t("map.browse.back", "Back to map", "Zurück zur Karte")}</button>
    </header>
    <form role="search" onSubmit={event => { event.preventDefault(); filter(input); }}>
      <label>{t("map.browse.filter", "Search within these records", "In diesen Datensätzen suchen")}
        <input type="search" maxLength={100} value={input} onChange={event => setInput(event.currentTarget.value)} />
      </label>
      <button type="submit" className="secondary"><Search size={16} aria-hidden="true" />{t("map.browse.search", "Search", "Suchen")}</button>
      {query && <button type="button" className="secondary" onClick={() => filter("")}>{t("map.browse.clear", "Clear search", "Suche zurücksetzen")}</button>}
      {allRecords && <a href={allRecords}>{t("map.region.allOrgans", "All organs in this area", "Alle Orgeln in diesem Gebiet")}</a>}
    </form>
    <Results key={path} path={path} index={cursors.length} areaId={area.id} openSite={openSite}
      changePage={after => setCursors(previous => after ? [...previous, after] : previous.slice(0, -1))} />
  </section>;
}
