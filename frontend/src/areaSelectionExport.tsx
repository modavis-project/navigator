import { useEffect, useRef, useState } from "react";
import { UpdatingContent } from "./LoadingContent";
import { useUiLocale } from "./uiLocale";
import "./areaSelectionExport.css";

type ExportAction = "citation" | "json" | "csv" | "geojson";
type DownloadFormat = Exclude<ExportAction, "citation">;
type Continuation = { path: string; format: DownloadFormat; first: boolean };
type ExportLimit = { limit: number; partitionUrl?: string; offline?: { download?: string; podVersion?: string } };
const mediaTypes = { citation: "application/json", json: "application/json", csv: "text/csv", geojson: "application/geo+json" };
const exportPath = "/api/map/selection/export";

function exportContinuation(raw: string | null | undefined, format: DownloadFormat) {
  if (!raw) return null;
  try {
    const url = new URL(raw, location.origin);
    if (url.origin === location.origin && url.pathname === exportPath && url.searchParams.get("kind") === "area"
      && url.searchParams.get("format") === format && url.searchParams.get("partition") === "1") {
      return url.pathname + url.search;
    }
  } catch {
    return null;
  }
  return null;
}

function releaseDownload(raw?: string) {
  if (!raw) return null;
  try {
    const url = new URL(raw);
    return url.origin === "https://doi.org" ? url.href : null;
  } catch {
    return null;
  }
}

export default function AreaSelectionExport({ areaId }: { areaId: string }) {
  const { t, formatNumber } = useUiLocale();
  const pendingRequest = useRef<AbortController | null>(null);
  const [pending, setPending] = useState<ExportAction | null>(null);
  const [status, setStatus] = useState("");
  const [citation, setCitation] = useState("");
  const [continuation, setContinuation] = useState<Continuation | null>(null);
  const [release, setRelease] = useState<{ url: string; version: string } | null>(null);
  useEffect(() => () => pendingRequest.current?.abort(), []);

  const run = async (action: ExportAction, path?: string) => {
    if (pendingRequest.current) return;
    const controller = new AbortController();
    pendingRequest.current = controller;
    setPending(action);
    setStatus("");
    setCitation("");
    if (!path && action !== "citation") {
      setContinuation(null);
      setRelease(null);
    }
    try {
      const query = new URLSearchParams({ kind: "area", area: areaId, format: action });
      const response = await fetch(path ?? `${exportPath}?${query}`, {
        credentials: "same-origin", redirect: "error",
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(30_000)]),
      });
      if (response.status === 422 && action !== "citation") {
        const { limit, partitionUrl, offline } = await response.json() as ExportLimit;
        if (controller.signal.aborted) return;
        const partition = exportContinuation(partitionUrl, action);
        const url = releaseDownload(offline?.download);
        if (url) setRelease({ url, version: offline?.podVersion ?? "" });
        if (partition) {
          setContinuation({ path: partition, format: action, first: true });
          setStatus(t("map.export.partitioned",
            "This selection exceeds {limit} records per file. Download it in parts.",
            "Diese Auswahl umfasst mehr als {limit} Datensätze pro Datei. Laden Sie sie in Teilen herunter.",
            { limit: formatNumber(limit) }));
        } else {
          setStatus(t("map.export.large",
            "This selection exceeds {limit} records. Narrow the selection or use the dataset download for offline analysis.",
            "Diese Auswahl umfasst mehr als {limit} Datensätze. Grenzen Sie die Auswahl ein oder verwenden Sie den Datensatz für eine lokale Auswertung.",
            { limit: formatNumber(limit) }));
        }
        return;
      }
      if (!response.ok) {
        if (!controller.signal.aborted) setStatus(response.status === 404
          ? t("map.export.unavailable", "This area or data snapshot is unavailable. Try reloading the page.", "Dieses Gebiet oder dieser Datenstand ist nicht verfügbar. Laden Sie die Seite neu.")
          : t("map.export.failed", "The export could not be prepared. Try again.", "Der Export konnte nicht erstellt werden. Versuchen Sie es erneut."));
        return;
      }
      if (response.headers.get("Content-Type")?.split(";", 1)[0] !== mediaTypes[action]) {
        throw new Error("Unexpected export format");
      }
      if (action === "citation") {
        const result = await response.json() as { citation?: string };
        if (typeof result.citation !== "string" || !result.citation.trim()) throw new Error("Missing citation");
        if (controller.signal.aborted) return;
        try {
          await navigator.clipboard.writeText(result.citation);
          if (!controller.signal.aborted) setStatus(t("map.export.copied", "Citation copied.", "Zitierangabe kopiert."));
        } catch {
          if (!controller.signal.aborted) {
            setCitation(result.citation);
            setStatus(t("map.export.copyManually", "Copy the citation from the field below.",
              "Kopieren Sie die Zitierangabe aus dem Feld unten."));
          }
        }
      } else {
        const file = await response.blob();
        if (controller.signal.aborted) return;
        const nextReference = response.headers.get("Link")?.match(/<([^<>]+)>\s*;\s*rel="next"/)?.[1];
        const next = exportContinuation(nextReference, action);
        setContinuation(next ? { path: next, format: action, first: false } : null);
        if (path) setStatus(next
          ? t("map.export.partReady", "Part downloaded. Continue for the next part.", "Teil heruntergeladen. Mit dem nächsten Teil fortfahren.")
          : t("map.export.allPartsReady", "Final part downloaded.", "Letzter Teil heruntergeladen."));
        const url = URL.createObjectURL(file);
        const link = document.createElement("a");
        link.href = url;
        link.download = response.headers.get("Content-Disposition")?.match(/filename="([a-z0-9.-]+)"/i)?.[1]
          ?? `modavis-map-area.${action}`;
        document.body.append(link);
        link.click();
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      }
    } catch {
      if (!controller.signal.aborted) setStatus(t("map.export.failed",
        "The export could not be prepared. Try again.", "Der Export konnte nicht erstellt werden. Versuchen Sie es erneut."));
    } finally {
      pendingRequest.current = null;
      if (!controller.signal.aborted) setPending(null);
    }
  };

  return <div className="map-selection-export-panel">
    <p>{t("map.export.receipt", "JSON includes the citation, selection rules, dataset version and results for the download.",
      "JSON enthält die Zitierangabe, Auswahlregeln, Datensatzversion und Ergebnisse des Downloads.")}</p>
    <div className="map-selection-export-actions">
      <button type="button" className="secondary" disabled={pending !== null} onClick={() => void run("citation")}>
        {t("map.export.copyCitation", "Copy citation", "Zitierangabe kopieren")}
      </button>
      {(["json", "csv", "geojson"] as const).map(format => {
        const label = format === "geojson" ? "GeoJSON" : format.toUpperCase();
        return <button key={format} type="button" className="secondary" disabled={pending !== null}
          aria-label={t("map.export.downloadFormat", "Download {format}", "{format} herunterladen", { format: label })}
          onClick={() => void run(format)}>{label}</button>;
      })}
    </div>
    {pending && <UpdatingContent label={t("map.export.preparing", "Preparing selection…", "Auswahl wird vorbereitet…")} />}
    {status && <p role="status">{status}</p>}
    {(continuation || release) && <div className="map-selection-export-actions">
      {continuation && <button type="button" className="secondary" disabled={pending !== null}
        onClick={() => void run(continuation.format, continuation.path)}>
        {continuation.first ? t("map.export.firstPart", "Download first part", "Ersten Teil herunterladen")
          : t("map.export.nextPart", "Download next part", "Nächsten Teil herunterladen")}
      </button>}
      {release && <a href={release.url}>{t("map.export.pod", "Download POD {version}", "POD {version} herunterladen", { version: release.version })}</a>}
    </div>}
    {citation && <label>{t("map.export.citation", "Citation", "Zitierangabe")}
      <textarea autoFocus readOnly value={citation} rows={3} onFocus={event => event.currentTarget.select()} />
    </label>}
  </div>;
}
