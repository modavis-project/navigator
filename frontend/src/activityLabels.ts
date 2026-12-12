import type { UiText } from "./uiLocale";

const activityGerman = {
  construction: "Neubau",
  "construction or rebuild": "Bau oder Umbau",
  restoration: "Restaurierung",
  destruction: "Zerstörung",
  loss: "Verlust",
  "partial loss": "Teilverlust",
  replacement: "Ersatz",
  dismantling: "Abbau",
  "organ dismantling": "Abbau der Orgel",
  "organ building": "Orgelbau",
  "organ work": "Arbeiten an der Orgel",
  installation: "Aufstellung",
  transfer: "Versetzung",
  "original construction": "Ursprünglicher Bau",
  rebuild: "Umbau",
  repair: "Reparatur",
  reconstruction: "Rekonstruktion",
  activity: "Tätigkeit",
  rebuilding: "Umbau",
  removal: "Abbau",
  alteration: "Veränderung",
  relocation: "Standortwechsel",
  "source documented intervention": "Quellenbelegter Eingriff",
  maintenance: "Wartung",
  building: "Bau",
};
const germanActivityLabels = new Map(Object.entries(activityGerman));

const activityKey = (value: string) => value.toLowerCase().replace(/^activitype:/, "").replace(/[-_]+/g, " ").trim();

export function activityLabel(t: UiText, label: string, code?: string | null) {
  const labelKey = activityKey(label);
  const key = germanActivityLabels.has(labelKey) ? labelKey : activityKey(code || "");
  const german = germanActivityLabels.get(key);
  return german ? t(`activity.label.${key.replace(/ /g, "-")}`, label, german) : label;
}

const organActivityGerman = {
  construction: "Bau", extension: "Erweiterung", tuning: "Stimmen",
  inauguration: "Einweihung", "other documented activity": "Weitere dokumentierte Tätigkeit",
};
const organActivityLabels = new Map(Object.entries(organActivityGerman));

export function organActivityTypeLabel(t: UiText, code: string, label: string) {
  const key = activityKey(code);
  const german = organActivityLabels.get(key) ?? germanActivityLabels.get(key);
  return german ? t(`organ.activity.type.${key.replace(/ /g, "_")}`, label, german) : label;
}

export function organTimelineActivityLabel(t: UiText, item: Record<string, unknown>, fallback: string) {
  if (item.sourceOnly === true || item.sourceReported !== true || typeof item.eventType !== "string") return fallback;
  return organActivityTypeLabel(t, item.eventType, fallback);
}

export function organParticipantRoleLabel(t: UiText, code: string, fallback = code) {
  if (code === "builder") return t("organ.participation.builder", fallback, "Orgelbauer");
  if (code === "participant") return t("organ.participation.participant", fallback, "Beteiligte Person oder Organisation");
  return fallback;
}
