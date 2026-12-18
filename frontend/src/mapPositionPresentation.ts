import type { UiText } from "./uiLocale";

type MapPositionKind = "recorded" | "locality" | "source-grid";

export function mapPositionKind(approximate: boolean, precision: unknown): MapPositionKind {
  if (typeof precision === "string" && /source[\s_-]+grid/i.test(precision)) return "source-grid";
  return approximate ? "locality" : "recorded";
}

export function mapOrganRecordCount(t: UiText, count: number) {
  return t("map.marker.recordCount", "{count, plural, one {# organ record} other {# organ records}}",
    "{count, plural, one {# Orgeldatensatz} other {# Orgeldatensätze}}", { count });
}

export function mapPositionTitle(t: UiText, kind: MapPositionKind, count: number | null, recordTitle?: string | null) {
  if (kind === "source-grid") return t("map.marker.sourceGrid", "Source-grid position", "Position im Quellenraster");
  if (kind === "locality") return t("map.marker.approximate", "Approximate locality", "Ungefähre Ortsangabe");
  if (count === 1 && recordTitle?.trim()) return recordTitle;
  if (count !== null && count > 1) {
    return t("map.marker.shared", "Shared map position", "Gemeinsame Kartenposition");
  }
  return t("map.marker.recorded", "Recorded position", "Erfasste Kartenposition");
}

export function mapPositionDescription(t: UiText, kind: MapPositionKind, count: number | null, precision?: string) {
  if (kind === "source-grid") {
    const resolution = precision?.replace(/\s*source[\s_-]+grid(?:[\s_-]+cell)?$/i, "").trim();
    return resolution
      ? t("map.marker.gridResolutionDescription",
        "This point marks the centre of a {resolution} cell in the source grid. Each record shows its documented place.",
        "Der Punkt markiert die Mitte einer Zelle im Quellenraster ({resolution}). Der belegte Ort steht im jeweiligen Datensatz.",
        { resolution })
      : t("map.marker.gridDescription",
        "This point marks the centre of a cell in the source grid. Each record shows its documented place.",
        "Der Punkt markiert die Mitte einer Zelle im Quellenraster. Der belegte Ort steht im jeweiligen Datensatz.");
  }
  if (kind === "locality") {
    return t("map.marker.approximateDescription",
      "This point represents an approximate locality. Each record shows its documented place.",
      "Der Punkt gibt die ungefähre Lage eines Ortes an. Der belegte Ort steht im jeweiligen Datensatz.");
  }
  if (count !== null && count > 1) {
    return t("map.marker.sharedDescription",
      "The records below use the same published map coordinate. Each record shows its documented place.",
      "Die folgenden Datensätze verwenden dieselben veröffentlichten Koordinaten. Der belegte Ort steht im jeweiligen Datensatz.");
  }
}
