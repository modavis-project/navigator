import { usePositionLabel } from "./mapPositionEvidence";
import { useUiLocale } from "./uiLocale";

export { MapPositionEvidence } from "./mapPositionEvidence";

type Layer = { id: string; geojson?: { features?: unknown[] } };
type RecordPoint = {
  layerId: string;
  featureId?: string;
  properties: Record<string, unknown>;
  position: [number, number];
};

function object(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function readPoint(layerId: string, feature: unknown): RecordPoint | null {
  if (!object(feature) || !object(feature.properties) || !object(feature.geometry)) return null;
  const { type, coordinates } = feature.geometry;
  if (type !== "Point" || !Array.isArray(coordinates)) return null;
  const [x, y] = coordinates;
  if (!Number.isFinite(x) || !Number.isFinite(y) || Math.abs(x) > 180 || Math.abs(y) > 90) return null;
  return { layerId, featureId: typeof feature.id === "string" ? feature.id : undefined,
    properties: feature.properties, position: [x, y] };
}

export default function ContextMapRecords({ layers, visible, choose }: {
  layers: Layer[];
  visible: string[];
  choose: (point: RecordPoint) => void;
}) {
  const { t } = useUiLocale();
  const precision = usePositionLabel();
  const points = layers.filter(layer => visible.includes(layer.id))
    .flatMap(layer => (layer.geojson?.features ?? []).map(feature => readPoint(layer.id, feature)))
    .filter((point): point is RecordPoint => point !== null);
  if (!points.length) return null;
  return <details className="context-map-records">
    <summary>{t("map.context.positions", "Recorded positions", "Erfasste Positionen")}</summary>
    <ul>{points.map((point, index) => <li key={point.layerId + ":" + (point.featureId ?? index)}>
      <button type="button" onClick={event => {
        const panel = event.currentTarget.closest("details");
        if (panel) panel.open = false;
        choose(point);
        requestAnimationFrame(() => panel?.parentElement?.querySelector<HTMLElement>(".organ-context-feature-card")?.focus());
      }}>{String(point.properties.title || point.properties.locationLabel || t("map.context.organ", "This organ", "Diese Orgel"))}</button>
      <small>{precision(point.properties)}</small>
    </li>)}</ul>
  </details>;
}
