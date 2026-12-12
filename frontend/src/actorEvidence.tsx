import type { CanonicalActorDetail } from "./api";
import { useUiLocale, type UiText } from "./uiLocale";
import "./actorEvidence.css";

type Fact = Record<string, unknown>;
type Relationship = NonNullable<CanonicalActorDetail["relationships"]>[number];

function text(value: unknown): string {
  return typeof value === "number" || typeof value === "string" ? String(value).trim() : "";
}

/** Source wording preserves qualifiers that cannot be reconstructed from a sort key. */
export function actorDateDisplay(date: Fact): string {
  const expression = text(date.display);
  if (expression && typeof date.display === "string") return expression;
  const bounds = [text(date.start), text(date.end)];
  const values = bounds.some(Boolean) ? bounds : [text(date.startYear), text(date.endYear)];
  return [...new Set(values.filter(Boolean))].join(" – ") || expression;
}

function dateLabel(date: Fact, person: boolean, t: UiText): string {
  const kind = text(date.kind).toLowerCase().replace(/^anchetype:/, "").replace(/[- ]/g, "_");
  if (person && kind === "birth") return t("actor.date.birth", "Born", "Geboren");
  if (person && kind === "death") return t("actor.date.death", "Died", "Gestorben");
  switch (kind) {
    case "first_mention": return t("actor.date.firstMention", "First mention", "Erste Erwähnung");
    case "last_mention": return t("actor.date.lastMention", "Last mention", "Letzte Erwähnung");
    case "active":
    case "floruit":
    case "activity_period": return t("actor.date.activity", "Period of activity", "Wirkungszeit");
    case "foundation":
    case "founding": return t("actor.date.founded", "Founded", "Gegründet");
    case "dissolution": return t("actor.date.dissolution", "Dissolved", "Aufgelöst");
    default: return text(date.label) && text(date.label) !== "Documented date"
      ? text(date.label) : t("actor.date.documented", "Recorded date", "Datumsangabe");
  }
}

export function ActorDates({ actor, compact = false }: { actor: CanonicalActorDetail; compact?: boolean }) {
  const { t } = useUiLocale();
  const person = (actor.entityTypeCode || actor.entityType) === "person";
  const groups = new Map<string, Set<string>>();
  for (const date of actor.profile?.dates ?? []) {
    if (date.criticality === "provenance") continue;
    const display = actorDateDisplay(date);
    if (!display) continue;
    const label = dateLabel(date, person, t);
    const values = groups.get(label) ?? new Set<string>();
    values.add(display);
    groups.set(label, values);
  }
  if (!groups.size) return null;
  return <dl className="actor-date-list">
    {[...groups].slice(0, compact ? 4 : undefined).map(([label, values]) => <div key={label}>
      <dt>{label}</dt>
      <dd>{compact && values.size > 2
        ? t("actor.date.several", "{count, number} different dates", "{count, number} unterschiedliche Datumsangaben", { count: values.size })
        : [...values].join(" · ")}</dd>
    </div>)}
  </dl>;
}

export function ActorNames({ actor }: { actor: CanonicalActorDetail }) {
  const { t } = useUiLocale();
  const { names = [], preferredNames = [], variantNames = [] } = actor.profile ?? {};
  const key = (item: Fact) => text(item.mdvsId) || text(item.pageUrl) || text(item.value);
  const forms = new Map([...names, ...preferredNames, ...variantNames].map(item => [key(item), item]));
  if (!forms.size) return null;
  return <div className="actor-profile-block">
    <h4>{t("actor.names.heading", "Recorded names", "Belegte Namensformen")}</h4>
    <div className="research-evidence-list compact">
      {[...forms].map(([id, name]) => {
        const preferred = preferredNames.some(item => key(item) === id);
        const variant = variantNames.some(item => key(item) === id);
        const status = preferred && !variant ? t("actor.names.preferred", "Preferred form", "Bevorzugte Namensform")
          : variant && !preferred ? t("actor.names.variant", "Variant", "Namensvariante") : "";
        const value = text(name.value) || text(name.displayName) || id;
        const url = text(name.pageUrl);
        return <article key={id}><div>
          <strong>{url ? <a href={url}>{value}</a> : value}</strong>
          {(status || text(name.type)) && <span>{[text(name.type), status].filter(Boolean).join(" · ")}</span>}
        </div></article>;
      })}
    </div>
  </div>;
}

export function ActorAttributionNote({ actor }: { actor: CanonicalActorDetail }) {
  const { t } = useUiLocale();
  const count = actor.eventEvidence?.conflictingIdentityCount;
  const boundary = actor.referenceBoundary;
  if (!actor.hasConflictingIdentity && !count) return null;
  return <p className="actor-attribution-note">
    <strong>{t("actor.matches.review", "Uncertain attribution", "Unsichere Zuschreibung")}</strong>{" · "}
    {count ? t("actor.matches.conflicts",
      "{count, plural, one {# event record has an ambiguous link to this profile.} other {# event records have ambiguous links to this profile.}}",
      "{count, plural, one {Bei # Ereigniseintrag ist die Zuordnung zu diesem Profil unklar.} other {Bei # Ereigniseinträgen ist die Zuordnung zu diesem Profil unklar.}}", { count })
      : t("actor.matches.ambiguous", "Some sources may refer to a different person or workshop.", "Einige Quellen könnten sich auf eine andere Person oder Werkstatt beziehen.")}
    {boundary?.kind === "death" && actor.entityType === "person" && <>{" "}
      <a href={boundary.url} target="_blank" rel="noreferrer">{t("actor.matches.reference",
        "Biographical source for {name} (died {year})", "Biografische Quelle zu {name} (gestorben {year})",
        { name: actor.label, year: String(boundary.year) })}</a>.
    </>}
    {" "}{t("actor.matches.explanation", "Check the role and date for each attribution.", "Rolle und Datum sind für jede Zuschreibung einzeln zu prüfen.")}
  </p>;
}

const roleLabelsGerman = {
  builder: "Orgelbau", organ_builder: "Orgelbau", original_builder: "Erbauer", rebuilder: "Umbau",
  construction: "Neubau", "new organ": "Neubau", "new organ in old case": "Neubau im alten Gehäuse",
  rebuild: "Umbau", restoration: "Restaurierung", restorer: "Restaurierung",
  repair: "Reparatur", "maintenance/reparations": "Wartung und Reparatur",
  transfer: "Versetzung", voicing: "Intonation", maintenance: "Wartung", tuning: "Stimmung",
};
const germanRoles = new Map(Object.entries(roleLabelsGerman));

export function RelationshipEvidence({ item }: { item: Relationship }) {
  const { locale, t } = useUiLocale();
  const { attributions = [] } = item;
  if (!attributions.length) return null;
  return <ul className="actor-attribution-list">
    {attributions.map(({ role, date, sourceUrl, source, status, eventUrl }, index) => {
      const roleText = role && locale === "de" ? germanRoles.get(role.toLowerCase()) ?? role : role;
      const credit = roleText?.replace(/_/g, " ") || t("actor.credit.unknown", "Unspecified role", "Rolle nicht angegeben");
      return <li key={index}>
        {eventUrl ? <a href={eventUrl} title={role || undefined}>{[date, credit].filter(Boolean).join(" · ")}</a>
          : <span title={role || undefined}>{credit}</span>}
        <a href={sourceUrl}>{source || t("actor.credit.source", "Source", "Quelle")}</a>
        {status === "conflicting_canonical_targets" && <span className="actor-attribution-warning">
          {t("actor.credit.conflict", "Source identifier linked to several profiles", "Quellenkennung mit mehreren Profilen verknüpft")}
        </span>}
        {status === "outside_person_lifetime" && <span className="actor-attribution-warning">
          {t("actor.credit.lifetime", "Date outside the recorded lifetime", "Datum außerhalb der belegten Lebenszeit")}
        </span>}
      </li>;
    })}
  </ul>;
}
