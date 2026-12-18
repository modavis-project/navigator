import { useState } from "react";
import { historicalDateLabel, historicalDependencyLabel, historicalSourceUrl, type HistoricalDependencyFilter,
  type HistoricalRegion, type HistoricalSlice, type HistoricalSlot, type HistoricalUnit } from "./historicalMapState";
import { useRecord } from "./usePublicRecord";
import { useUiLocale } from "./uiLocale";
import "./historicalFeatureInspector.css";

type Feature = Omit<HistoricalUnit, "sliceId"> & { geometryType: string };
type FeatureSearch = { items: Feature[]; total: number; coverage: Record<string, number>; offset: number; limit: number };

export default function HistoricalFeatureList({ region, slice, slot, selected, dependency, onSelect }: {
  region: HistoricalRegion;
  slice: HistoricalSlice;
  slot: HistoricalSlot;
  selected?: string;
  dependency?: HistoricalDependencyFilter;
  onSelect: (unit: HistoricalUnit) => void;
}) {
  const { t, intlLocale, locale, formatNumber } = useUiLocale();
  const [query, setQuery] = useState("");
  const [offset, setOffset] = useState(0);
  const options = new URLSearchParams({ version: slice.version, q: query, offset: String(offset) });
  if (dependency?.authority) options.set("authority", dependency.authority);
  if (dependency?.status) options.set("status", dependency.status);
  const path = `/api/map/historical-geography/${region.id}/${slice.id}/features?${options}`;
  const { data, error, retry } = useRecord<FeatureSearch>(path);
  const source = historicalSourceUrl(slice.credit.url);
  const filteredTerritories = dependency && (dependency.authority || dependency.status || query.trim());
  const title = locale === "de" ? region.titleDe ?? region.title : region.title;
  const levels: Record<string, [string, string]> = {
    state: ["States and dependencies", "Staaten und abhängige Gebiete"],
    country: ["Countries", "Länder"],
    region: ["Regional units", "Regionale Gebiete"],
    district: ["Districts", "Bezirke"],
    county: ["Counties", "Kreise"],
    jurisdiction: ["Jurisdictions", "Verwaltungsgebiete"],
    dependency: ["Dependent territories", "Abhängige Gebiete"],
    unspecified: ["Source units", "Gebiete der Quelle"],
  };
  return <section className="historical-feature-panel" aria-label={`${title} · ${historicalDateLabel(slice, intlLocale)}`}>
    <h3>{slot === "first" ? "A" : "B"} · {title} · {historicalDateLabel(slice, intlLocale)}</h3>
    <p>{source ? <a href={source}>{slice.credit.name}</a> : slice.credit.name} · {slice.credit.license}</p>
    {data && <ul className="historical-feature-counts">{filteredTerritories
      ? <li role="status">{data.total === 1
        ? t("historical.dependencies.oneMatch", "1 matching territory", "1 passendes Gebiet")
        : t("historical.dependencies.matches", "{count} matching territories", "{count} passende Gebiete",
          { count: formatNumber(data.total) })}</li>
      : Object.entries(data.coverage).map(([level, count]) =>
        <li key={level}>{formatNumber(count)} {levels[level]?.[locale === "de" ? 1 : 0] ?? level}</li>)}</ul>}
    <label className="historical-feature-search">
      {slot === "first" ? t("historical.features.findA", "Find a feature in A", "Gebiet in A suchen") :
        t("historical.features.findB", "Find a feature in B", "Gebiet in B suchen")}
      <input type="search" value={query} maxLength={100} onChange={event => {
        setQuery(event.target.value);
        setOffset(0);
      }} />
    </label>
    {error ? <p role="alert">{t("historical.features.failed", "Feature evidence could not be loaded.", "Die Gebietsbelege konnten nicht geladen werden.")} {" "}
      <button type="button" className="secondary" onClick={retry}>{t("map.retry", "Try again", "Erneut versuchen")}</button></p>
      : !data ? <p role="status">{t("historical.features.loading", "Loading features…", "Gebiete werden geladen …")}</p>
      : data.items.length ? <ul className="historical-feature-results">{data.items.map(item =>
        <li key={item.id}><button type="button" className="secondary" aria-pressed={selected === item.id}
          onClick={() => onSelect({ ...item, sliceId: slice.id, sliceVersion: slice.version, slot })}>
          <strong>{item.name}</strong>
          {dependency && item.authorityName && <small>{item.authorityName}</small>}
          {dependency && item.sourceStatus && <small>{historicalDependencyLabel(item.sourceStatus, locale)}</small>}
          {item.parentName && <small>{item.parentName}</small>}
          {item.sourceCode && <small>{item.sourceCode}</small>}
        </button></li>)}</ul>
      : <p role="status">{t("historical.features.empty", "No matching features in this edition.", "Diese Ausgabe enthält keine passenden Gebiete.")}</p>}
    {data && data.total > data.limit && <div className="historical-feature-pages">
      <button type="button" className="secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - data.limit))}>
        {t("historical.features.previous", "Previous features", "Vorherige Gebiete")}</button>
      <span>{formatNumber(offset + 1)}–{formatNumber(Math.min(offset + data.limit, data.total))} / {formatNumber(data.total)}</span>
      <button type="button" className="secondary" disabled={offset + data.limit >= data.total} onClick={() => setOffset(offset + data.limit)}>
        {t("historical.features.next", "Next features", "Nächste Gebiete")}</button>
    </div>}
  </section>;
}
