import { useUiLocale, type UiText } from "./uiLocale";

export interface PrintedReading {
  role: "position";
  reason: "column" | "symbol" | "parallel";
  label?: string;
  division: string;
  pitch: string | null;
  realization?: "prepared_for";
  preventDerivation: true;
  sourcePipes?: number;
  printedColumn: {
    line: number;
    column: number;
    headingLine: number;
    legend?: string;
    legendLine?: number;
    adjacentColumn?: number;
    rankMark?: "III";
  };
}

function qualification(reading: PrintedReading, t: UiText) {
  if (reading.realization === "prepared_for") {
    return t("organ.print.prepared", "Prepared for, installation unconfirmed", "Vorbereitet, Einbau nicht belegt");
  }
  const { legend, adjacentColumn, rankMark } = reading.printedColumn;
  if (adjacentColumn) {
    return t("organ.print.left", "Name from the left column", "Name aus der linken Spalte")
      + (rankMark ? t("organ.print.mark", " · Printed mark III", " · Aufdruck III") : "");
  }
  switch (legend) {
    case "enclosed": return t("organ.print.enclosed", "Enclosed", "Im Schwellkasten");
    case "enclosed-with-choir": return t("organ.print.choir", "Enclosed with the Choir", "Im Schwellkasten des Choir");
    case "from-earlier-instrument": return t("organ.print.older", "From an earlier instrument", "Aus einem früheren Instrument");
    case "heading-only": return t("organ.print.heading", "Asterisk belongs to the adjacent heading", "Sternchen gehört zur benachbarten Überschrift");
    case "new-pipes": return t("organ.print.new", "New pipes", "Neue Pfeifen");
    case "pipe-stop": return t("organ.print.pipes", "Pipe stop", "Pfeifenregister");
    case "unenclosed": return t("organ.print.open", "Unenclosed", "Ohne Schwellkasten");
    case "walker-digital": return t("organ.print.digital", "Walker digital, unmarked", "Walker digital, ohne Sternchen");
  }
  const addition = /^addition-([0-9]{4})-([A-Z][0-9]+)$/.exec(legend ?? "");
  return addition && t("organ.print.added", "Added in ", "Ergänzt ") + addition[1] + ", Op. " + addition[2];
}

export function printedSummary(reading: PrintedReading, t: UiText) {
  const pitch = reading.pitch?.replace(/['’‘′]+$/, "");
  return [
    t("organ.print.title", "Printed column reading", "Lesart der Druckspalte"),
    reading.division, reading.label, pitch && pitch + "′", qualification(reading, t),
  ].filter(Boolean).join(" · ");
}

export function PrintedColumn({ reading }: { reading: PrintedReading }) {
  const { t } = useUiLocale();
  const { line, column, headingLine, legendLine, adjacentColumn } = reading.printedColumn;
  const locator = [
    t("organ.print.line", "Line ", "Zeile ") + line,
    t("organ.print.column", "column ", "Spalte ") + column,
    t("organ.print.division", "division heading on line ", "Werküberschrift in Zeile ") + headingLine,
    adjacentColumn && t("organ.print.adjacent", "adjacent text from column ", "Nachbartext ab Spalte ") + adjacentColumn,
    legendLine && t("organ.print.legend", "legend on line ", "Zeichenerklärung in Zeile ") + legendLine,
  ].filter(Boolean).join(" · ");
  return (
    <div role="note">
      <strong>{printedSummary(reading, t)}</strong>
      <p>{locator}</p>
      {reading.sourcePipes != null && (
        <p>
          {t("organ.print.pipeField", "Captured pipe field ", "Erfasstes Pfeifenfeld ")}{reading.sourcePipes}
          {" · "}{adjacentColumn
            ? t("organ.print.neighbour", "from the adjacent column", "aus der Nachbarspalte")
            : t("organ.print.unverified", "unverified as a pipe count", "als Pfeifenzahl nicht bestätigt")}
        </p>
      )}
      <p>{t("organ.print.scope", "The original wording is preserved. This reading supplies no calculated quantities.",
        "Der erfasste Wortlaut bleibt erhalten. Aus dieser Lesart werden keine Mengen berechnet.")}</p>
    </div>
  );
}
