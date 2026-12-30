import { mapPositionKind, mapPositionTitle } from "./mapPositionPresentation";
import { useUiLocale } from "./uiLocale";

export function usePositionLabel() {
  const { t } = useUiLocale();
  return (properties: Record<string, unknown>) => {
    const { coordinatePrecision: precision, coordinateFallback: fallback } = properties;
    if (!precision && fallback !== true) return t("map.context.precisionUnknown", "Precision unknown", "Genauigkeit unbekannt");
    const kind = mapPositionKind(fallback === true || precision === "locality", precision);
    return mapPositionTitle(t, kind, null);
  };
}

export function MapPositionEvidence({ evidence }: { evidence: Record<string, unknown> }) {
  const { t } = useUiLocale();
  const label = usePositionLabel();
  const raw = typeof evidence.coordinatePrecision === "string" ? evidence.coordinatePrecision.trim() : "";
  const detail = raw && !/^(?:source[ _-]grid(?:[ _-]cell)?|locality)$/i.test(raw) ? raw.replace(/_/g, " ") : "";
  return <dl className="map-position-evidence">
    <dt>{t("map.context.precision", "Position precision", "Positionsgenauigkeit")}</dt>
    <dd>{label(evidence)}{detail && " · " + detail}</dd>
  </dl>;
}
