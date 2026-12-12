import { useUiLocale, type UiText } from "./uiLocale";

// Saved links with these location filters refer to the original six records.
export function venueFilterLabel(value: string, t: UiText) {
  if (value === "venue_report") return t("venue.with", "Original six reported records", "Sechs ursprünglich belegte Einträge");
  if (value === "without_venue_report") return t("venue.without", "Exclude original six records", "Ohne die sechs ursprünglichen Einträge");
  return "";
}

export function VenueFilterOptions({ value }: { value?: string }) {
  const { t } = useUiLocale();
  const label = venueFilterLabel(value || "", t);
  return label ? <optgroup label={t("venue.filter", "Earlier selection", "Frühere Auswahl")}>
    <option value={value}>{label}</option>
  </optgroup> : null;
}

type ReportKind = "destruction" | "loss" | "partial_loss" | "relocation" | "replacement" | "dismantling" | "restoration" | "reconstruction";
type HistoricalReport = {
  id: string;
  kind: ReportKind;
  year: number | null;
  endYear?: number;
  scope: "instrument" | "component" | "predecessor";
  publisher: string;
  url: string;
  note: { en: string; de: string };
  eventId?: string;
  contextEventIds?: string[];
  relatedOrganId?: string;
  verifiedOn?: string;
};

export type VenueEvidence = Pick<HistoricalReport, "kind" | "year" | "url"> & {
  basis: "external_reference";
  reports?: HistoricalReport[];
};

export function historicalStatusLabel(value: string, t: UiText) {
  switch (value) {
    case "reported": return t("venue.reported", "With verified reports", "Mit geprüften Belegen");
    case "unreported": return t("venue.unreported", "No verified report", "Ohne geprüften Beleg");
    case "destruction": return t("venue.loss.fire", "Destruction reported", "Zerstörung belegt");
    case "loss": return t("venue.loss", "Loss reported", "Verlust belegt");
    case "partial_loss": return t("venue.partial", "Partial loss reported", "Teilverlust belegt");
    case "relocation": return t("venue.move", "Relocation reported", "Versetzung belegt");
    case "replacement": return t("venue.replace", "Replacement reported", "Ersatz belegt");
    case "dismantling": return t("venue.removal", "Dismantling reported", "Abbau belegt");
    case "restoration": return t("venue.restoration", "Restoration reported", "Restaurierung belegt");
    case "reconstruction": return t("venue.reconstruction", "Reconstruction reported", "Rekonstruktion belegt");
    default: return "";
  }
}

export function HistoricalStatusFilter({ value, counts, onChange }: {
  value?: string;
  counts?: { state: string; count: number }[];
  onChange: (value: string) => void;
}) {
  const { t, formatNumber } = useUiLocale();
  const option = (key: string) => {
    const count = counts?.find(item => item.state === key)?.count;
    return <option key={key} value={key}>{historicalStatusLabel(key, t)}{count != null && " (" + formatNumber(count) + ")"}</option>;
  };
  return <label>
    {t("venue.status", "Historical status", "Instrumentengeschichte")}
    <select value={value || ""} onChange={event => onChange(event.target.value)}>
      <option value="">{t("venue.any", "All records", "Alle Einträge")}</option>
      <optgroup label={t("venue.coverage", "Selected external sources", "Ausgewählte externe Quellen")}>
        {option("reported")}{option("unreported")}
      </optgroup>
      <optgroup label={t("venue.kind", "Documented changes", "Belegte Veränderungen")}>
        {["destruction", "loss", "partial_loss", "relocation", "replacement", "dismantling", "restoration", "reconstruction"].map(option)}
      </optgroup>
    </select>
  </label>;
}

export function HistoricalStatusNote() {
  const { t } = useUiLocale();
  return <small className="historical-status-note">{t("venue.coverageNote",
    "These reports cover selected instruments, their parts and predecessors. A missing report tells us nothing about survival.",
    "Die Belege betreffen ausgewählte Orgeln, ihre Bauteile und Vorgängerinstrumente. Fehlt ein Beleg, bleibt offen, ob die Orgel erhalten ist.")}</small>;
}

function validReportUrl(url: string) {
  try {
    const source = new URL(url);
    return source.protocol === "https:" && !source.username && !source.password;
  } catch {
    return false;
  }
}

export function VenueReport({ evidence, compact = false, eventId }: {
  evidence?: VenueEvidence;
  compact?: boolean;
  eventId?: string;
}) {
  const { t, locale, intlLocale } = useUiLocale();
  if (!evidence || evidence.basis !== "external_reference") return null;
  const external = t("venue.reference", "External source", "Externe Quelle");
  // Only older responses lack a reports array. Never replace a scoped report
  // with an unqualified whole-instrument statement.
  if (!evidence.reports) {
    const label = historicalStatusLabel(evidence.kind, t);
    if (eventId !== undefined || !label || !validReportUrl(evidence.url)) return null;
    return <small className="organ-location-qualifier">
      <strong>{label}{evidence.year ? " · " + evidence.year : ""}</strong>{" "}
      {!compact && t("venue.scope", "The marker shows the documented site. The report concerns this instrument only.", "Die Markierung zeigt den dokumentierten Standort. Der Hinweis bezieht sich nur auf dieses Instrument.")}{" "}
      <a href={evidence.url} rel="noreferrer" target="_blank">{external}</a>
    </small>;
  }
  const reports = evidence.reports.filter(report => validReportUrl(report.url) && historicalStatusLabel(report.kind, t)
    && ["instrument", "component", "predecessor"].includes(report.scope)
    && (eventId === undefined || report.eventId === eventId || report.contextEventIds?.includes(eventId)))
    .sort((a, b) => (a.year ?? Infinity) - (b.year ?? Infinity));
  if (!reports.length) return null;
  const scope = {
    instrument: t("venue.instrument", "This instrument", "Dieses Instrument"),
    component: t("venue.component", "Component", "Bauteil"),
    predecessor: t("venue.predecessor", "Predecessor", "Vorgängerinstrument"),
  };
  const title = (report: HistoricalReport) => {
    const date = report.year == null ? t("venue.undated", "Year unknown", "Jahr unbekannt")
      : report.endYear && report.endYear > report.year ? report.year + "–" + report.endYear : String(report.year);
    const description = historicalStatusLabel(report.kind, t) + " · " + date;
    return compact && report.scope === "instrument" ? description : scope[report.scope] + " · " + description;
  };
  if (eventId !== undefined) return <div className="instrument-event-context" role="note">
    {reports.map(report => <div key={report.id}>
      <strong>{report.eventId === eventId
        ? t("venue.context", "External evidence", "Externer Beleg")
        : t("venue.relatedContext", "Historical context", "Historische Einordnung")} · {title(report)}</strong>
      <p>{report.note[locale]}{" "}<a href={report.url} rel="noreferrer" target="_blank">{report.publisher}</a></p>
    </div>)}
  </div>;
  if (compact) return <small className="organ-location-qualifier instrument-history-brief">
    {reports.map(report => <span key={report.id}>
      <strong>{title(report)}</strong>{" "}
      <a href={report.url} rel="noreferrer" target="_blank" aria-label={external + " · " + report.publisher + " · " + title(report)}>{external}</a>
    </span>)}
  </small>;
  return <div className="organ-location-qualifier instrument-history" role="note">
    <strong>{t("venue.heading", "Historical status from external sources", "Instrumentengeschichte nach externen Quellen")}</strong>
    <ol>{reports.map(report => <li key={report.id}>
      <strong>{title(report)}</strong>
      <p>{report.note[locale]}</p>
      <div className="instrument-history-links">
        <a href={report.url} rel="noreferrer" target="_blank">{report.publisher}</a>
        {report.verifiedOn && <span>{t("venue.checked", "Source checked", "Quelle geprüft am")}{" "}
          <time dateTime={report.verifiedOn}>{new Date(report.verifiedOn).toLocaleDateString(intlLocale, { dateStyle: "medium", timeZone: "UTC" })}</time></span>}
        {report.eventId && <a href={"/events/" + encodeURIComponent(report.eventId)}>{t("venue.event", "Event record", "Ereigniseintrag")}</a>}
        {report.contextEventIds?.map((id, index, ids) => <a key={id} href={"/events/" + encodeURIComponent(id)}>
          {t("venue.relatedEvent", "Related event", "Zugehöriges Ereignis")}{ids.length > 1 ? " " + (index + 1) : ""}</a>)}
        {report.relatedOrganId && <a href={"/organs/" + encodeURIComponent(report.relatedOrganId.replace(/^MDVS:ENTY:/, "")) + "?tab=history"}>
          {t("venue.related", "Related instrument", "Zugehöriges Instrument")}</a>}
      </div>
    </li>)}</ol>
    <p>{t("venue.limit", "A mapped site identifies a documented location. These reports alone do not establish the instrument’s present condition or whereabouts.",
      "Die Karte zeigt einen dokumentierten Standort. Aus diesen Belegen allein lassen sich der heutige Zustand und der Verbleib der Orgel nicht ableiten.")}</p>
  </div>;
}
