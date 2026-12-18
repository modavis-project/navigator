import { historicalDateLabel, historicalSourceUrl, type HistoricalSlice } from "./historicalMapState";
import { useUiLocale } from "./uiLocale";

export default function EditionCredit({ slice, secondary = false }: { slice: HistoricalSlice; secondary?: boolean }) {
  const { t, intlLocale } = useUiLocale();
  const { credit } = slice;
  const source = historicalSourceUrl(credit.url);
  const license = historicalSourceUrl(credit.licenseUrl);
  const sources = historicalSourceUrl(credit.sourcesUrl);
  return <li>
    <span className={`historical-map-swatch${secondary ? " is-secondary" : ""}${slice.precision === "approximate-year" ? " is-approximate" : ""}`} aria-hidden="true" />
    <strong>{historicalDateLabel(slice, intlLocale)}</strong>
    {slice.version.startsWith("navigator-colonial-coverage-") && <span>{t("map.historical.base", "Base source", "Grundlage")}</span>}
    {source ? <a href={source}>{credit.name}</a> : <span>{credit.name}</span>}
    {license ? <a href={license}>{credit.license}</a> : <span>{credit.license}</span>}
    {credit.edition && <span>{credit.edition}</span>}
    {sources && sources !== source && <a href={sources}>{t("map.historical.sources", "Data sources", "Datenquellen")}</a>}
    {credit.simplified && <span>{t("map.historical.simplified", "Simplified for display", "Für die Darstellung vereinfacht")}</span>}
  </li>;
}
