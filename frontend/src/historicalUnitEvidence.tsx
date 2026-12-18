import { lazy, Suspense } from "react";
import { colonialCollection, historicalDateLabel, historicalDependencyLabel, historicalSourceUrl,
  type HistoricalSlice, type HistoricalUnit } from "./historicalMapState";
import type { HistoricalOrganLocation } from "./historicalOrganSearch";
import { useUiLocale } from "./uiLocale";
import "./historicalUnitEvidence.css";

const HistoricalOrganSearch = lazy(() => import("./historicalOrganSearch"));
const HistoricalSupplementEvidence = lazy(() => import("./historicalSupplementEvidence"));

function evidenceAnchor(slot: HistoricalUnit["slot"]) {
  return slot === "second" ? "historical-evidence-b" : "historical-evidence-a";
}

export function SelectionSummary({ units, comparison }: { units: HistoricalUnit[]; comparison: boolean }) {
  const { t } = useUiLocale();
  return <ul className="historical-map-selection" aria-label={t("map.era.selectedAreas", "Selected areas", "Ausgewählte Gebiete")}>
    {units.map(unit => {
      const anchor = evidenceAnchor(unit.slot);
      const slot = unit.slot === "second" ? "B" : "A";
      const name = comparison ? `${unit.name} (${slot})` : unit.name;
      return <li key={anchor}>
        {comparison && <span className={unit.slot === "second" ? "is-secondary" : undefined}>{slot}</span>}
        <strong>{unit.name} <small>{unit.sliceId}</small></strong>
        <a href={`#${anchor}`} aria-label={t("map.era.viewAreaEvidence", "View evidence for {name}", "Belege für {name} ansehen", { name })}
          onClick={event => {
            const evidence = document.getElementById(anchor);
            if (!evidence || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            evidence.scrollIntoView();
            evidence.focus({ preventScroll: true });
          }}>{t("map.era.viewEvidence", "View evidence", "Belege ansehen")}</a>
      </li>;
    })}
  </ul>;
}

export default function UnitEvidence({ unit, slice, region, pod, canLocate, close, locate, locateBoundary, clearLocation }: {
  unit: HistoricalUnit; slice: HistoricalSlice; region: string; pod?: string;
  canLocate: boolean; close: () => void;
  locateBoundary: () => void;
  locate: (point: HistoricalOrganLocation, trigger: HTMLButtonElement) => void; clearLocation: (mode: HistoricalOrganLocation["mode"]) => void;
}) {
  const { t, intlLocale, locale } = useUiLocale();
  const sources = historicalSourceUrl(slice.credit.sourcesUrl ?? slice.credit.url);
  const link = historicalSourceUrl(slice.credit.url);
  const kinds: Record<string, [string, string]> = {
    Kreis: ["District", "Kreis"],
    Landkreis: ["Rural district", "Landkreis"],
    Stadtkreis: ["Urban district", "Stadtkreis"],
    "kreisfreie Stadt": ["Independent city", "Kreisfreie Stadt"],
    county: ["County", "Komitat / Kreis"],
    district: ["District", "Bezirk"],
    seat: ["Saxon seat", "Sächsischer Stuhl"],
    "military-border": ["Military frontier", "Militärgrenze"],
    "compound-area": ["Combined area", "Zusammengesetztes Gebiet"],
    domain: ["Domain", "Herrschaftsgebiet"],
    state: ["State", "Staat"],
    dependency: ["Dependent territory", "Abhängiges Gebiet"],
    "administrative-region": ["Administrative region", "Verwaltungsregion"],
    province: ["Province", "Provinz"],
    municipality: ["Municipality", "Gemeinde"],
    "judicial-district": ["Judicial district", "Gerichtsbezirk"],
  };
  const kind = kinds[unit.kind]?.[intlLocale.startsWith("de") ? 1 : 0] ?? unit.kind;
  return <section className="historical-era-unit" id={evidenceAnchor(unit.slot)} tabIndex={-1}
    aria-label={t("map.era.unit", "Historical unit", "Historisches Verwaltungsgebiet")}>
    <div>
      <h3>{unit.name}</h3>
      <p>{[unit.slot === "second" ? "B" : "A", kind, unit.parentName, unit.dateLabel ?? historicalDateLabel(slice, intlLocale)].filter(Boolean).join(" · ")}</p>
      {!unit.sourceCredit && <p>{link && <a href={link}>{slice.credit.name}</a>}{unit.sourceCode && <span> · {t("map.era.sourceCode", "Source code", "Quellenschlüssel")} {unit.sourceCode}</span>}
        {sources && sources !== link && <> · <a href={sources}>{t("map.historical.sources", "Data sources", "Datenquellen")}</a></>}
      </p>}
      {(unit.nativeKind || unit.sourceLayer) && <p>{[unit.nativeKind, unit.sourceLayer, unit.sourceRow].filter(Boolean).join(" · ")}</p>}
      {region === colonialCollection && <>
        {unit.authorityName && <p>{t("historical.dependencies.sourceAuthority", "Administering power in the source", "Verwaltende Macht laut Quelle")} · {unit.authorityName}</p>}
        {unit.sourceStatus && <p>{historicalDependencyLabel(unit.sourceStatus, locale)}
          {unit.validFrom && unit.validTo && <> · <time>{unit.validFrom}</time>–<time>{unit.validTo}</time></>}</p>}
        {unit.boundaryDefined === false && <p>{t("historical.dependencies.undefinedBoundary",
          "The source marks this boundary as partly undefined.", "Die Quelle weist diesen Grenzverlauf als teilweise ungeklärt aus.")}</p>}
      </>}
      {unit.sourceCredit && <Suspense fallback={null}><HistoricalSupplementEvidence unit={unit} credit={unit.sourceCredit}
        showBoundary={canLocate && unit.mapBounds ? locateBoundary : undefined} /></Suspense>}
    </div>
    <button type="button" className="secondary" onClick={close}>{t("map.era.clearUnit", "Clear selection", "Auswahl aufheben")}</button>
    {unit.analysisAvailable !== false && <Suspense fallback={null}><HistoricalOrganSearch unit={unit} region={region} slice={slice} pod={pod}
      canLocate={canLocate} locate={locate} clearLocation={clearLocation} /></Suspense>}
  </section>;
}
