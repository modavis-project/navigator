import { historicalSourceUrl, type HistoricalCredit, type HistoricalUnit } from "./historicalMapState";
import { useUiLocale } from "./uiLocale";

export default function HistoricalSupplementEvidence({ unit, credit, showBoundary }: {
  unit: HistoricalUnit; credit: HistoricalCredit; showBoundary?: () => void;
}) {
  const { t, locale } = useUiLocale();
  const source = historicalSourceUrl(credit.url);
  const license = historicalSourceUrl(credit.licenseUrl);
  const sources = historicalSourceUrl(credit.sourcesUrl);
  const dates = historicalSourceUrl(unit.dateSourceUrl);
  const note = locale === "de" ? unit.boundaryNoteDe ?? unit.boundaryNote : unit.boundaryNote;
  const geometryDates = [...new Set([unit.geometryValidFrom, unit.geometryValidTo].filter(Boolean))];
  return <>
    <p>{t("historical.supplement.boundarySource", "Boundary source", "Grenzquelle")} · {source ? <a href={source}>{credit.name}</a> : credit.name}
      {credit.edition && <> · {credit.edition}</>}
      {credit.license && <> · {license ? <a href={license}>{credit.license}</a> : credit.license}</>}
      {sources && sources !== source && <> · <a href={sources}>{t("map.historical.sources", "Data sources", "Datenquellen")}</a></>}
      {dates && dates !== source && dates !== sources && <> · <a href={dates}>
        {t("historical.supplement.administrationDates", "Administration dates", "Datierung der Verwaltung")}</a></>}
    </p>
    {geometryDates.length > 0 && <p>{t("historical.supplement.geometryDate", "Boundary shown for", "Dargestellter Grenzstand")} ·
      {" "}{geometryDates.map((date, index) => <span key={date}>{index > 0 && "–"}<time dateTime={date}>{date}</time></span>)}</p>}
    {note && <p>{note}</p>}
    {unit.sourceSha256 && <details>
      <summary>{t("historical.supplement.checksum", "Source checksum", "Prüfsumme der Quelle")}</summary>
      <p className="historical-era-scope">SHA-256 · <code className="source-checksum">{unit.sourceSha256}</code></p>
    </details>}
    {unit.analysisAvailable === false && <p>{t("historical.supplement.mapOnly",
      "The historical outline is available for viewing. Organ count analysis requires a verified polygon.",
      "Die historische Grenzlinie kann angezeigt werden. Für die Orgelzählung ist ein geprüftes Polygon erforderlich.")}</p>}
    {showBoundary && <button type="button" className="secondary" onClick={showBoundary}>
      {t("historical.supplement.showBoundary", "Show boundary on map", "Grenze auf der Karte anzeigen")}
    </button>}
  </>;
}
