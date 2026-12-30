import type { UiText } from "./uiLocale";
import type { AccountComparisonField, AccountRelatedReview, ComparableAccount } from "./specificationAccountComparison";
import { partialStoplist } from "./specificationAccountComparison";
import { capturedRowsLabel, technicalComparisonLabel, technicalFactDifferenceLabel } from "./sourceComparisonPresentation";
import type { OrganParityTechnicalFact, OrganTechnicalComparisonGroup, SpecificationDescription } from "./api";

const technicalFieldGerman: Record<string, string> = {
  stop_total: "Registerzahl",
  register_total: "Registerzahl",
  transmission_total: "Zahl der Transmissionen",
  manual_total: "Manualzahl",
  rank_total: "Zahl der Pfeifenreihen",
  pipe_total: "Pfeifenzahl",
  pitch: "Stimmtonhöhe",
  temperament: "Stimmungssystem",
  action_system: "Traktur",
  key_action: "Spieltraktur",
  stop_action: "Registertraktur",
  wind_system: "Windversorgung",
  wind_pressure: "Winddruck",
  windchest: "Windlade",
  stoplist_availability: "Verfügbarkeit der Registerliste",
  source_summary: "Zusammenfassung laut Quelle",
  manual_summary: "Angaben zu den Manualen",
  functional_pipe_position: "Funktionale Pfeifenposition",
};

export function specificationFieldLabel(t: UiText, family: string, original: string) {
  const german = technicalFieldGerman[family];
  return german ? t("organ.spec.field." + family, original, german) : original;
}

type TotalFact = Pick<OrganParityTechnicalFact, "qualificationGuidance" | "aggregateQualification" | "stopReading">
  & { family?: string; sourceRecordId?: string };

export function noStopListText(t: UiText) {
  return t("organ.spec.reading.noList",
    "No stop list is available for comparison. Missing entries do not mean zero stops.",
    "Eine Registerliste zum Vergleich fehlt. Das bedeutet nicht, dass die Orgel keine Register hat.");
}

function stopReadingText(t: UiText, fact: TotalFact): string | undefined {
  const reading = fact.stopReading;
  if (fact.family !== "stop_total" || !reading?.sourceRecordId || reading.headlineEligible !== false
    || (fact.sourceRecordId && fact.sourceRecordId !== reading.sourceRecordId)) return;
  const { status, captured, reviewed, reported } = reading;
  const matches = reviewed != null && Number.isSafeInteger(reviewed) && reviewed > 0 && reported === reviewed;
  let note: string;
  switch (status) {
    case "source-match":
    case "source-labelled":
      if (!matches) return;
      note = t("organ.spec.reading.match",
        "The figure matches the number of entries in this source’s stop list.",
        "Die Angabe entspricht der Zahl der Einträge in der Disposition dieser Quelle.");
      break;
    case "reviewed-recount":
    case "reviewed-count":
      if (!matches) return;
      note = t("organ.spec.reading.reviewed",
        "The figure matches this source’s reviewed list.",
        "Die Zahl stimmt mit der geprüften Registerliste dieser Quelle überein.");
      break;
    case "qualified-pitch":
      if (!matches) return;
      note = t("organ.spec.reading.pitch",
        "The list agrees with this figure. One stop remains listed without a reliable pitch.",
        "Die Registerliste bestätigt diese Angabe. Bei einem Register fehlt eine gesicherte Fußtonlage.");
      break;
    case "historical-match":
      if (!matches) return;
      note = t("organ.spec.reading.period",
        "The figure agrees with the stop list for the period described here.",
        "Die Zahl stimmt mit der Disposition für den hier beschriebenen Zeitraum überein.");
      break;
    case "no-inventory":
    case "uncorroborated-source":
      note = noStopListText(t);
      break;
    case "divisions-only":
      note = t("organ.spec.reading.divisions",
        "This source gives figures by division. No individual stop list is available for comparison.",
        "Die Quelle nennt Zahlen je Werk. Eine Liste der einzelnen Register zum Vergleich fehlt.");
      break;
    case "ambiguous-divisions":
      note = t("organ.spec.reading.divisionScope",
        "The accompanying figure may refer to keyboards. It cannot verify the stop count.",
        "Die Zusatzangabe kann die Zahl der Klaviaturen bezeichnen. Die Registerzahl lässt sich damit nicht prüfen.");
      break;
    case "unpaired":
      note = t("organ.spec.reading.unpaired",
        "The source gives a figure without a corresponding main stop list.",
        "Für diese Quellenangabe fehlt die zugehörige Hauptdisposition.");
      break;
    case "historical-alternative":
      note = t("organ.spec.reading.alternative",
        "The available stop list describes another historical configuration and is counted separately.",
        "Die vorliegende Disposition beschreibt einen anderen historischen Zustand und wird getrennt gezählt.");
      break;
    case "transposition":
      note = t("organ.spec.reading.transposition",
        "The summary may have interchanged the manual and stop counts. Both figures need review together.",
        "In der Übersicht könnten Manual- und Registerzahl vertauscht sein. Beide Angaben sind gemeinsam zu prüfen.");
      break;
    case "historical-disagreement":
      note = t("organ.spec.reading.disagreement",
        "The figure matched the list at review. The earlier discrepancy remains unresolved.",
        "Bei der Prüfung stimmten Liste und Zahl überein. Die frühere Abweichung bleibt ungeklärt.");
      break;
    case "multiple-readings":
      note = t("organ.spec.reading.separate",
        "Several readings remain possible. A single stop count cannot be established.",
        "Mehrere Lesarten bleiben möglich. Eine eindeutige Registerzahl lässt sich nicht bestimmen.");
      break;
    case "withheld-summary":
      note = t("organ.spec.reading.withheld",
        "The source figure remains on record. The evidence does not justify an overall count.",
        "Die Quellenangabe bleibt dokumentiert. Die Belege reichen für eine Gesamtzahl nicht aus.");
      break;
    default: return;
  }
  const lines = [note];
  if (captured != null && reviewed != null && Number.isSafeInteger(captured) && captured > 0
    && Number.isSafeInteger(reviewed) && reviewed > 0 && captured !== reviewed) {
    lines.push(reading.account ? t("organ.spec.reading.entries",
      "The original transcription had {captured, plural, one {# entry} other {# entries}}. After review, {reviewed, plural, one {# entry is} other {# entries are}} searchable.",
      "Die Ersterfassung enthielt {captured, plural, one {# Eintrag} other {# Einträge}}. Nach Prüfung {reviewed, plural, one {ist # Eintrag} other {sind # Einträge}} durchsuchbar.",
      { captured, reviewed }) : t("organ.spec.reading.pastEntries",
      "The original transcription had {captured, plural, one {# entry} other {# entries}}. The earlier review counted {reviewed, number}. Current search results may differ.",
      "Die Ersterfassung enthielt {captured, plural, one {# Eintrag} other {# Einträge}}. Die damalige Prüfung ergab {reviewed, number}. Die heutige Suche kann davon abweichen.",
      { captured, reviewed }));
  }
  if (!captured && status !== "no-inventory" && status !== "uncorroborated-source") {
    lines.push(t("organ.spec.reading.absence",
      "Missing entries do not mean zero stops.",
      "Fehlende Einträge bedeuten nicht, dass die Orgel keine Register hat."));
  }
  if (reading.priorConflict && status !== "historical-disagreement" && (!reading.account || captured === reviewed)) {
    lines.push(t("organ.spec.reading.prior",
      "An earlier discrepancy remains documented.",
      "Eine frühere Abweichung bleibt dokumentiert."));
  }
  if (reading.multiple && status !== "multiple-readings") {
    lines.push(t("organ.spec.reading.account",
      "This comparison applies to this account alone.",
      "Der Vergleich gilt nur für diese Quellenbeschreibung."));
  }
  return lines.join(" ");
}

function qualifiedReading(t: UiText, fact: TotalFact) {
  const reading = stopReadingText(t, fact);
  if (!reading) return;
  // Preserve specific cautions while avoiding a second generic source label.
  const quality = fact.aggregateQualification?.status;
  if (!quality || quality === "source_reported") return reading;
  const caution = aggregateNote(t, fact);
  return caution ? caution + " " + reading : reading;
}

export function totalQualification(t: UiText, fact: TotalFact) {
  return qualifiedReading(t, fact) ?? aggregateNote(t, fact);
}

export function technicalFactNote(t: UiText, fact: OrganParityTechnicalFact) {
  const reading = qualifiedReading(t, fact);
  if (reading) return { text: reading, coversRows: true };
  const guidance = fact.qualificationGuidance;
  if (fact.family === "stop_total" && !fact.capturedComponentCount
    && (fact.capturedComponentCount === 0 || fact.comparisonKind === "source_summary_vs_captured_rows")) {
    return { text: [guidance, noStopListText(t)].filter(Boolean).join(" "), coversRows: true };
  }
  return { text: guidance, coversRows: false };
}

function aggregateNote(t: UiText, fact: TotalFact) {
  switch (fact.aggregateQualification?.status) {
    case "source_reported": return t("organ.spec.total.reported", "Source total. Independent verification is unavailable.", "Angabe laut Quelle. Eine unabhängige Bestätigung liegt nicht vor.");
    case "derived_component_count": return t("organ.spec.total.derived", "Counted from captured rows. A separate source total is unavailable.", "Aus den erfassten Einträgen gezählt. Eine gesonderte Gesamtzahl laut Quelle liegt nicht vor.");
    case "qualified_source_total": return t("organ.spec.total.qualified", "The source gives a qualified figure. No exact total is established.", "Die Angabe ist mit Einschränkungen verbunden. Eine genaue Gesamtzahl ist nicht belegt.");
    case "suspect_source_total": return t("organ.spec.total.suspect", "Questionable value. Excluded from summary totals, sorting and calculations.", "Fraglicher Wert. Bei Summen, Sortierung und Berechnungen bleibt er unberücksichtigt.");
    case "unverified_transfer_total": return t("organ.spec.total.transfer", "The transferred value could not be verified against the original source field.", "Die übernommene Zahl ließ sich nicht anhand des ursprünglichen Quellenfelds überprüfen.");
    default: return fact.qualificationGuidance;
  }
}

export function capturedStopSummary(t: UiText, account: Pick<ComparableAccount, "stopCount" | "coverage">) {
  if (account.stopCount === 0) return t("organ.spec.stopRows.none", "No captured stop rows", "Keine erfassten Registereinträge");
  const count = account.stopCount;
  return account.coverage === "retained_source_transfer"
    ? t("organ.spec.stopRows.retained", "{count, plural, one {# retained stop row} other {# retained stop rows}}", "{count, plural, one {# übernommener Registereintrag} other {# übernommene Registereinträge}}", {count})
    : t("organ.spec.stopRows.captured", "{count, plural, one {# captured stop row} other {# captured stop rows}}", "{count, plural, one {# erfasster Registereintrag} other {# erfasste Registereinträge}}", {count});
}

export function specificationPeriodLabel(t: UiText, description: Pick<SpecificationDescription, "periodLabel" | "timeKind">) {
  if (/^(?:current source listing|undated source configuration|undated account)$/i.test(description.periodLabel)) {
    return t("organ.spec.period.listing", "Undated account", "Undatierte Disposition");
  }
  const qualified = /^(\d+) · source-qualified$/.exec(description.periodLabel);
  if (qualified) return t("organ.spec.period.qualified", "{year} · qualified by the source", "{year} · mit Einschränkung laut Quelle", {year:qualified[1]});
  const century = description.timeKind === "century" && /^(\d+)(?:st|nd|rd|th) century$/i.exec(description.periodLabel);
  return century ? t("organ.spec.period.century", description.periodLabel, "{century}. Jahrhundert", { century: century[1] }) : description.periodLabel;
}

export function sourceDatesConfiguration(account: ComparableAccount) {
  return account.coverage !== "retained_source_transfer"
    && !["document_date", "relative", "source_listing", "undated"].includes(account.timeKind)
    && account.sortYear != null && account.chronology?.configurationDateState?.startsWith("explicit_")
    && Boolean(account.chronology.claims?.length);
}

export function dateScope(t: UiText, account: ComparableAccount) {
  const evidence = account.chronology;
  if (account.coverage === "retained_source_transfer") return t("organ.spec.scope.transfer", "Unassigned source rows", "Nicht zugeordnete Quelleneinträge");
  if (evidence?.configurationDateState === "conflicting_configuration_years") return t("organ.spec.scope.conflict", "Conflicting dates", "Widersprüchliche Datierungen");
  if (account.timeKind === "document_date") return t("organ.spec.scope.document", "Document date only", "Nur Dokumentdatum");
  if (evidence?.sourceRelativeContext || account.timeKind === "relative") return t("organ.spec.scope.relative", "Relative date", "Relative Datierung");
  if (sourceDatesConfiguration(account)) {
    return account.timeKind === "year" && !evidence?.claims.some(claim => claim.qualification)
      && !evidence?.configurationDateState.includes("qualified")
      ? t("organ.spec.scope.dated", "Year given in source", "Jahr laut Quelle")
      : t("organ.spec.scope.qualified", "Qualified date", "Datierung mit Einschränkung");
  }
  return t("organ.spec.scope.unconfirmed", "Configuration date uncertain", "Datierung der Disposition ungewiss");
}

export function coverageScope(t: UiText, account: ComparableAccount) {
  if (account.stopCount === 0) return t("organ.spec.scope.none", "No structured stoplist", "Keine strukturierte Registerliste");
  if (partialStoplist(account)) return t("organ.spec.scope.partial", "Partial stoplist", "Unvollständige Registerliste");
  if (account.chronology?.completenessEstablished && account.coverage !== "retained_source_transfer") {
    return t("organ.spec.scope.complete", "Source list fully captured", "Quellenliste vollständig erfasst");
  }
  return t("organ.spec.scope.unknown", "Completeness unconfirmed", "Vollständigkeit ungeklärt");
}

const differenceGerman: Record<string, readonly [string, string]> = {
  "Different kinds of evidence": ["kinds", "Unterschiedliche Arten von Belegdaten"],
  "Source expressions or qualifications differ": ["qualifications", "Quellenwortlaut oder Einschränkungen weichen ab"],
  "Reported values differ": ["values", "Werte laut Quelle weichen ab"],
  "Source wording differs": ["wording", "Quellenwortlaut weicht ab"],
};

export function specificationDifferenceLabel(t: UiText, field: AccountComparisonField) {
  const copy = differenceGerman[field.differenceLabel];
  return copy ? t("organ.spec.difference." + copy[0], field.differenceLabel, copy[1]) : field.differenceLabel;
}

export function actionReviewCopy(t: UiText, review: AccountRelatedReview) {
  if (review.id !== "related-action-descriptions") return review;
  return {
    label: t("organ.spec.actionReview.title", review.label, "Angaben zur Traktur im Zusammenhang prüfen"),
    explanation: t("organ.spec.actionReview.explanation", review.explanation, "Allgemeine Trakturbeschreibungen und Angaben zur Spiel- oder Registertraktur haben unterschiedliche Geltungsbereiche. Prüfen Sie den ursprünglichen Wortlaut im Zusammenhang. Feld und Datierung jeder Quellenbeschreibung bleiben erhalten. Ein Widerspruch oder eine gemeinsame Disposition ist damit nicht belegt."),
  };
}

const technicalGroupGerman: Record<string, string> = {
  different_values: "Werte laut Quelle weichen ab",
  different_wording: "Quellenwortlaut weicht ab",
  equivalent_wording: "Gleichbedeutender Quellenwortlaut",
  source_code_only: "Nicht interpretierte Quellencodes",
  qualified_values: "Werte mit Einschränkungen",
  not_comparable: "Unterschiedliche Arten von Belegdaten",
  matching_values: "Vergleichbare Werte stimmen überein",
  single_source: "Ein vergleichbarer Quelldatensatz",
};

export function technicalComparisonText(t: UiText, group: OrganTechnicalComparisonGroup) {
  const english = technicalComparisonLabel(group);
  if (group.status === "different_values" && group.withinSourceDifferences && !group.crossSourceDifferences) {
    return t("organ.technical.status.withinSource", english, "Werte innerhalb eines Quelldatensatzes weichen ab");
  }
  const german = technicalGroupGerman[group.status];
  return german
    ? t("organ.technical.status." + group.status, english, german)
    : t("organ.technical.status.unavailable", english, "Wert nicht verfügbar");
}

export function technicalFactDifferenceText(t: UiText, fact: OrganParityTechnicalFact) {
  const english = technicalFactDifferenceLabel(fact);
  if (!english) return null;
  if (fact.comparisonKind === "source_summary_vs_captured_rows") {
    return t("organ.technical.fact.captureDifference", english, "Zusammenfassung und erfasste Liste weichen ab");
  }
  if (fact.comparisonState === "not_comparable") return t("organ.technical.fact.notComparable", english, "Arten von Belegdaten vergleichen");
  const german = fact.comparisonState === "different_values" || fact.comparisonState === "different_wording"
    ? technicalGroupGerman[fact.comparisonState] : undefined;
  return german ? t("organ.technical.fact." + fact.comparisonState, english, german) : t("organ.technical.fact.evidenceDiffers", english, "Belegdaten weichen ab");
}

export function technicalCaptureRowsLabel(t: UiText, family: string) {
  const english = capturedRowsLabel(family);
  if (family === "stop_total") return t("organ.technical.rows.stops", english, "Erfasste Registereinträge");
  if (family === "manual_total") return t("organ.technical.rows.keyboards", english, "Erfasste Einträge zu Manualen und Klaviaturen");
  return t("organ.technical.rows.components", english, "Erfasste Bauteileinträge");
}
