import { useEffect, useId, useRef, useState, type FormEvent, type MouseEvent } from "react";
import { publicGetJson } from "./api";
import { LoadingContent } from "./LoadingContent";
import type { VocabularyConcept, VocabularyMapping, VocabularyScheme } from "./api";
import { PublicReadError } from "./requestCache";
import "./vocabularyRecords.css";
import { SaveVocabularyTerm } from "./SaveVocabularyTerm";
import { ActivityVocabularyInput, activityMatches, restoreActivityVocabularyDraft, useActivityVocabularyLookup } from "./activityVocabularySearch";
import { OtherVocabularies } from "./vocabularyEdition";
import { UiLocaleOverride, useUiLocale, type UiLocale } from "./uiLocale";

export interface PublicVocabularyRecordsProps {
  schemeId?: string;
  conceptId?: string;
  expectedSchemeId?: string;
  onBack?: () => void;
}

export interface VocabularyReadingQuery {
  q: string;
  offset: number;
  limit: number;
  language?: string;
  displayLanguage?: UiLocale;
  snapshot?: string;
}

type EditionConcept = VocabularyConcept & {
  editionLabels?: Record<string, string>;
  editionDefinitions?: Record<string, string>;
  editionScopeNotes?: Record<string, string>;
  readerHref?: string;
  termUri?: string;
  otherVocabularies?: Parameters<typeof OtherVocabularies>[0]["links"];
};

interface ConceptList {
  items: EditionConcept[];
  total: number;
  offset: number;
  limit: number;
  contentSha256?: string | null;
  languages?: string[];
  languageFilterScope?: string;
}

export type VocabularyRecordData =
  | { kind: "scheme"; scheme: VocabularyScheme; list: ConceptList; contentSha256?: string | null }
  | { kind: "concept"; concept: EditionConcept; contentSha256?: string | null };

interface VocabularySnapshot {
  citation: string;
  contentSha256: string;
  formalRelease: boolean;
  scope: string;
  provenance?: Record<string, unknown>;
}

type ReadJson = <T>(url: string, signal?: AbortSignal) => Promise<T>;
type ReadingFailure = { message: string; status?: number };
const number = (value: number) => value.toLocaleString();
const words = (value: string) => value.replace(/_/g, " ");
const schemePath = (code: string) => `/vocab/${encodeURIComponent(code)}`;
const conceptPath = (concept: VocabularyConcept) => concept.scheme?.code
  ? `${schemePath(concept.scheme.code)}/concepts/${encodeURIComponent(concept.code)}`
  : `/vocab/concepts/${encodeURIComponent(concept.code)}`;

/** Recognized view parameters fail explicitly rather than silently losing a pin. */
export function parseVocabularyReadingQuery(search: string): VocabularyReadingQuery {
  const params = new URLSearchParams(search);
  const allowed = new Set(["q", "offset", "limit", "language_code", "language", "snapshot"]);
  for (const key of params.keys()) {
    if (!allowed.has(key)) throw new PublicReadError(`Unsupported vocabulary view parameter: ${key.slice(0, 60)}`, 400);
    if (params.getAll(key).length !== 1) throw new PublicReadError(`Repeated vocabulary view parameter: ${key}`, 400);
  }
  const q = params.get("q") ?? "";
  if (q.length > 200 || /[\u0000-\u001f\u007f]/.test(q)) throw new PublicReadError("Search text must contain at most 200 characters and no control characters.", 400);
  const integer = (key: string, fallback: number, min: number, max: number) => {
    const raw = params.get(key);
    if (raw === null) return fallback;
    if (!/^\d+$/.test(raw) || !Number.isSafeInteger(Number(raw)) || Number(raw) < min || Number(raw) > max)
      throw new PublicReadError(`${key === "limit" ? "Page size" : "Page offset"} must be an integer from ${min} to ${max}.`, 400);
    return Number(raw);
  };
  const language = params.get("language_code");
  if (language !== null && !/^[A-Za-z0-9-]{1,35}$/.test(language)) throw new PublicReadError("The recorded-label language is invalid.", 400);
  const displayLanguage = params.get("language");
  if (displayLanguage !== null && displayLanguage !== "en" && displayLanguage !== "de") throw new PublicReadError("Choose English or German for the display language.", 400);
  const snapshot = params.get("snapshot");
  if (snapshot !== null && !/^[a-f0-9]{64}$/.test(snapshot)) throw new PublicReadError("The vocabulary snapshot must be an exact SHA-256 value.", 400);
  return { q, offset: integer("offset", 0, 0, 100000), limit: integer("limit", 30, 1, 500),
    ...(language ? { language } : {}), ...(displayLanguage ? { displayLanguage } : {}), ...(snapshot ? { snapshot } : {}) };
}

export function vocabularyReadingHref(path: string, query: VocabularyReadingQuery, patch: Partial<VocabularyReadingQuery> = {}): string {
  const value = { ...query, ...patch };
  const params = new URLSearchParams();
  if (value.q) params.set("q", value.q);
  if (value.offset) params.set("offset", String(value.offset));
  if (value.limit !== 30) params.set("limit", String(value.limit));
  if (value.language) params.set("language_code", value.language);
  if (value.displayLanguage) params.set("language", value.displayLanguage);
  if (value.snapshot) params.set("snapshot", value.snapshot);
  return `${path}${params.size ? `?${params}` : ""}`;
}

function pinned(url: string, snapshot?: string | null) {
  return snapshot ? `${url}${url.includes("?") ? "&" : "?"}snapshot=${encodeURIComponent(snapshot)}` : url;
}

export function safeVocabularyHref(value: unknown): string | null {
  if (typeof value !== "string" || /[\u0000-\u0020\u007f]/.test(value)) return null;
  if (value.startsWith("/") && !value.startsWith("//") && !value.includes("\\")) return value;
  try { const url = new URL(value); return ["http:", "https:"].includes(url.protocol) ? url.href : null; } catch { return null; }
}

export async function loadVocabularyRecord(props: PublicVocabularyRecordsProps, query: VocabularyReadingQuery,
  signal: AbortSignal, get: ReadJson = publicGetJson): Promise<VocabularyRecordData> {
  const active = () => { if (signal.aborted) throw new DOMException("Request cancelled", "AbortError"); };
  if (props.conceptId) {
    const params = new URLSearchParams();
    if (props.expectedSchemeId) params.set("scheme_code", props.expectedSchemeId);
    if (query.snapshot) params.set("snapshot", query.snapshot);
    const response = await get<{ concept: EditionConcept; contentSha256?: string | null }>(
      `/api/vocab/concepts/${encodeURIComponent(props.conceptId)}${params.size ? `?${params}` : ""}`, signal);
    active();
    if (!response.concept || (props.expectedSchemeId && response.concept.scheme?.code !== props.expectedSchemeId))
      throw new PublicReadError("This record is not included in the requested vocabulary.", 404);
    if (query.snapshot && response.contentSha256 !== query.snapshot)
      throw new PublicReadError("The requested vocabulary snapshot is unavailable for this record.", 409);
    return { kind: "concept", ...response };
  }
  if (!props.schemeId) throw new PublicReadError("No vocabulary was selected.", 400);
  const schemes = await get<{ items: VocabularyScheme[] }>("/api/vocab/schemes", signal);
  active();
  const scheme = schemes.items.find(item => item.code === props.schemeId || item.mdvsId === props.schemeId);
  if (!scheme) throw new PublicReadError("This vocabulary is not included in the current dataset.", 404);
  if (scheme.recordKind === "schema_categories" && query.snapshot)
    throw new PublicReadError("Schema categories do not have a governed vocabulary snapshot.", 400);
  const params = new URLSearchParams({ scheme_code: scheme.code, q: query.q, limit: String(query.limit), offset: String(query.offset) });
  if (query.language) params.set("language", query.language);
  if (query.snapshot) params.set("snapshot", query.snapshot);
  const list = await get<ConceptList>(`/api/vocab/concepts?${params}`, signal);
  active();
  if (query.snapshot && list.contentSha256 !== query.snapshot)
    throw new PublicReadError("The requested vocabulary snapshot is unavailable for this scheme.", 409);
  return { kind: "scheme", scheme, list, contentSha256: list.contentSha256 };
}

function useReading<T>(key: string | null, read: (signal: AbortSignal) => Promise<T>) {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{ key: string | null; data?: T; error?: ReadingFailure }>({ key: null });
  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    setState({ key });
    read(controller.signal).then(data => {
      if (!controller.signal.aborted) setState({ key, data });
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setState({ key, error: {
        message: error instanceof Error ? error.message : "The record could not be loaded. Please try again.",
        status: error instanceof PublicReadError ? error.status : undefined,
      } });
    });
    return () => controller.abort();
    // The key includes every route/query input read by this request.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, attempt]);
  return { ...(state.key === key ? state : {}), retry: () => setAttempt(value => value + 1) };
}

function followQuery(event: MouseEvent<HTMLAnchorElement>) {
  if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  updateLocation(event.currentTarget.getAttribute("href") || window.location.pathname);
}

function updateLocation(href: string) {
  const state = { ...window.history.state };
  delete state.activityVocabularyDraft;
  window.history.pushState(state, "", href);
  window.dispatchEvent(new PopStateEvent("popstate", { state: { vocabularyResultsFocus: true } }));
}

function CopyValue({ label, value }: { label: string; value: string }) {
  const { t } = useUiLocale();
  const [status, setStatus] = useState<"copied" | "unavailable">();
  const message = status === "copied" ? t("vocab.copy.done", "Copied.", "Kopiert.")
    : status === "unavailable" ? t("vocab.copy.failed", "Copy unavailable. Select the displayed text to copy it.",
      "Automatisches Kopieren ist nicht verfügbar. Markieren Sie den angezeigten Text, um ihn zu kopieren.") : "";
  return <span className="vr-copy"><button type="button" className="secondary" onClick={async () => {
    try { await navigator.clipboard.writeText(value); setStatus("copied"); }
    catch { setStatus("unavailable"); }
  }}>{label}</button><span role="status">{message}</span></span>;
}

export function VocabularyReadingFailure({ error, path, onRetry }: { error: ReadingFailure; path: string; onRetry: () => void }) {
  const { locale, t } = useUiLocale();
  const ref = useRef<HTMLElement>(null);
  const id = useId();
  useEffect(() => { ref.current?.focus({ preventScroll: true }); }, [error.message]);
  const refusal = error.status === 400 || error.status === 409;
  const heading = refusal ? t("vocab.read.refused", "This vocabulary view is unavailable", "Diese Vokabularansicht ist nicht verfügbar")
    : error.status === 404 ? t("vocab.read.notFound", "Vocabulary record not found", "Vokabulareintrag nicht gefunden")
      : t("vocab.read.unavailable", "Vocabulary could not be loaded", "Vokabular konnte nicht geladen werden");
  const germanDetail = error.status === 400 ? "Mindestens ein Parameter in der Adresse ist ungültig."
    : error.status === 409 ? "Der angeforderte Datenstand ist nicht verfügbar." : "Der Eintrag konnte nicht abgerufen werden.";
  return <section className="vocabulary-reader vr-failure" ref={ref} role="alert" tabIndex={-1} aria-labelledby={id}>
    <p className="eyebrow">{t("vocab.read.label", "Vocabulary reading", "Vokabularansicht")}</p><h1 id={id}>{heading}</h1>
    <p>{locale === "de" ? germanDetail : error.message}</p>
    {refusal && <p>{t("vocab.read.preserved",
      "The requested view has been preserved in the address bar. Open the current record separately to change its filters or snapshot.",
      "Die angeforderte Ansicht bleibt in der Adresszeile erhalten. Öffnen Sie den aktuellen Eintrag separat, um die Filter oder den Datenstand zu ändern.")}</p>}
    <div className="vr-actions">
      {!refusal && error.status !== 404 && <button type="button" className="secondary" onClick={onRetry}>{t("vocab.read.retry", "Try again", "Erneut versuchen")}</button>}
      {refusal && <a href={path}>{t("vocab.read.current", "Open the current record without view parameters", "Aktuellen Eintrag ohne Ansichtsparameter öffnen")}</a>}
      <a href="/vocab">{t("vocab.read.catalogue", "Browse vocabularies", "Vokabulare ansehen")}</a>
    </div>
    {locale === "de" && <details><summary>Technische Details</summary><p lang="en">{error.message}</p></details>}
  </section>;
}

function SnapshotAccess({ scheme, snapshot, reference }: { scheme: string; snapshot?: string | null; reference?: string }) {
  const { locale, t } = useUiLocale();
  const [open, setOpen] = useState(false);
  const url = pinned(`/api/vocab/snapshots/${encodeURIComponent(scheme)}`, snapshot);
  const result = useReading<VocabularySnapshot>(open ? url : null, signal => publicGetJson(url, signal));
  const hash = result.data?.contentSha256 || snapshot;
  return <details className="vr-disclosure" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{t("vocab.snapshot.cite", "Cite and download this bundled snapshot", "Vokabularstand zitieren und herunterladen")}</summary>
    <div className="vr-disclosure-body"><p>{t("vocab.snapshot.scope",
      "Definitions and labels are bundled with the selected POD. This is not a separately published vocabulary release.",
      "Definitionen und Bezeichnungen sind Teil der gewählten POD-Version. Sie bilden keine eigenständige Vokabularveröffentlichung.")}</p>
      {open && !result.data && !result.error && <LoadingContent label={t("vocab.snapshot.loading", "Loading citation and checksum…", "Zitierangabe und Prüfsumme werden geladen …")} />}
      {result.error && <div role="alert"><p>{locale === "en" ? result.error.message : t("vocab.snapshot.failed", "Snapshot metadata could not be loaded.",
        "Die Metadaten dieses Vokabularstands konnten nicht geladen werden.")}</p>
        {![400, 409].includes(result.error.status || 0) && <button type="button" className="secondary" onClick={result.retry}>{t("vocab.snapshot.retry", "Retry snapshot metadata", "Metadaten erneut laden")}</button>}</div>}
      {reference && <div className="vr-citation"><h3>{t("vocab.snapshot.recordReference", "Record reference", "Zitierangabe zum Eintrag")}</h3>
        <p>{reference}</p><CopyValue label={t("vocab.copy.recordReference", "Copy record reference", "Zitierangabe zum Eintrag kopieren")} value={reference} /></div>}
      {result.data && <div className="vr-citation"><h3>{t("vocab.snapshot.reference", "Snapshot citation", "Zitierangabe zum Vokabularstand")}</h3>
        <p>{result.data.citation}</p><CopyValue label={t("vocab.copy.snapshotCitation", "Copy snapshot citation", "Zitierangabe zum Vokabularstand kopieren")} value={result.data.citation} /><p>{result.data.scope}</p></div>}
      {hash && <p className="vr-checksum">{t("vocab.snapshot.checksum", "Content SHA-256", "Inhaltsprüfsumme (SHA-256)")} <code>{hash}</code></p>}
      <div className="vr-actions"><a href={url}>{t("vocab.snapshot.metadata", "Metadata JSON", "Metadaten (JSON)")}</a>{["json", "csv", "ttl", "jsonld"].map(format => <a key={format} href={pinned(`/api/vocab/snapshots/${encodeURIComponent(scheme)}.${format}`, hash)} download>{format === "ttl" ? "SKOS / Turtle" : format.toUpperCase()}</a>)}</div>
      {result.data?.provenance && <dl className="vr-facts">{Object.entries(result.data.provenance).map(([key, value]) => <div key={key}><dt>{key.replace(/([A-Z])/g, " $1")}</dt><dd>{Array.isArray(value) ? value.join(", ") : typeof value === "string" ? value : JSON.stringify(value)}</dd></div>)}</dl>}
    </div>
  </details>;
}

type ActorCategory = Pick<EditionConcept, "code" | "preferredLabel" | "definition">;
const ACTOR_REFERENCE = "/vocab/modavis_entity_types";

function ActorCategoryReference({ categories, query, version, selected, list, resultsId }: {
  categories: ActorCategory[]; query: VocabularyReadingQuery; version?: string | null;
  selected?: EditionConcept; list?: ConceptList; resultsId?: string;
}) {
  const { t } = useUiLocale();
  const headingId = useId();
  const overview = t("vocab.actor.title", "Person and organisation records", "Datensätze zu Personen und Organisationen");
  const content = (category: ActorCategory) => category.code === "person" ? {
    name: t("vocab.actor.person", "Person", "Person"),
    description: t("vocab.actor.personNote", "A record about an individual, such as an organ builder or performer.",
      "Ein Datensatz zu einer einzelnen Person, etwa aus dem Orgelbau oder der Musikpraxis."),
    browse: t("vocab.actor.people", "Browse people", "Personen ansehen"),
  } : {
    name: t("vocab.actor.organisation", "Organisation", "Organisation"),
    description: t("vocab.actor.organisationNote", "A record about an organisation, company or workshop.",
      "Ein Datensatz zu einer Organisation, einem Unternehmen oder einer Werkstatt."),
    browse: t("vocab.actor.organisations", "Browse organisations", "Organisationen ansehen"),
  };
  const detail = selected && content(selected);
  const view = vocabularyReadingHref(selected ? conceptPath(selected) : ACTOR_REFERENCE, query);
  return <article className="vocabulary-reader vr-actor-reference" aria-labelledby={headingId}>
    <nav className="vr-breadcrumbs" aria-label={t("vocab.actor.breadcrumb", "Breadcrumb", "Brotkrumennavigation")}>
      <a href="/vocab">{t("vocab.actor.vocabularies", "Vocabularies", "Vokabulare")}</a>
      {detail ? <><a href={ACTOR_REFERENCE}>{overview}</a><span aria-current="page">{detail.name}</span></>
        : <span aria-current="page">{t("vocab.actor.reference", "Catalogue reference", "Katalogreferenz")}</span>}
    </nav>
    <header className="vr-header"><div>
      <p className="eyebrow">{t("vocab.actor.reference", "Catalogue reference", "Katalogreferenz")}</p>
      <h1 id={headingId}>{detail?.name || overview}</h1>
      <p>{detail?.description || t("vocab.actor.intro",
        "These two record types describe who is represented in Navigator’s actor catalogue.",
        "Diese beiden Datensatzarten zeigen, wer im Akteurskatalog des Navigators erfasst ist.")}</p>
    </div>{version && <div className="vr-version"><strong>POD {version}</strong></div>}</header>
    {selected && detail ? <div className="vr-actions">
      <a className="vr-catalogue-link" href={`/persons?entity_class=${encodeURIComponent(selected.code)}`}>{detail.browse}</a>
      <SaveVocabularyTerm contextKey={view} label="Save category" />
    </div> : <section id={resultsId} tabIndex={-1} className="vr-results" aria-label={overview}>
      {categories.length ? <ul className="vr-category-cards">{categories.map(category => {
        const type = content(category);
        const key = encodeURIComponent(category.code);
        return <li key={category.code}>
          <h2>{type.name}</h2>
          <p>{type.description}</p>
          <div className="vr-actions">
            <a className="vr-catalogue-link" href={`/persons?entity_class=${key}`}>{type.browse}</a>
            <a href={`${ACTOR_REFERENCE}/concepts/${key}`}>
              {t("vocab.actor.categoryDetail", "{name} record type", "Datensatzart „{name}“", { name: type.name })}
            </a>
          </div>
        </li>;
      })}</ul> : <p>{t("vocab.actor.empty", "No record types match this view.", "In dieser Ansicht wurden keine passenden Datensatzarten gefunden.")}</p>}
      {list && (query.q || query.language || list.offset > 0 || list.limit < list.total) &&
        <p><a href={ACTOR_REFERENCE} onClick={followQuery}>{t("vocab.actor.showAll", "Show both record types", "Beide Datensatzarten anzeigen")}</a></p>}
    </section>}
    <details className="vr-disclosure">
      <summary>{t("vocab.actor.data", "Schema and API details", "Schema- und API-Details")}</summary>
      <div className="vr-disclosure-body">
        <dl className="vr-facts"><div><dt>{t("vocab.actor.code", "Schema code", "Schemacode")}</dt><dd><code>modavis_entity_types</code></dd></div>
          {selected && <div><dt>{t("vocab.actor.category", "Type code", "Typcode")}</dt><dd><code>{selected.code}</code></dd></div>}
        </dl>
        <div className="vr-actions">
          <a href={selected
            ? `/api/vocab/concepts/${encodeURIComponent(selected.code)}?scheme_code=modavis_entity_types`
            : "/api/vocab/concepts?scheme_code=modavis_entity_types"}>{t("vocab.actor.json", "View JSON", "JSON ansehen")}</a>
          {selected ? <CopyValue label={t("vocab.actor.copyCode", "Copy category code", "Kategoriecode kopieren")} value={selected.code} />
            : <SaveVocabularyTerm contextKey={view} label="Save catalogue reference" />}
        </div>
      </div>
    </details>
  </article>;
}

export function VocabularySchemeReading({ scheme, list, query, contentSha256, onResultsFocused }: {
  scheme: VocabularyScheme; list: ConceptList; query: VocabularyReadingQuery; contentSha256?: string | null;
  onResultsFocused?: () => void;
}) {
  const isActivity = scheme.code === "modavis_activity_types";
  const [draft, setDraft] = useState(() => isActivity ? restoreActivityVocabularyDraft(query.q) : query.q);
  useEffect(() => setDraft(isActivity ? restoreActivityVocabularyDraft(query.q) : query.q), [isActivity, query.q]);
  const titleId = useId();
  const resultsId = useId();
  useEffect(() => {
    if (!onResultsFocused) return;
    const results = document.getElementById(resultsId);
    results?.focus({ preventScroll: true });
    results?.scrollIntoView({ block: "start", behavior: "instant" });
    onResultsFocused();
  }, [list, resultsId, onResultsFocused]);
  const { locale, t } = useUiLocale();
  const path = isActivity ? "/vocab/activity-types" : scheme.code === "modavis_person_terminology" ? "/vocab/person-terms" : schemePath(scheme.code);
  const matches = useActivityVocabularyLookup(isActivity && Boolean(query.q), contentSha256 || query.snapshot);
  const additionalMatches = activityMatches(matches?.data, query.q, locale)
    .filter(match => match.kind === "wording" || !list.items.some(term => term.preferredLabel === match.title || term.editionLabels?.de === match.title))
    .slice(0, 8);
  const scope = scheme.recordKind === "schema_categories";
  const bound = { ...query, snapshot: contentSha256 || query.snapshot };
  const conceptQuery = { q: "", offset: 0, limit: 30, displayLanguage: query.displayLanguage, snapshot: bound.snapshot };
  if (scope && scheme.code === "modavis_entity_types") return <ActorCategoryReference categories={list.items}
    query={query} version={scheme.version} list={list} resultsId={resultsId} />;
  const total = scope ? scheme.categoryCount : scheme.conceptCount;
  const unit = scope ? "schema categories" : "governed concepts";
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    updateLocation(vocabularyReadingHref(path, bound, { q: draft, offset: 0 }));
  };
  return <article className="vocabulary-reader" aria-labelledby={titleId}>
    <nav className="vr-breadcrumbs" aria-label="Breadcrumb"><a href="/vocab">Vocabularies</a><span aria-current="page">{scope ? "Schema categories" : "Controlled vocabulary"}</span></nav>
    <header className="vr-header"><div><p className="eyebrow">{scope ? "Public schema" : "Controlled vocabulary"}</p><h1 id={titleId}>{scheme.name || scheme.code}</h1><p>{scheme.description || (scope ? "Categories used to organize public records." : "Recorded concepts and definitions in the selected POD.")}</p></div>
      <div className="vr-version"><span>Recorded version</span><strong>{scheme.version || "Not supplied"}</strong>{typeof total === "number" && <span>{number(total)} {unit} · whole {scope ? "category set" : "scheme"}</span>}</div></header>
    <form className="vr-search" role="search" aria-label={`Search ${scope ? "schema categories" : "this vocabulary"}`} method="get" action={path} onSubmit={submit}>
      {isActivity ? <ActivityVocabularyInput name="q" value={draft} onChange={setDraft} snapshot={bound.snapshot}
        label={t("vocab.reader.findTerm", "Find a concept or source term", "Begriff oder Quellenwortlaut suchen")}
        placeholder={t("vocab.reader.matchFields", "Search labels, definitions and source wording", "Benennungen, Definitionen und Quellenwortlaut durchsuchen")} />
        : <label><span>Find a {scope ? "category" : "concept"}</span><input name="q" type="search" value={draft} maxLength={200} onChange={event => setDraft(event.target.value)} placeholder="Search labels, codes and definitions" /></label>}
      <button type="submit">Search</button>
      {(query.q || query.language) && <a href={vocabularyReadingHref(path, bound, { q: "", language: undefined, offset: 0 })} onClick={followQuery}>Clear filters</a>}
    </form>
    <div className="vr-actions"><SaveVocabularyTerm contextKey={vocabularyReadingHref(path, bound)} label="Save vocabulary view" /></div>
    <div className="vr-list-controls">{(list.languages?.length || query.language) ? <label>Recorded label language <select value={query.language || ""} onChange={event => updateLocation(vocabularyReadingHref(path, bound, { language: event.target.value || undefined, offset: 0 }))}><option value="">All recorded languages</option>{[...new Set([...(list.languages || []), ...(query.language ? [query.language] : [])])].map(code => <option key={code} value={code}>{code}</option>)}</select></label> : null}
      <label>Per page <select value={query.limit} onChange={event => updateLocation(vocabularyReadingHref(path, bound, { limit: Number(event.target.value), offset: 0 }))}>{[...new Set([15, 30, 60, 100, query.limit])].sort((a, b) => a - b).map(value => <option key={value} value={value}>{value}</option>)}</select></label></div>
    {query.language && <p className="vr-note">{list.languageFilterScope || "Shows concepts with a retained label in this language. Display titles are not new translations."}</p>}
    <section id={resultsId} tabIndex={-1} className="vr-results" aria-label={t("vocab.reader.results", "Vocabulary results", "Vokabulartreffer")}>
      {additionalMatches.length > 0 && <section className="vr-linked-terms" aria-labelledby={`${resultsId}-additional`}>
        <h2 id={`${resultsId}-additional`}>{t("vocab.reader.additionalMatches", "Matches in the bilingual edition and source wording", "Treffer in der zweisprachigen Ausgabe und im Quellenwortlaut")}</h2>
        <ul className="vr-record-list">{additionalMatches.map(match => <li key={match.href}><article>
          <h3><a href={match.href}>{match.title}</a></h3>
          <p>{match.kind === "concept" ? "Controlled concept" : "Recorded source wording"}
            {match.subtitle && ` · ${match.subtitle}`}{match.count != null && ` · ${number(match.count)} event assertions`}</p>
        </article></li>)}</ul>
      </section>}
      <div className="vr-section-title"><h2>{scope ? "Categories" : "Concepts"}</h2><p role="status">{number(list.total)} matching {unit}{list.items.length > 0 && ` · ${number(list.offset + 1)}–${number(list.offset + list.items.length)} shown`}</p></div>
      {list.items.length === 0 ? <div className="vr-empty"><h3>{list.total > 0 ? "This page is beyond the results" : `No ${scope ? "categories" : "concepts"} match this view`}</h3><p>{list.total > 0 ? "Return to the first page while keeping your search and snapshot." : "Try a shorter label or a concept code, or clear the filters."}</p><a href={vocabularyReadingHref(path, bound, list.total > 0 ? { offset: 0 } : { q: "", language: undefined, offset: 0 })} onClick={followQuery}>{list.total > 0 ? "Go to first page" : "Show all records in this scheme"}</a></div>
        : <ol className="vr-record-list" start={list.offset + 1}>{list.items.map(concept => <li key={concept.mdvsId || concept.code}><article><div className="vr-record-title"><h3><a href={vocabularyReadingHref(concept.readerHref || conceptPath(concept), conceptQuery)}>{concept.editionLabels?.[locale] || concept.preferredLabel || concept.code}</a></h3><code>{concept.code}</code></div><p className="vr-definition">{concept.editionDefinitions?.[locale] || concept.definition || "No definition is included in this snapshot."}</p><div className="vr-label-summary">{[...new Set((concept.labels || []).map(label => label.languageCode).filter(Boolean))].map(code => <span key={code}>{code}</span>)}{concept.recordKind === "schema_category" && <span>Schema category</span>}</div></article></li>)}</ol>}
      {(list.offset > 0 || list.offset + list.items.length < list.total) && <nav className="vr-pagination" aria-label="Vocabulary result pages">{list.offset > 0 && <a rel="prev" href={vocabularyReadingHref(path, bound, { offset: Math.max(0, list.offset - list.limit) })} onClick={followQuery}>Previous page</a>}{list.offset + list.limit < list.total && <a rel="next" href={vocabularyReadingHref(path, bound, { offset: list.offset + list.limit })} onClick={followQuery}>Next page</a>}</nav>}
    </section>
    <details className="vr-disclosure"><summary>Coverage and vocabulary identity</summary><div className="vr-disclosure-body"><dl className="vr-facts"><div><dt>Scheme code</dt><dd><code>{scheme.code}</code></dd></div>{scheme.mdvsId && <div><dt>MDVS identifier</dt><dd><code>{scheme.mdvsId}</code></dd></div>}</dl><p>{scope ? "These categories organize the public schema. They have no independently governed concept identity or vocabulary snapshot." : scheme.mappingCount == null ? "Source-term registry mapping totals are not included. This does not establish that no mappings exist." : `${number(scheme.mappingCount)} registry mappings have qualified occurrence evidence in the public subset. This does not count all authoritative mappings.`}</p></div></details>
    {!scope && <p><a href="/vocab/editions/modavis">Download the bilingual vocabulary edition</a></p>}
    {!scope && scheme.snapshot && <SnapshotAccess scheme={scheme.code} snapshot={contentSha256 || query.snapshot} />}
  </article>;
}

function SourceMapping({ mapping }: { mapping: VocabularyMapping }) {
  const { t } = useUiLocale();
  const term = mapping.sourceTerm;
  const id = term?.mdvsId;
  const href = id == null ? null : `/vocab/source-terms/${encodeURIComponent(String(id))}`;
  const label = term?.rawTerm || term?.normalizedTerm || t("vocab.mapping.unnamed", "Unnamed source term", "Quellenbegriff ohne Bezeichnung");
  const notRecorded = t("vocab.mapping.missing", "Not recorded", "Nicht erfasst");
  return <article className="vr-evidence-item">
    <h3>{href ? <a href={href}>{label}</a> : label}</h3>
    <p>{mapping.mappingKind ? t("vocab.mapping.kind", "{kind} relation", "Beziehungstyp: {kind}", { kind: words(mapping.mappingKind) })
      : t("vocab.mapping.noKind", "Mapping relation not recorded", "Art der Zuordnung nicht erfasst")}
      {mapping.confidence != null && <> · {t("vocab.mapping.confidence", "{value, number, percent} recorded confidence",
        "{value, number, percent} erfasste Zuordnungssicherheit", { value: mapping.confidence })}</>}</p>
    {mapping.scopeNote && <p>{mapping.scopeNote}</p>}
    <dl className="vr-facts">
      <div><dt>{t("vocab.mapping.source", "Source", "Quelle")}</dt><dd>{term?.sourceKey || notRecorded}</dd></div>
      <div><dt>{t("vocab.mapping.field", "Source field", "Quellenfeld")}</dt><dd>{[term?.sourceTable, term?.sourceField].filter(Boolean).join(".") || notRecorded}</dd></div>
      <div><dt>{t("vocab.mapping.termClass", "Term class", "Begriffsklasse")}</dt><dd>{term?.termClass || notRecorded}</dd></div>
      <div><dt>{t("vocab.mapping.context", "Context", "Kontext")}</dt><dd>{mapping.context?.code || notRecorded}</dd></div>
      <div><dt>{t("vocab.mapping.language", "Language", "Sprache")}</dt><dd>{term?.languageCode || notRecorded}</dd></div>
    </dl>
    {mapping.reviewStatus && <p>{t("vocab.mapping.reviewStatus", "Recorded review status", "Erfasster Prüfstatus")}: {mapping.reviewStatus}</p>}
    {mapping.version && <p>{t("vocab.mapping.version", "Mapping version", "Version der Zuordnung")}: {mapping.version}</p>}
    {term?.scopeNote && <p>{t("vocab.mapping.scope", "Source-term scope", "Hinweis zum Quellenwortlaut")}: {term.scopeNote}</p>}
    {mapping.mdvsId && <code>{mapping.mdvsId}</code>}
  </article>;
}

function conceptDisplayLabel(concept: EditionConcept, locale: UiLocale) {
  return concept.editionLabels?.[locale] || concept.preferredLabel || concept.code;
}

export function VocabularyConceptReading({ concept, query, contentSha256 }: { concept: EditionConcept; query: VocabularyReadingQuery; contentSha256?: string | null }) {
  const titleId = useId();
  const { locale, t } = useUiLocale(query.displayLanguage);
  const wordingLocale = query.displayLanguage ?? locale;
  const scope = concept.recordKind === "schema_category";
  const scheme = concept.scheme?.code || "";
  if (scope && scheme === "modavis_entity_types") return <ActorCategoryReference categories={[]}
    query={query} version={concept.datasetVersion || concept.scheme?.version} selected={concept} />;

  const bound = { ...query, snapshot: contentSha256 || query.snapshot };
  const path = conceptPath(concept);
  const reading = { q: "", offset: 0, limit: 30, displayLanguage: query.displayLanguage };
  const href = vocabularyReadingHref(path, reading, { snapshot: bound.snapshot });
  const origin = typeof window === "undefined" ? "" : window.location.origin;
  const pageUrl = `${origin}${href}`;
  const browseUrl = `${origin}${vocabularyReadingHref(concept.readerHref || path, reading)}`;
  const title = conceptDisplayLabel(concept, wordingLocale);
  const titleLanguage = concept.editionLabels?.[wordingLocale] ? wordingLocale : undefined;
  const editionDefinition = concept.editionDefinitions?.[wordingLocale];
  const labels = concept.labels || [];
  const languageCount = new Set(labels.map(label => label.languageCode).filter(Boolean)).size;
  const mappings = concept.sourceTermMappings || [];
  const usage = concept.publicEventUsage;
  const reverse = concept.reverseLinkedGroups || [];
  const external = concept.externalMappings || [];
  const status = concept.status?.label || concept.status?.code || t("vocab.reader.included", "Included in the selected snapshot", "Im ausgewählten Datenstand enthalten");
  const reference = `${concept.preferredLabel || concept.code}. ${concept.scheme?.name || scheme}${concept.scheme?.version ? `, recorded version ${concept.scheme.version}` : ""}. MODAVIS Navigator. ${pageUrl}${contentSha256 ? `. Vocabulary content SHA-256: ${contentSha256}` : ""}`;
  const apiParams = new URLSearchParams();
  if (scheme) apiParams.set("scheme_code", scheme);
  if (bound.snapshot) apiParams.set("snapshot", bound.snapshot);
  const apiHref = `/api/vocab/concepts/${encodeURIComponent(concept.code)}${apiParams.size ? `?${apiParams}` : ""}`;
  return <article className="vocabulary-reader" aria-labelledby={titleId} lang={locale}>
    <nav className="vr-breadcrumbs" aria-label={t("vocab.reader.breadcrumb", "Breadcrumb", "Seitenpfad")}>
      <a href="/vocab">{t("shell.vocabularies", "Vocabularies", "Vokabulare")}</a>
      {scheme && <a href={vocabularyReadingHref(schemePath(scheme), bound)}>{concept.scheme?.name || scheme}</a>}
      <span aria-current="page" lang={titleLanguage}>{title}</span>
    </nav>
    <header className="vr-header">
      <div>
        <p className="eyebrow">{scope ? t("vocab.reader.category", "Schema category", "Schemakategorie")
          : t("vocab.reader.concept", "Controlled vocabulary concept", "Begriff aus dem kontrollierten Vokabular")}</p>
        <h1 id={titleId} lang={titleLanguage}>{title}</h1>
        <p className="vr-lifecycle">{status}{concept.datasetVersion && ` · POD ${concept.datasetVersion}`}</p>
      </div>
      <div className="vr-version"><span>{scope ? t("vocab.reader.schemaVersion", "Schema version", "Schemaversion")
        : t("vocab.reader.version", "Recorded vocabulary version", "Erfasste Vokabularversion")}</span>
        <strong>{concept.scheme?.version || t("vocab.reader.unspecified", "Not supplied", "Nicht angegeben")}</strong>
      </div>
    </header>
    <section className="vr-definition-section"><h2>{t("vocab.reader.definition", "Definition", "Definition")}</h2>
      <p className="vr-definition" lang={editionDefinition ? wordingLocale : undefined}>{editionDefinition || concept.definition
        || t("vocab.reader.noDefinition", "No definition is included in this snapshot.", "Dieser Datenstand enthält keine Definition.")}</p>
      {concept.editionLabels?.de && concept.editionDefinitions?.de && wordingLocale !== "de" && <p lang="de"><strong>{concept.editionLabels.de}</strong> · {concept.editionDefinitions.de}</p>}
      {concept.editionLabels?.en && concept.editionDefinitions?.en && wordingLocale === "de" && <p lang="en"><strong>{concept.editionLabels.en}</strong> · {concept.editionDefinitions.en}</p>}
      {concept.editionScopeNotes && <details className="vr-disclosure"><summary>{t("vocab.reader.scope", "Scope note", "Hinweis zum Gebrauch")}</summary>
        <p lang={concept.editionScopeNotes[wordingLocale] ? wordingLocale : "en"}>{concept.editionScopeNotes[wordingLocale] || concept.editionScopeNotes.en}</p>
        {wordingLocale !== "de" && concept.editionScopeNotes.de && <p lang="de">{concept.editionScopeNotes.de}</p>}
      </details>}
    </section>
    {usage && <section className="vr-usage-summary">
      <h2>{t("vocab.reader.linkedEvents", "Linked public events", "Verknüpfte öffentliche Ereignisse")}</h2>
      <p>{t("vocab.reader.eventAssertionCount",
        "{count, plural, =0 {No event assertions are linked to this concept in POD {version}.} one {# mapped event assertion in POD {version}.} other {# mapped event assertions in POD {version}.}}",
        "{count, plural, =0 {Im POD {version} sind keine Ereignisbelege mit diesem Begriff verknüpft.} one {# zugeordneter Ereignisbeleg im POD {version}.} other {# zugeordnete Ereignisbelege im POD {version}.}}",
        { count: usage.occurrenceCount, version: concept.datasetVersion || "" })}</p>
      {usage.occurrenceCount > 0 && <a href={`/events?concept=${encodeURIComponent(concept.code)}`}>
        {t("vocab.reader.openLinkedEvents", "{count, plural, one {View linked event} other {View all # linked events}}",
          "{count, plural, one {Verknüpftes Ereignis ansehen} other {Alle # verknüpften Ereignisse ansehen}}", { count: usage.occurrenceCount })}
      </a>}
    </section>}
    <OtherVocabularies links={concept.otherVocabularies} language={wordingLocale} />
    <div className="vr-actions">
      <SaveVocabularyTerm contextKey={href} label={scope ? "Save category" : "Save term"} />
      <CopyValue label={scope ? t("vocab.copy.categoryCode", "Copy category code", "Kategoriecode kopieren")
        : t("vocab.copy.identifier", "Copy identifier", "Kennung kopieren")} value={concept.mdvsId || concept.code} />
      {concept.termUri && <CopyValue label={t("vocab.copy.termUri", "Copy term URI", "Begriffs-URI kopieren")} value={concept.termUri} />}
      <CopyValue label={t("vocab.copy.pageLink", "Copy page link", "Seitenlink kopieren")} value={browseUrl} />
      {bound.snapshot && <CopyValue label={t("vocab.copy.snapshotLink", "Copy snapshot link", "Link zu diesem Datenstand kopieren")} value={pageUrl} />}
      <a href={apiHref}>{t("vocab.reader.recordJson", "Record JSON", "Datensatz als JSON")}</a>
      {scheme === "modavis_activity_types" && Boolean(usage?.occurrenceCount) &&
        <a href={`/use-cases/research-workbench?view=terms&mode=activities&concept=${encodeURIComponent(concept.code)}`}>
          {t("vocab.reader.research", "Research source occurrences", "Vorkommen in den Quellen untersuchen")}
        </a>}
    </div>
    <section className="vr-reading-guide">
      <h2>{scope ? t("vocab.reader.categoryHelp", "How to read this category", "Zur Einordnung dieser Kategorie")
        : t("vocab.reader.conceptHelp", "How to read this concept", "Zur Einordnung dieses Begriffs")}</h2>
      <p>{scope ? t("vocab.reader.categoryScope",
        "This is a record category used by the public catalogue. It is separate from the governed terminology and has no newly assigned concept identifier.",
        "Der öffentliche Katalog verwendet diese Kategorie für Datensätze. Sie gehört nicht zur kontrollierten Terminologie und hat keine eigene Begriffskennung.")
        : t("vocab.reader.conceptScope",
          "The definition and labels below are retained from the selected POD. Source-term mappings and documented-event mappings describe different evidence and are shown separately. A matching word alone does not establish equivalence.",
          "Die nachfolgenden Bezeichnungen stammen aus der gewählten POD-Version. Übersetzungen aus der Vokabularausgabe können in der Kopfzeile erscheinen. Zuordnungen von Quellenbegriffen und Zuordnungen von Ereignisbelegen werden getrennt angezeigt. Ein übereinstimmender Wortlaut allein belegt keine Gleichbedeutung.")}</p>
    </section>
    <section className="vr-labels">
      <div className="vr-section-title">
        <h2>{t("vocab.reader.recordedLabels", "Recorded labels and languages", "Im POD erfasste Bezeichnungen und Sprachen")}</h2>
        <p>{t("vocab.reader.labelCount", "{count, plural, one {# label} other {# labels}}", "{count, plural, one {# Bezeichnung} other {# Bezeichnungen}}", { count: labels.length })}
          {" · "}{t("vocab.reader.languageCount", "{count, plural, one {# recorded language code} other {# recorded language codes}}",
            "{count, plural, one {# erfasster Sprachcode} other {# erfasste Sprachcodes}}", { count: languageCount })}</p>
      </div>
      {labels.length ? <ul>{labels.map((label, index) => <li key={`${label.id || index}:${label.languageCode}:${label.label}`}>
        <div><strong lang={label.languageCode || undefined}>{label.label || t("vocab.reader.noLabelText", "Label text not included", "Bezeichnung nicht enthalten")}</strong>
          <span>{label.labelTypeId === 4 ? t("vocab.reader.fullLabel", "Recorded full label", "Erfasste Langform")
            : t("vocab.reader.label", "Recorded label", "Erfasste Bezeichnung")}
            {label.label === title && <> · {t("vocab.reader.labelIsTitle", "used as this page’s title", "als Seitentitel verwendet")}</>}
          </span></div>
        <div><span>{label.languageEndonym || label.languageName || t("vocab.reader.noLanguage", "Language not recorded", "Sprache nicht erfasst")}</span>
          {label.languageCode && <code>{label.languageCode}</code>}</div>
      </li>)}</ul> : <p>{t("vocab.reader.noLabels", "No separate language-label records are included for this entry.", "Für diesen Eintrag sind keine gesonderten Sprachbezeichnungen erfasst.")}</p>}
    </section>
    {!scope && <details className="vr-disclosure">
      <summary>{t("vocab.reader.sourceMappings", "Source-term registry mappings", "Zuordnungen zum Quellenwortlaut")} <span>{concept.sourceMappingCount == null
        ? t("vocab.reader.noCount", "Count not included", "Anzahl nicht enthalten")
        : t("vocab.reader.publicMappingCount", "{count, number} in the public subset", "{count, number} in der öffentlichen Auswahl", { count: concept.sourceMappingCount })}</span></summary>
      <div className="vr-disclosure-body">
        <p>{concept.mappingEvidenceScope || t("vocab.reader.mappingScope",
          "Mappings retain their source term and context. This public view is a bounded subset of the authoritative registry.",
          "Die Zuordnungen weisen den Quellenwortlaut und seinen Kontext aus. Diese Ansicht zeigt einen Ausschnitt aus dem öffentlichen Register.")}</p>
        {mappings.length ? mappings.map((mapping, index) => <SourceMapping key={mapping.mdvsId || index} mapping={mapping} />)
          : <p>{concept.sourceMappingCount == null ? t("vocab.reader.mappingsNotIncluded",
            "Registry evidence is not included in this snapshot. Absence here does not establish that no mappings exist.",
            "Dieser Datenstand enthält keine Registerbelege. Aus ihrem Fehlen lässt sich nicht schließen, dass es keine Zuordnungen gibt.")
            : t("vocab.reader.noQualifiedMappings",
              "No registry mappings have qualified occurrence evidence in this public subset. Unlinked historical mappings remain outside this view.",
              "Diese öffentliche Auswahl enthält keine Registerzuordnungen mit ausgewiesenen Vorkommensbelegen. Historische Zuordnungen ohne Belegverknüpfung sind hier nicht enthalten.")}</p>}
        {concept.sourceMappingCount != null && concept.sourceMappingCount > mappings.length &&
          <p>{t("vocab.reader.mappingRange",
            "Showing {shown, number} of {total, number} reported mappings. The record JSON retains the supplied evidence.",
            "Angezeigt werden {shown, number} von {total, number} erfassten Zuordnungen. Der JSON-Datensatz enthält die überlieferten Belege.",
            { shown: mappings.length, total: concept.sourceMappingCount })}</p>}
      </div>
    </details>}
    {usage && <details className="vr-disclosure">
      <summary>{t("vocab.reader.publicUsage", "Public event usage", "Verwendung in öffentlichen Ereignisdatensätzen")} <span>{t("vocab.reader.usageCount",
        "{count, plural, one {# event assertion} other {# event assertions}}",
        "{count, plural, one {# Ereignisbeleg} other {# Ereignisbelege}}", { count: usage.occurrenceCount })}</span></summary>
      <div className="vr-disclosure-body">
        <p>{usage.scope}</p>
        <p>{t("vocab.reader.usageGroups",
          "{count, number} assertions in {groups, number} source-wording and mapping groups. Repeated reports can describe the same historical activity.",
          "{count, number} Angaben in {groups, number} Gruppen nach Quellenwortlaut und Zuordnung. Mehrere Angaben können dieselbe historische Tätigkeit beschreiben.",
          { count: usage.occurrenceCount, groups: usage.groupCount })}</p>
        {usage.groups.map((group, index) => <article className="vr-evidence-item" key={`${group.sourceKey}:${group.sourceWording}:${index}`}>
          <h3>{group.sourceWording || t("vocab.reader.noSourceWording", "Source wording not recorded", "Quellenwortlaut nicht erfasst")}</h3>
          <p>{group.sourceKey} · {group.mappingKind} · {t("vocab.reader.groupCounts",
            "{count, number} assertions · {sources, number} source records",
            "{count, number} Angaben · {sources, number} Quelldatensätze", { count: group.occurrenceCount, sources: group.sourceRecordCount })}</p>
          <div className="vr-actions">{group.eventUrls.map((url, eventIndex) => safeVocabularyHref(url) && <a key={url} href={safeVocabularyHref(url)!}>
            {t("vocab.reader.eventEvidence", "Event evidence {number, number}", "Ereignisbeleg {number, number}", { number: eventIndex + 1 })}
          </a>)}</div>
        </article>)}
        {usage.groupsLimited && <p>{t("vocab.reader.usageRange",
          "Showing {shown, number} of {total, number} groups, with bounded event examples. Totals cover all groups.",
          "Angezeigt werden {shown, number} von {total, number} Gruppen mit ausgewählten Ereignisbeispielen. Die Gesamtzahlen beziehen sich auf alle Gruppen.",
          { shown: usage.groups.length, total: usage.groupCount })}</p>}
      </div>
    </details>}
    {reverse.length > 0 && <details className="vr-disclosure">
      <summary>{t("vocab.reader.reverse", "Reverse-linked evidence", "Belege mit Verweis auf diesen Begriff")} <span>{t("vocab.reader.reverseGroups",
        "{count, plural, one {# group} other {# groups}}", "{count, plural, one {# Gruppe} other {# Gruppen}}",
        { count: concept.reverseLinkedGroupTotal ?? reverse.length })}</span></summary>
      <div className="vr-disclosure-body">
        <p>{t("vocab.reader.reverseScope",
          "Groups summarize retained evidence using this term. Item, source-record and linked-entity counts have separate meanings.",
          "Die Gruppen fassen die überlieferten Belege zu diesem Begriff zusammen. Die Zahlen für Einträge, Quelldatensätze und verknüpfte Entitäten zählen Verschiedenes.")}</p>
        {reverse.map((group, index) => <article className="vr-evidence-item" key={index}>
          <h3>{group.sourceGroup || t("vocab.reader.sourceGroupMissing", "Source group not included", "Quellengruppe nicht enthalten")}</h3>
          <p>{group.itemKind || t("vocab.reader.evidence", "Evidence", "Beleg")}</p>
          <dl className="vr-facts">
            <div><dt>{t("vocab.reader.items", "Items", "Einträge")}</dt><dd>{group.itemCount == null ? t("vocab.reader.notIncluded", "Not included", "Nicht enthalten") : number(group.itemCount)}</dd></div>
            <div><dt>{t("vocab.reader.sourceRecords", "Source records", "Quelldatensätze")}</dt><dd>{group.sourceRecordCount == null ? t("vocab.reader.notIncluded", "Not included", "Nicht enthalten") : number(group.sourceRecordCount)}</dd></div>
            <div><dt>{t("vocab.reader.linkedEntities", "Linked entities", "Verknüpfte Entitäten")}</dt><dd>{group.subjectCount == null ? t("vocab.reader.notIncluded", "Not included", "Nicht enthalten") : number(group.subjectCount)}</dd></div>
          </dl>
        </article>)}
        {concept.reverseLinkedGroupsLimited && <p>{t("vocab.reader.reverseRange",
          "Showing {shown, number} groups; the reported total is {total, number}.",
          "Angezeigt werden {shown, number} von insgesamt {total, number} erfassten Gruppen.",
          { shown: reverse.length, total: concept.reverseLinkedGroupTotal ?? reverse.length })}</p>}
      </div>
    </details>}
    {!scope && <details className="vr-disclosure">
      <summary>{t("vocab.reader.external", "External vocabulary connections", "Verknüpfungen zu externen Vokabularen")} <span>{concept.externalMappingCount == null
        ? t("vocab.reader.coverageMissing", "Coverage not included", "Abdeckung nicht ausgewiesen")
        : t("vocab.reader.externalCount", "{count, number} reported", "{count, number} erfasst", { count: concept.externalMappingCount })}</span></summary>
      <div className="vr-disclosure-body">{external.length ? external.map((mapping, index) => {
        const uri = String(mapping.externalUri || mapping.uri || "");
        const safe = safeVocabularyHref(uri);
        return <article className="vr-evidence-item" key={index}>
          <h3>{String(mapping.externalScheme || mapping.scheme || t("vocab.reader.externalVocabulary", "External vocabulary", "Externes Vokabular"))}</h3>
          <p>{String(mapping.mappingKind || mapping.mappingType || t("vocab.reader.relationMissing", "Relation not recorded", "Beziehung nicht erfasst"))}</p>
          {safe ? <a href={safe} target="_blank" rel="noreferrer">{uri}</a>
            : <code>{uri || t("vocab.reader.targetMissing", "Target URI not included", "Ziel-URI nicht enthalten")}</code>}
        </article>;
      }) : <p>{concept.externalMappingCount == null ? t("vocab.reader.externalUnspecified",
        "External mapping evidence is not included in this public snapshot. No equivalence can be inferred from its absence.",
        "Dieser öffentliche Datenstand enthält keine Belege für externe Zuordnungen. Aus ihrem Fehlen lässt sich keine Gleichbedeutung ableiten.")
        : t("vocab.reader.externalEmpty", "No external mappings are recorded in the supplied public subset.",
          "In der vorliegenden öffentlichen Auswahl sind keine externen Zuordnungen erfasst.")}</p>}</div>
    </details>}
    <details className="vr-disclosure">
      <summary>{t("vocab.reader.identity", "Identity and lifecycle", "Kennungen und Status")}</summary>
      <div className="vr-disclosure-body"><dl className="vr-facts">
        <div><dt>{scope ? t("vocab.reader.categoryCode", "Category code", "Kategoriecode")
          : t("vocab.reader.conceptCode", "Concept code", "Begriffscode")}</dt><dd><code>{concept.code}</code></dd></div>
        <div><dt>{t("vocab.reader.identifier", "MDVS identifier", "MDVS-Kennung")}</dt>
          <dd>{concept.mdvsId ? <code>{concept.mdvsId}</code> : t("vocab.reader.noIdentifier", "Not assigned in this snapshot", "In diesem Datenstand nicht vergeben")}</dd></div>
        <div><dt>{t("vocab.reader.scheme", "Scheme", "Vokabularschema")}</dt>
          <dd><code>{scheme || t("vocab.reader.notIncluded", "Not included", "Nicht enthalten")}</code></dd></div>
        <div><dt>{t("vocab.reader.lifecycle", "Lifecycle", "Status")}</dt><dd>{status}</dd></div>
        {concept.status?.code && <div><dt>{t("vocab.reader.lifecycleCode", "Lifecycle code", "Statuscode")}</dt><dd><code>{concept.status.code}</code></dd></div>}
        {(concept.status?.id ?? concept.statusId) != null &&
          <div><dt>{t("vocab.reader.lifecycleId", "Lifecycle ID", "Statuskennung")}</dt><dd>{concept.status?.id ?? concept.statusId}</dd></div>}
        {concept.status?.description && <div><dt>{t("vocab.reader.lifecycleNote", "Lifecycle note", "Hinweis zum Status")}</dt><dd>{concept.status.description}</dd></div>}
        <div><dt>{t("vocab.reader.hierarchy", "Hierarchy", "Hierarchie")}</dt>
          <dd>{concept.parentId == null ? t("vocab.reader.parentMissing", "No parent relation is included in this snapshot", "Dieser Datenstand enthält keine Beziehung zu einem Oberbegriff")
            : t("vocab.reader.parentId", "Recorded parent ID: {id}", "Erfasste Kennung des Oberbegriffs: {id}", { id: concept.parentId })}</dd></div>
        {concept.validFrom && <div><dt>{t("vocab.reader.validFrom", "Valid from", "Gültig ab")}</dt><dd>{concept.validFrom}</dd></div>}
        {concept.validTo && <div><dt>{t("vocab.reader.validTo", "Valid until", "Gültig bis")}</dt><dd>{concept.validTo}</dd></div>}
      </dl></div>
    </details>
    {!scope && scheme ? <SnapshotAccess scheme={scheme} snapshot={contentSha256 || query.snapshot} reference={reference} /> : <section className="vr-citation"><h2>Reference this category</h2><p>{reference}</p><CopyValue label="Copy reference" value={reference} /></section>}
  </article>;
}

export function PublicVocabularyRecords(props: PublicVocabularyRecordsProps) {
  const [navigation, setNavigation] = useState<PopStateEvent | null>(null);
  useEffect(() => {
    window.addEventListener("popstate", setNavigation);
    return () => window.removeEventListener("popstate", setNavigation);
  }, []);
  const search = typeof window === "undefined" ? "" : window.location.search;
  const path = typeof window === "undefined" ? (props.schemeId ? schemePath(props.schemeId) : "/vocab") : window.location.pathname;
  let query: VocabularyReadingQuery | undefined;
  let invalid: ReadingFailure | undefined;
  try {
    const params = new URLSearchParams(search);
    const resource = params.get("resource");
    if (props.expectedSchemeId === "modavis_activity_types" && props.conceptId?.startsWith("activitype:")
        && params.getAll("tab").length === 1 && params.getAll("resource").length === 1 && params.get("tab") === "export"
        && resource === `https://w3id.org/modavis/vocab/event-type/${props.conceptId}`) {
      params.delete("tab");
      params.delete("resource");
    }
    query = parseVocabularyReadingQuery(params.toString());
  } catch (error) { invalid = { message: (error as Error).message, status: 400 }; }
  const { locale, t } = useUiLocale(query?.displayLanguage);
  const key = query ? JSON.stringify([props.schemeId, props.conceptId, props.expectedSchemeId, query]) : null;
  const result = useReading<VocabularyRecordData>(key, signal => loadVocabularyRecord(props, query!, signal));
  const data = result.data;
  const pageTitle = data?.kind === "concept" ? conceptDisplayLabel(data.concept, query?.displayLanguage ?? locale)
    : data?.scheme.name || data?.scheme.code || t("vocab.read.label", "Vocabulary reading", "Vokabularansicht");
  useEffect(() => {
    document.title = `${pageTitle} | MODAVIS Navigator`;
  }, [pageTitle]);
  if (invalid || result.error) return <VocabularyReadingFailure error={invalid || result.error!} path={path} onRetry={result.retry} />;
  if (!data || !query) return <section className="vocabulary-reader vr-loading">
    <h1>{props.conceptId ? t("vocab.read.record", "Vocabulary record", "Vokabulareintrag") : t("vocab.read.vocabulary", "Vocabulary", "Vokabular")}</h1>
    <LoadingContent kind={props.conceptId ? "article" : "rows"} label={props.conceptId
      ? t("vocab.read.loadingRecord", "Loading the requested record and its evidence…", "Eintrag und zugehörige Belege werden geladen …")
      : t("vocab.read.loadingScheme", "Loading the requested vocabulary and matching records…", "Vokabular und passende Einträge werden geladen …")} />
  </section>;
  const focusResults = navigation && !navigation.isTrusted && navigation.state?.vocabularyResultsFocus === true;
  const reader = data.kind === "scheme"
    ? <VocabularySchemeReading scheme={data.scheme} list={data.list} query={query} contentSha256={data.contentSha256}
        onResultsFocused={focusResults ? () => setNavigation(null) : undefined} />
    : <VocabularyConceptReading concept={data.concept} query={query} contentSha256={data.contentSha256} />;
  return query.displayLanguage ? <UiLocaleOverride locale={query.displayLanguage}>{reader}</UiLocaleOverride> : reader;
}
