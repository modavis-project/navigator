import { useEffect, useMemo, useState } from "react";
import { MapPin, Search } from "lucide-react";
import { historicalDateLabel, type HistoricalSlice } from "./historicalMapState";
import { useRecord } from "./usePublicRecord";
import { useUiLocale } from "./uiLocale";
import "./historicalPlaces.css";

type PlaceLanguage = "ro" | "de" | "hu";

export type HistoricalPlacePoint = {
  id: string;
  label: string;
  coordinates: [number, number];
  role?: "modern" | "activity";
};

type HistoricalLocality = {
  id: string;
  title: string;
  url?: string;
  names: { language: PlaceLanguage; text: string; sourceUrl: string }[];
  coordinates: [number, number];
  coordinateSource: { title: string; url: string };
  jurisdictions: { year: number; title: string; titleDe: string; sourceUrl: string; url?: string; dateLabel?: string;
    precision?: HistoricalSlice["precision"] }[];
  links: { kind: "place" | "area" | "organs" | "organ" | "registry"; url: string }[];
};

type HistoricalPlacesProps = {
  region: string;
  catalogue?: string;
  year?: number;
  language?: PlaceLanguage | "present";
  selectedPlaceId?: string | null;
  onSelect?: (placeId: string | null) => void;
  onFocus?: (position: [number, number]) => void;
  onPoints?: (points: HistoricalPlacePoint[]) => void;
};

const emptyPlaces: HistoricalLocality[] = [];

function nameKey(value: string) {
  return value.toLowerCase().replace(/ß/g, "ss").normalize("NFKD")
    .replace(/\p{M}/gu, "").replace(/[^\p{L}\p{N}]+/gu, " ").trim();
}

function matchesPlace(place: HistoricalLocality, query: string) {
  return place.names.some(({ language, text }) => {
    const german = language === "de" ? text.toLowerCase().replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue") : text;
    return nameKey(text).includes(query) || nameKey(german).includes(query);
  });
}

function PlaceDetails({ place, year, onClose, onFocus }: {
  place: HistoricalLocality;
  year?: number;
  onClose: () => void;
  onFocus?: HistoricalPlacesProps["onFocus"];
}) {
  const { t, locale, intlLocale } = useUiLocale();
  const languages = {
    de: t("historical.places.german", "German", "Deutsch"),
    hu: t("historical.places.hungarian", "Hungarian", "Ungarisch"),
    ro: t("historical.places.romanian", "Romanian", "Rumänisch"),
  };
  const destinations = {
    place: t("historical.places.venue", "Catalogue venue", "Standort im Katalog"),
    area: t("historical.places.area", "Present-day area", "Heutiges Gebiet"),
    organs: t("historical.places.organs", "Find organ records", "Orgeldatensätze finden"),
    organ: t("historical.places.organ", "Catalogue organ", "Orgel im Katalog"),
    registry: t("historical.places.registry", "Church organ register", "Kirchliche Orgeldatei"),
  };
  return <section className="historical-place-details" aria-label={place.title} aria-live="polite">
    <header>
      <h3>{place.title}</h3>
      <button type="button" className="secondary" onClick={onClose}>{t("historical.places.close", "Close details", "Details schließen")}</button>
    </header>
    <dl>{place.names.map(name => <div key={`${name.language}:${name.text}`}>
      <dt>{languages[name.language]}</dt>
      <dd><a href={name.sourceUrl}>{name.text}</a></dd>
    </div>)}</dl>
    {place.jurisdictions.length > 0 && <ul className="historical-place-jurisdictions">
      {place.jurisdictions.map(unit => <li key={`${unit.year}:${unit.title}`} aria-current={unit.year === year ? "date" : undefined}>
        <span>{historicalDateLabel({ date: String(unit.year), year: unit.year, dateLabel: unit.dateLabel,
          precision: unit.precision ?? (unit.year === 1848 ? "approximate-year" : "year") }, intlLocale)}</span>
        <a href={unit.sourceUrl}>{locale === "de" ? unit.titleDe : unit.title}</a>
      </li>)}
    </ul>}
    <div className="historical-place-links">
      {onFocus && <button type="button" className="secondary" onClick={() => onFocus(place.coordinates)}>
        <MapPin size={15} aria-hidden="true" />
        {t("historical.places.zoom", "Centre on settlement", "Ort auf Karte zentrieren")}
      </button>}
      {place.links.map(link => <a key={link.kind} href={link.url}>{destinations[link.kind]}</a>)}
    </div>
    <small><a href={place.coordinateSource.url}>
      {t("historical.places.reference", "Settlement reference point · {source}", "Ortsreferenzpunkt · {source}", { source: place.coordinateSource.title })}
    </a></small>
  </section>;
}

export function HistoricalPlaces({ region, catalogue, year, language = "present", selectedPlaceId, onSelect, onFocus, onPoints }: HistoricalPlacesProps) {
  const { t } = useUiLocale();
  const [query, setQuery] = useState("");
  const [localSelection, setLocalSelection] = useState<string | null>(null);
  const supported = region === "southern-transylvania";
  const { data, error, retry } = useRecord<{ region: string; edition?: string; items: HistoricalLocality[] }>(
    supported ? `/api/map/historical-places?${new URLSearchParams({ region, ...(catalogue ? { edition: catalogue } : {}) })}` : null,
  );
  const places = data?.region === region ? data.items : emptyPlaces;
  const points = useMemo(() => places.map(place => ({
    id: place.id,
    label: place.names.find(name => name.language === language)?.text ?? place.title,
    coordinates: place.coordinates,
  })), [places, language]);
  useEffect(() => onPoints?.(points), [onPoints, points]);

  if (!supported) return null;
  const selected = places.find(place => place.id === (selectedPlaceId === undefined ? localSelection : selectedPlaceId));
  const key = nameKey(query);
  const results = key ? places.filter(place => matchesPlace(place, key)) : places;
  const select = (id: string | null) => {
    setLocalSelection(id);
    onSelect?.(id);
  };
  const searchLabel = t("historical.places.search", "Find a historical place", "Historischen Ort finden");

  return <section className="historical-places" aria-label={searchLabel}>
    <label className="historical-places-search">
      <span>{searchLabel}</span>
      <span className="search-field">
        <Search size={17} aria-hidden="true" />
        <input type="search" value={query} onChange={event => setQuery(event.target.value)} maxLength={80}
          placeholder={t("historical.places.example", "e.g. Hermannstadt or Reußmarkt", "z. B. Hermannstadt oder Reußmarkt")} />
      </span>
    </label>
    {error ? <p role="alert">
      {t("historical.places.unavailable", "Place references could not be loaded.", "Die Ortsbelege konnten nicht geladen werden.")}
      {" "}<button className="secondary" type="button" onClick={retry}>{t("area.retry", "Try again", "Erneut versuchen")}</button>
    </p> : !data ? <p role="status">{t("historical.places.loading", "Loading place references…", "Ortsbelege werden geladen …")}</p>
      : !results.length ? <p role="status">{t("historical.places.empty", "No matching place in this selection.", "Kein passender Ort in dieser Auswahl.")}</p>
      : <ul className="historical-place-results">{results.map(place => {
        const label = points.find(point => point.id === place.id)?.label ?? place.title;
        const matchedName = key && place.names.find(name => nameKey(name.text) === key)?.text;
        const primary = matchedName || label;
        return <li key={place.id}><button className="secondary" type="button" aria-pressed={selected?.id === place.id} onClick={() => {
          select(place.id);
          onFocus?.(place.coordinates);
        }}>
          <strong>{primary}</strong>{primary !== place.title && <span>{place.title}</span>}
        </button></li>;
      })}</ul>}
    {selected && <PlaceDetails place={selected} year={year}
      onClose={() => select(null)} onFocus={onFocus} />}
  </section>;
}
