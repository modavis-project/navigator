import { useEffect, useState, type RefObject } from "react";
import { AlertCircle, Map as MapIcon } from "lucide-react";
import { LoadingContent } from "./LoadingContent";
import { useUiLocale } from "./uiLocale";
import "./map-viewer-status.css";

type MarkerState = "loading" | "ready" | "partial";

export default function MapViewerStatus({ frameRef, projectUrl, mapVisible, error, updating, counts, simulated, runtimeVersion }: {
  frameRef: RefObject<HTMLIFrameElement | null>;
  projectUrl?: string;
  mapVisible: boolean;
  error: string;
  updating: boolean;
  counts: { sites: number | null; positions: number | null; localities: number | null; movements: number | null };
  simulated: boolean;
  runtimeVersion?: string;
}) {
  const { t } = useUiLocale();
  const [markers, setMarkers] = useState<{ url: string; state: MarkerState }>();

  useEffect(() => {
    const frame = frameRef.current?.contentWindow;
    if (!frame || !projectUrl || !mapVisible) return;
    const receive = (event: MessageEvent) => {
      if (event.source !== frame || event.origin !== window.location.origin) return;
      const message = event.data;
      if (message?.type !== "navigator:map-markers" || message.projectUrl !== projectUrl) return;
      if (["loading", "ready", "partial"].includes(message.state)) {
        setMarkers({ url: projectUrl, state: message.state });
      }
    };
    window.addEventListener("message", receive);
    frame.postMessage({ type: "geolibre:request-state" }, window.location.origin);
    return () => window.removeEventListener("message", receive);
  }, [frameRef, projectUrl, mapVisible]);

  if (!mapVisible) {
    return (
      <div className="geolibre-map-loading" role={error ? "alert" : "status"}>
        <span className="geolibre-map-loading-icon" aria-hidden="true">
          {error ? <AlertCircle size={24} /> : <MapIcon size={24} />}
        </span>
        <div className="geolibre-map-loading-message">
          <strong>{error ? t("map.error", "Map could not be prepared", "Karte konnte nicht geladen werden") : t("map.loadingTitle", "Preparing the MODAVIS map", "MODAVIS-Karte wird vorbereitet")}</strong>
          <small>{error || t("map.loadingDetails", "Loading the basemap and organ locations…", "Grundkarte und Orgelstandorte werden geladen …")}</small>
          {!error && <LoadingContent />}
        </div>
      </div>
    );
  }

  const state = markers?.url === projectUrl ? markers?.state : undefined;
  const partial = !error && !updating && state === "partial";
  const ready = t("map.ready", "Map ready", "Karte bereit");
  const notice = error
    ? t("map.status.error", "Map unavailable: {message}", "Karte nicht verfügbar: {message}", { message: error })
    : updating
      ? t("map.status.updating", "Updating the map…", "Karte wird aktualisiert …")
      : partial
        ? t("map.markers.partial", "Some organ markers could not be loaded", "Einige Orgelstandorte konnten nicht geladen werden")
        : projectUrl && state !== "ready"
          ? t("map.markers.loading", "Loading organ markers…", "Orgelstandorte werden geladen …")
          : null;
  const totals = [
    counts.sites != null && t("map.count.sites", "{count, plural, one {# site} other {# sites}}", "{count, plural, one {# Standort} other {# Standorte}}", { count: counts.sites }),
    counts.positions != null && t("map.count.positions", "{count, plural, one {# organ occurrence at a recorded position} other {# organ occurrences at recorded positions}}", "{count, plural, one {# Orgelnachweis mit Standortkoordinaten} other {# Orgelnachweise mit Standortkoordinaten}}", { count: counts.positions }),
    counts.localities != null && t("map.count.localities", "{count, plural, one {# organ occurrence at an approximate locality} other {# organ occurrences at approximate localities}}", "{count, plural, one {# Orgelnachweis mit ungefährer Ortsangabe} other {# Orgelnachweise mit ungefährer Ortsangabe}}", { count: counts.localities }),
    counts.movements != null && (simulated
      ? t("map.count.simulations", "{count, plural, one {# simulated relocation} other {# simulated relocations}}", "{count, plural, one {# simulierte Verlegung} other {# simulierte Verlegungen}}", { count: counts.movements })
      : t("map.count.relocations", "{count, plural, one {# documented relocation} other {# documented relocations}}", "{count, plural, one {# dokumentierte Verlegung} other {# dokumentierte Verlegungen}}", { count: counts.movements })),
  ].filter(Boolean);
  const status = notice ?? [ready, ...totals].join(" · ");
  return (
    <div className="geolibre-map-status">
      <span role="status" aria-label={status}>
        <span className="full">{status}</span>
        <span className="compact" aria-hidden="true">{notice ?? (runtimeVersion ? `GeoLibre ${runtimeVersion} ready` : ready)}</span>
      </span>
      {partial && <button type="button" className="map-marker-retry" onClick={() =>
        frameRef.current?.contentWindow?.postMessage({ type: "navigator:retry-map-markers" }, window.location.origin)
      }>{t("map.markers.retry", "Retry organ markers", "Orgelstandorte erneut laden")}</button>}
    </div>
  );
}
