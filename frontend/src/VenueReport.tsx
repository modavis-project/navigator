import { useUiLocale, type UiText } from "./uiLocale";

export function venueFilterLabel(value: string, t: UiText) {
  if (value === "venue_report") return t("venue.with", "Reported loss, replacement or move", "Verlust, Ersatz oder Standortwechsel belegt");
  if (value === "without_venue_report") return t("venue.without", "Exclude records with these reports", "Einträge mit diesen Hinweisen ausblenden");
  return "";
}

export function VenueFilterOptions() {
  const { t } = useUiLocale();
  return <optgroup label={t("venue.filter", "External reports · partial coverage", "Externe Hinweise · unvollständige Abdeckung")}>
    {["venue_report", "without_venue_report"].map(key =>
      <option key={key} value={key}>{venueFilterLabel(key, t)}</option>)}
  </optgroup>;
}

export type VenueEvidence = {
  basis: "external_reference";
  kind: "loss" | "destruction" | "relocation" | "replacement" | "dismantling";
  year: number | null;
  url: string;
};

export function VenueReport({ evidence, compact = false }: { evidence?: VenueEvidence; compact?: boolean }) {
  const { t } = useUiLocale();
  if (!evidence || evidence.basis !== "external_reference" || !/^https:\/\//.test(evidence.url)) return null;
  const labels = {
    destruction: t("venue.loss.fire", "Destruction reported", "Zerstörung belegt"),
    loss: t("venue.loss", "Loss reported", "Verlust belegt"),
    relocation: t("venue.move", "Relocation reported", "Versetzung belegt"),
    replacement: t("venue.replace", "Replacement reported", "Nachfolgeinstrument belegt"),
    dismantling: t("venue.removal", "Dismantling reported", "Abbau belegt"),
  };
  if (!Object.prototype.hasOwnProperty.call(labels, evidence.kind)) return null;
  const label = labels[evidence.kind];
  return <small className="organ-location-qualifier">
    <strong>{label}{evidence.year ? " · " + evidence.year : ""}</strong>{" "}
    {!compact && t("venue.scope", "The marker shows the documented site. The report concerns this instrument only.", "Die Markierung zeigt den dokumentierten Standort. Der Hinweis bezieht sich nur auf dieses Instrument.")}{" "}
    <a href={evidence.url} rel="noreferrer" target="_blank">{t("venue.reference", "External source", "Externe Quelle")}</a>
  </small>;
}
