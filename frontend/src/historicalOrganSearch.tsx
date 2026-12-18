import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, MapPin } from "lucide-react";
import { HistoricalStatusFilter, HistoricalStatusNote, VenueReport, type VenueEvidence } from "./VenueReport";
import { UpdatingContent } from "./LoadingContent";
import { historicalDateLabel, historicalSourceUrl, type HistoricalSlice, type HistoricalUnit } from "./historicalMapState";
import { useRecord } from "./usePublicRecord";
import { useUiLocale } from "./uiLocale";
import "./historicalOrganSearch.css";

type EvidenceMode = "current" | "activity";
type Observation = {
  coordinates?: [number, number]; title?: string; precision?: string;
  sourceUrl?: string; placeUrl?: string; eventId?: string; eventUrl?: string; date?: string; role?: string;
};
type OrganRecord = {
  venueReport?: VenueEvidence;
  id: string; title: string; url: string; observations: Observation[]; evidenceCount: number;
};
type OrganPage = {
  items: OrganRecord[]; total: number; offset: number; limit: number;
  coverage?: { uncertainOrganCount?: number; uncertainEventCount?: number; matchingEventCount?: number };
  selection?: { activityPeriod?: { start: string; end: string } };
  dataset?: { versionDoi?: string };
  citation?: string; exportUrl?: string; jsonExportUrl?: string; pod?: string; selectionSha256?: string;
};

export type HistoricalOrganLocation = { label: string; position: [number, number]; mode: EvidenceMode };
type PanelContext = {
  unit: HistoricalUnit; region: string; slice: HistoricalSlice; pod?: string; canLocate: boolean;
  locate: (point: HistoricalOrganLocation, trigger: HTMLButtonElement) => void; clearLocation: (mode: EvidenceMode) => void;
};

const endpoint = "/api/map/historical-organ-records";
const isoCountries = (
  "AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ " +
  "CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR " +
  "GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP " +
  "KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS " +
  "MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS " +
  "RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW " +
  "TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW").split(" ");

function historicRecordHref(value: string) {
  return /^\/(?:places|areas|organs)(?:[/?#]|$)/.test(value) && !value.includes("\\") ? value : undefined;
}

function isPosition(value: Observation["coordinates"]): value is [number, number] {
  return Array.isArray(value) && value.length === 2 && value.every(Number.isFinite)
    && Math.abs(value[0]) <= 180 && Math.abs(value[1]) <= 85.052;
}

function observationRole(value: string | undefined, locale: string) {
  const labels: Record<string, [string, string]> = {
    origin: ["Origin", "Ausgangsort"], destination: ["Destination", "Zielort"],
    venue: ["Venue", "Ort der Tätigkeit"], current: ["Recorded site", "Dokumentierter Standort"],
  };
  return value ? labels[value]?.[locale === "de" ? 1 : 0] ?? value : undefined;
}

function OrganEvidence({ record, mode, canLocate, locate }: {
  record: OrganRecord; mode: EvidenceMode; canLocate: boolean; locate: PanelContext["locate"];
}) {
  const { t, locale, formatNumber } = useUiLocale();
  const href = historicRecordHref(record.url);
  return <li>
    <strong>{href ? <a href={href}>{record.title}</a> : record.title}</strong>
    <VenueReport compact evidence={record.venueReport} />
    {record.observations?.length > 0 && <details>
      <summary>{t("historical.organs.evidenceCount", "{count, plural, one {# location observation} other {# location observations}}",
        "{count, plural, one {# Standortbeleg} other {# Standortbelege}}", { count: record.evidenceCount ?? record.observations.length })}</summary>
      <ul className="historical-organ-observations">{record.observations.map((observation, index) => {
        const label = observation.title ?? record.title;
        const place = observation.placeUrl ? historicRecordHref(observation.placeUrl) : undefined;
        const source = historicalSourceUrl(observation.sourceUrl);
        const event = observation.eventUrl && /^\/events\/[\w%:~.-]+$/.test(observation.eventUrl) ? observation.eventUrl : undefined;
        const role = observationRole(observation.role, locale);
        const position = observation.coordinates;
        return <li key={`${observation.eventId ?? label}:${index}`}>
          <div>{place ? <a href={place}>{label}</a> : label}{role && <small>{role}</small>}
            {observation.date && <small>{observation.date}</small>}</div>
          <div className="historical-organ-links">
            {event && <a href={event}>{t("historical.organs.event", "Event record", "Ereigniseintrag")}</a>}
            {source && <a href={source}>{t("historical.organs.source", "Source evidence", "Quellenbeleg")}</a>}
            {canLocate && isPosition(position) && <button type="button" className="secondary"
              onClick={event => locate({ label, position, mode }, event.currentTarget)}>
              <MapPin size={14} aria-hidden="true" />{t("historical.organs.showLocation", "Show location on map", "Standort auf der Karte anzeigen")}
            </button>}
          </div>
        </li>;
      })}</ul>
      {record.evidenceCount > record.observations.length && <small>{t("historical.organs.limitedObservations",
        "{shown} of {total} observations shown.", "{shown} von {total} Standortbelegen angezeigt.",
        { shown: formatNumber(record.observations.length), total: formatNumber(record.evidenceCount) })}</small>}
    </details>}
  </li>;
}

function exportAddress(query: string, format: "json" | "csv", supplied?: string) {
  try {
    const url = new URL(supplied ?? endpoint, window.location.origin);
    if (url.origin !== window.location.origin || url.pathname !== endpoint) return null;
    if (!supplied) url.search = query;
    url.searchParams.set("format", format);
    if (format === "json") url.searchParams.set("download", "1");
    return url.pathname + url.search;
  } catch {
    return null;
  }
}

function OrganResults({ mode, query, offset, changeOffset, unit, slice, pod, canLocate, locate, reportTotal, visible = true }: PanelContext & {
  visible?: boolean; reportTotal?: (count: number) => void;
  mode: EvidenceMode; query: string; offset: number; changeOffset: (offset: number) => void;
}) {
  const { t, intlLocale, formatNumber } = useUiLocale();
  const [copied, setCopied] = useState<"done" | "manual" | null>(null);
  const queryPage = new URLSearchParams(query);
  queryPage.set("limit", "12");
  if (offset > 0) queryPage.set("offset", String(offset));
  const { data, error, status, retry } = useRecord<OrganPage>(`${endpoint}?${queryPage}`);
  useEffect(() => {
    if (data) reportTotal?.(data.total);
  }, [data, reportTotal]);
  const [retried, setRetried] = useState(false);
  const retryTimeout = visible && mode === "current" && status === 504 && !retried;
  useEffect(() => {
    if (!retryTimeout) return;
    // Retry a timed-out page once, only while the reader is looking at it.
    const timer = window.setTimeout(() => { setRetried(true); retry(); }, 900);
    return () => window.clearTimeout(timer);
  }, [retryTimeout, retry]);
  if (!visible) return null;
  if (error && status === 422) return <p role="status">{t("historical.organs.analysisUnavailable",
    "Choose a smaller area with a boundary at the original resolution.",
    "Wählen Sie ein kleineres Gebiet mit Grenzdaten in Originalauflösung.")}</p>;
  if (error && !retryTimeout) return <p role="alert">{t("historical.organs.failed", "Organ evidence could not be loaded.", "Orgelbelege konnten nicht geladen werden.")}{" "}
    <button type="button" className="secondary" onClick={retry}>{t("map.retry", "Try again", "Erneut versuchen")}</button></p>;
  if (!data) return <UpdatingContent label={t("historical.organs.loading", "Loading organ evidence…", "Orgelbelege werden geladen …")} />;
  const first = data.offset + 1;
  const last = data.offset + data.items.length;
  const csv = exportAddress(queryPage.toString(), "csv", data.exportUrl);
  const json = exportAddress(queryPage.toString(), "json", data.jsonExportUrl ?? data.exportUrl);
  const selectionMode = mode === "current"
    ? t("historical.organs.currentCitation", "recorded sites", "erfasste Standorte")
    : t("historical.organs.activityCitation", "dated activity locations", "datierte Tätigkeitsorte");
  const citation = data.citation ?? [
    `MODAVIS Navigator. POD ${data.pod ?? pod ?? "1.6.0"}.`,
    `${unit.name}, ${selectionMode}. ${slice.credit.name}, ${slice.credit.edition ?? slice.version}, ${historicalDateLabel(slice, intlLocale)}.`,
    data.dataset?.versionDoi && `https://doi.org/${data.dataset.versionDoi}.`,
    data.selectionSha256 && `SHA-256 ${data.selectionSha256}.`,
  ].filter(Boolean).join(" ");
  const filtered = queryPage.has("q") || queryPage.has("historical_status");
  const period = data.selection?.activityPeriod;
  return <div className="historical-organ-results">
    <p role="status">{t("historical.organs.resultCount",
      "{count, plural, =0 {No matching organ records.} one {# matching organ record} other {# matching organ records}}",
      "{count, plural, =0 {Keine passenden Orgeldatensätze.} one {# passender Orgeldatensatz} other {# passende Orgeldatensätze}}",
      { count: data.total })}
      {!filtered && mode === "activity" && data.coverage?.matchingEventCount != null && <> · {t("historical.organs.eventsCount",
        "{count, plural, one {# dated event} other {# dated events}}", "{count, plural, one {# datiertes Ereignis} other {# datierte Ereignisse}}",
        { count: data.coverage.matchingEventCount })}</>}
    </p>
    {!filtered && !!data.coverage?.uncertainOrganCount && <p className="historical-organ-note">{t("historical.organs.uncertain",
      "{count, plural, one {# record was excluded} other {# records were excluded}} because of an approximate position, a position on the boundary, or conflicting venue coordinates.",
      "{count, plural, one {# Datensatz wurde} other {# Datensätze wurden}} wegen ungefähren, auf der Grenze liegenden oder widersprüchlichen Standortkoordinaten nicht mitgezählt.",
      { count: data.coverage.uncertainOrganCount })}</p>}
    {!filtered && !!data.coverage?.uncertainEventCount && <p className="historical-organ-note">{t("historical.organs.uncertainEvents",
      "{count, plural, one {# event has uncertain location or date evidence} other {# events have uncertain location or date evidence}}.",
      "{count, plural, one {Bei # Ereignis ist der Orts- oder Datumsbeleg unsicher} other {Bei # Ereignissen ist der Orts- oder Datumsbeleg unsicher}}.",
      { count: data.coverage.uncertainEventCount })}</p>}
    {period && <p className="historical-organ-note">{t("historical.organs.activityPeriod", "Activity period", "Zeitraum der Tätigkeiten")}{" "}
      <time dateTime={period.start}>{period.start}</time>–<time dateTime={period.end}>{period.end}</time></p>}
    {data.items.length > 0 && <ul className="historical-organ-records">{data.items.map(record =>
      <OrganEvidence key={record.id} record={record} mode={mode} canLocate={canLocate} locate={locate} />)}</ul>}
    {(offset > 0 || last < data.total) && <nav className="historical-organ-links"
      aria-label={t("historical.organs.pages", "Organ evidence result pages", "Ergebnisseiten der Orgelbelege")}>
      <button type="button" className="secondary" disabled={!offset} onClick={() => changeOffset(Math.max(0, offset - data.limit))}>
        <ChevronLeft size={15} aria-hidden="true" />{t("historical.organs.previous", "Previous", "Zurück")}</button>
      <span>{formatNumber(first)}–{formatNumber(last)} / {formatNumber(data.total)}</span>
      <button type="button" className="secondary" disabled={last >= data.total} onClick={() => changeOffset(offset + data.limit)}>
        {t("historical.organs.next", "Next", "Weiter")}<ChevronRight size={15} aria-hidden="true" /></button>
    </nav>}
    <div className="historical-organ-links">
      {json && <a href={json} download>{t("historical.organs.downloadJson", "Download this page (JSON)", "Diese Seite als JSON herunterladen")}</a>}
      {csv && <a href={csv} download>{t("historical.organs.downloadCsv", "Download this page (CSV)", "Diese Seite als CSV herunterladen")}</a>}
      <button type="button" className="secondary" onClick={() => {
        void Promise.resolve().then(() => navigator.clipboard.writeText(citation)).then(() => setCopied("done"), () => setCopied("manual"));
      }}>{t("historical.organs.copyCitation", "Copy citation", "Zitierangabe kopieren")}</button>
      {copied === "done" && <span role="status">{t("historical.organs.copied", "Citation copied.", "Zitierangabe kopiert.")}</span>}
    </div>
    {copied === "manual" && <textarea readOnly value={citation} rows={2} onFocus={event => event.currentTarget.select()}
      aria-label={t("historical.organs.citation", "Citation", "Zitierangabe")} />}
  </div>;
}

function EvidencePanel({ mode, ...context }: PanelContext & { mode: EvidenceMode }) {
  const { t, intlLocale, formatNumber } = useUiLocale();
  const [open, setOpen] = useState(false);
  const [primed, setPrimed] = useState(false);
  const [total, setTotal] = useState<number>();
  const [country, setCountry] = useState("");
  const [historicalStatus, setHistoricalStatus] = useState("");
  const [offset, setOffset] = useState(0);
  const [input, setInput] = useState("");
  const [search, setSearch] = useState("");
  const results = useRef<HTMLDivElement>(null);
  const current = mode === "current";
  // Only an explicitly selected boundary mounts this panel. Let rapid
  // reselections settle, then start the same read that opening it would use.
  // Keep the keyed result mounted across toggles, including in-flight reads.
  useEffect(() => {
    if (!current || primed || open || (navigator as Navigator & { connection?: { saveData?: boolean } }).connection?.saveData) return;
    const timer = window.setTimeout(() => setPrimed(true), 150);
    return () => window.clearTimeout(timer);
  }, [current, primed, open]);
  const countries = useMemo(() => {
    if (!current || !open) return [];
    const names = new Intl.DisplayNames([intlLocale], { type: "region" });
    return isoCountries.map(code => ({ code, name: names.of(code) ?? code })).sort((a, b) => a.name.localeCompare(b.name, intlLocale));
  }, [current, open, intlLocale]);
  const { slice, region, unit, pod, clearLocation } = context;
  const cleaned = input.trim().replace(/\s+/g, " ");
  useEffect(() => {
    if (!open || cleaned === search) return;
    const timer = window.setTimeout(() => setSearch(cleaned), 250);
    return () => window.clearTimeout(timer);
  }, [open, cleaned, search]);
  const scope = new URLSearchParams({ mode, region, date: slice.id, edition: slice.version, feature: unit.id });
  if (pod) scope.set("pod", pod);
  if (current && country) scope.set("country", country);
  if (pod === "1.6.0" && historicalStatus) scope.set("historical_status", historicalStatus);
  if (search) scope.set("q", search);
  const query = scope.toString();
  const unfiltered = !country && !historicalStatus && !cleaned && !search;
  return <details className="historical-organ-evidence" onToggle={event => {
    setOpen(event.currentTarget.open);
    if (event.currentTarget.open && current) setPrimed(true);
    if (!event.currentTarget.open) clearLocation(mode);
  }}>
    <summary>{current
      ? t("historical.organs.current", "Organs at recorded sites", "Orgeln an erfassten Standorten")
      : t("historical.organs.activity", "Organs with dated activity", "Orgeln mit datierten Tätigkeiten")}
      {current && unfiltered && total != null && <span className="historical-record-count">{formatNumber(total)}</span>}
    </summary>
    {(open || primed) && <div className="historical-organ-evidence-panel">
      {current ? <>
        <p>{t("historical.organs.currentRule",
          "Recorded venue coordinates are compared with the historical polygon. This spatial comparison does not date the organ or establish historical affiliation.",
          "Erfasste Standortkoordinaten werden mit dem historischen Polygon abgeglichen. Der räumliche Vergleich datiert die Orgel nicht und belegt keine historische Zugehörigkeit.")}</p>
        <label>{t("historical.organs.country", "Present-day country", "Heutiges Land")}
          <select value={country} onChange={event => {
            setCountry(event.currentTarget.value); setOffset(0); clearLocation(mode);
          }}>
            <option value="">{t("historical.organs.allCountries", "All countries", "Alle Länder")}</option>
            {countries.map(item => <option key={item.code} value={item.code}>{item.name}</option>)}
          </select>
        </label>
      </> : <p>{t("historical.organs.activityRule",
        "The search uses documented activity sites and transfer points from {year} within that year’s boundary.",
        "Die Suche erfasst belegte Tätigkeitsorte und Stationen von Versetzungen aus dem Jahr {year} innerhalb der damaligen Grenze.",
        { year: String(slice.year) })}</p>}
      {pod === "1.6.0" && <HistoricalStatusFilter value={historicalStatus} onChange={value => {
        setHistoricalStatus(value); setOffset(0); clearLocation(mode);
      }} />}
      {pod === "1.6.0" && historicalStatus && <HistoricalStatusNote />}
      <label>{t("historical.organs.find", "Find an organ", "Orgel suchen")}
        <input type="search" maxLength={100} value={input} onChange={event => {
          setInput(event.currentTarget.value); setOffset(0); clearLocation(mode);
          if (!event.currentTarget.value.trim()) setSearch("");
        }} />
      </label>
      <div ref={results} tabIndex={-1}>
        {cleaned !== search ? <UpdatingContent label={t("historical.organs.loading", "Loading organ evidence…", "Orgelbelege werden geladen …")} />
          : <OrganResults key={`${query}:${offset}`} {...context} mode={mode} query={query} offset={offset}
            visible={open} reportTotal={current && unfiltered ? setTotal : undefined}
            changeOffset={next => { results.current?.focus(); setOffset(next); clearLocation(mode); }} />}
      </div>
    </div>}
  </details>;
}

export default function HistoricalOrganSearch(context: PanelContext) {
  return <div className="historical-organ-search">
    <EvidencePanel {...context} mode="current" />
    <EvidencePanel {...context} mode="activity" />
  </div>;
}
