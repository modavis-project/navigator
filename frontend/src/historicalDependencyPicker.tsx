import { historicalDateLabel, historicalDependencyLabel, type HistoricalDependencyFacets, type HistoricalDependencyFilter, type HistoricalSlice } from "./historicalMapState";
import { useRecord } from "./usePublicRecord";
import { useUiLocale } from "./uiLocale";
import "./historicalDependencyPicker.css";

export default function DependencyPicker({ region, slice, value, slot, choose }: {
  region: string; slice: HistoricalSlice; value: HistoricalDependencyFilter; slot: "A" | "B";
  choose: (value: HistoricalDependencyFilter) => void;
}) {
  const { t, formatNumber, locale, intlLocale } = useUiLocale();
  const options = new URLSearchParams({ version: slice.version, limit: "1" });
  const { data, error, retry } = useRecord<{ facets?: HistoricalDependencyFacets }>(
    `/api/map/historical-geography/${region}/${slice.id}/features?${options}`);
  const activePowers = new Map(data?.facets?.authorities.map(power => [power.code, power]));
  const profiles = data?.facets?.powerProfiles ?? [];
  for (const profile of profiles) {
    activePowers.set(profile.code, { ...profile, count: activePowers.get(profile.code)?.count ?? 0 });
  }
  const name = (power: { name: string; nameDe?: string }) => locale === "de" ? power.nameDe ?? power.name : power.name;
  const powers = [...activePowers.values()].sort((a, b) => name(a).localeCompare(name(b), intlLocale));
  const types = data?.facets?.statuses ?? [];
  const selectedPower = profiles.find(profile => profile.code === value.authority);
  const coverageYear = selectedPower && (selectedPower.years?.length
    ? selectedPower.years.reduce((best, year) => Math.abs(year - slice.year) < Math.abs(best - slice.year) ? year : best)
    : Math.min(Math.max(slice.year, selectedPower.firstYear), selectedPower.lastYear));
  const coverageDate = selectedPower?.snapshots?.find(snapshot => snapshot.year === coverageYear);
  const coverageLink = selectedPower && coverageYear !== slice.year && new URLSearchParams({
    mode: "historical", region, date: String(coverageYear), edition: slice.version, authority: selectedPower.code,
  });
  return <fieldset className="historical-dependency-filters">
    <legend>{t("historical.dependencies.heading", "Territory filters · {slot}", "Gebietsfilter · {slot}", { slot })}</legend>
    <label>{t("historical.dependencies.power", "Administering power", "Verwaltende Macht")}
      <select value={value.authority ?? ""} onChange={event => choose({ ...value, authority: event.currentTarget.value || undefined })}>
        <option value="">{t("historical.dependencies.allPowers", "All administering powers", "Alle verwaltenden Mächte")}</option>
        {value.authority && !powers.some(power => power.code === value.authority) && <option value={value.authority}>{value.authority}</option>}
        {powers.map(power => <option key={power.code} value={power.code}>
          {name(power)} ({formatNumber(power.count)})</option>)}
      </select>
    </label>
    {coverageLink && <p role="status">{t("historical.dependencies.noPowerCoverage",
      "No territories for {power} in this snapshot.", "Für {power} sind in diesem Grenzstand keine Gebiete erfasst.",
      { power: name(selectedPower) })}{" "}
      <a href={`/map?${coverageLink}`}>{t("historical.dependencies.openCoverage",
        "Open {year} in a separate map view", "{year} in einer eigenen Kartenansicht öffnen", {
          year: coverageDate ? historicalDateLabel({ ...coverageDate, precision: "day" }, intlLocale) : String(coverageYear),
        })}</a></p>}
    <label>{t("historical.dependencies.type", "Dependency type", "Art des abhängigen Gebiets")}
      <select value={value.status ?? ""} onChange={event => choose({ ...value, status: event.currentTarget.value || undefined })}>
        <option value="">{t("historical.dependencies.allTypes", "All dependency types", "Alle Gebietsarten")}</option>
        {value.status && !types.some(type => type.value === value.status) && <option value={value.status}>{historicalDependencyLabel(value.status, locale)}</option>}
        {types.map(type => <option key={type.value} value={type.value}>
          {(locale === "de" ? type.labelDe : type.label) ?? historicalDependencyLabel(type.value, locale)} ({formatNumber(type.count)})</option>)}
      </select>
    </label>
    {error && <p role="status">{t("historical.dependencies.unavailable", "Territory filter choices could not be loaded.", "Die Gebietsfilter konnten nicht geladen werden.")}{" "}
      <button type="button" className="secondary" onClick={retry}>{t("map.retry", "Try again", "Erneut versuchen")}</button></p>}
  </fieldset>;
}
