import { useEffect, useState } from "react";
import { ActorCollectionPage, CanonicalActorDetail, fetchActorCollection } from "./api";
import { useUiLocale } from "./uiLocale";
import { LoadingContent } from "./LoadingContent";
import { RelationshipEvidence } from "./actorEvidence";

/** Cancel stale requests and never show a previous query's page as the current result. */
export function useActorCollection<T>(url: string | undefined, query: string, page: number) {
  const [result, setResult] = useState<{ key: string; data?: ActorCollectionPage<T>; error?: string }>();
  const [attempt, setAttempt] = useState(0);
  const key = JSON.stringify([url, query, page, attempt]);
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      fetchActorCollection<T>(url, query, page, controller.signal)
        .then((data) => { if (!controller.signal.aborted) setResult({ key, data }); })
        .catch(() => { if (!controller.signal.aborted) setResult({ key, error: "Unable to load records. Please try again." }); });
    }, query ? 250 : 0);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [key, url, query, page]);
  return {
    data: result?.key === key ? result.data : undefined,
    error: result?.key === key ? result.error : undefined,
    loading: Boolean(url) && (result?.key !== key || (!result?.data && !result?.error)),
    retry: () => setAttempt((value) => value + 1),
  };
}

export function ActorRelationshipPages({ actor }: { actor: CanonicalActorDetail }) {
  type Relationship = NonNullable<CanonicalActorDetail["relationships"]>[number];
  const { t, formatNumber } = useUiLocale();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const { data, loading, error, retry } = useActorCollection<Relationship>(
    open ? actor.collectionDelivery?.relationshipsUrl : undefined, query, page,
  );
  const total = actor.publicProfile?.relationshipCount ?? 0;
  return <details className="actor-compact-details" onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary>{t("actor.organs.heading", "Associated organs · {count, number}", "Verknüpfte Orgeln · {count, number}", { count: total })}</summary>
    {open && <>
      <p className="muted">{t("actor.organs.scope", "Each organ record appears once. Sources may describe different roles or interventions.",
        "Jeder Orgeldatensatz erscheint einmal. Die Quellen können unterschiedliche Rollen oder Arbeiten an der Orgel belegen.")}</p>
      <label className="actor-mention-search"><span>{t("actor.organs.search", "Search associated organs", "Verknüpfte Orgeln durchsuchen")}</span>
        <div><input value={query} maxLength={200} onChange={(event) => { setQuery(event.target.value); setPage(0); }} placeholder={t("actor.organs.placeholder", "Organ name or identifier", "Orgelname oder Kennung")} /></div>
      </label>
      {loading && <LoadingContent label={t("actor.organs.loading", "Loading associations…", "Verknüpfungen werden geladen …")} />}
      {error && <p role="alert">{t("actor.organs.error", "Could not load associated organs.", "Verknüpfte Orgeln konnten nicht geladen werden.")} <button type="button" className="secondary" onClick={retry}>{t("actor.organs.retry", "Try again", "Erneut versuchen")}</button></p>}
      {data && <>
        <p role="status">{t("actor.organs.count", "{matches, number} of {total, number} organ records", "{matches, number} von {total, number} Orgeldatensätzen", { matches: data.total, total })}{data.items.length > 0 && ` · ${formatNumber(data.offset + 1)}–${formatNumber(data.offset + data.items.length)}`}</p>
        {(page > 0 || data.hasMore) && <nav className="catalog-pagination" aria-label={t("actor.organs.pages", "Associated organ pages", "Seiten der verknüpften Orgeln")}>
          <button type="button" className="secondary" disabled={page === 0} onClick={() => setPage(page - 1)}>{t("actor.organs.previous", "Previous", "Zurück")}</button>{" "}
          <button type="button" className="secondary" disabled={!data.hasMore} onClick={() => setPage(page + 1)}>{t("actor.organs.next", "Next", "Weiter")}</button>
        </nav>}
        <div className="actor-relationship-entity-list">
          {data.items.map((item) => <article key={item.id}>
            <a className="actor-relationship-entity-link" href={item.relatedUrl || item.entityPageUrl || undefined}>
              <span><strong>{item.relatedLabel || item.label}</strong>
                <small>{item.relatedMdvsId || item.mdvsId} {item.assertionCount != null
                  ? t("actor.organs.assertions", "· {count, plural, one {# builder attribution} other {# builder attributions}}", "· {count, plural, one {# Orgelbauerzuschreibung} other {# Orgelbauerzuschreibungen}}", { count: item.assertionCount })
                  : item.evidenceSummary}</small></span>
              <span className="actor-relationship-entity-action">{t("actor.organs.open", "Open organ", "Orgel öffnen")}</span>
            </a>
            <RelationshipEvidence item={item} />
          </article>)}
        </div>
        {data.total === 0 && <p className="muted">{t("actor.organs.empty", "No associated organs match this search.", "Keine verknüpften Orgeln für diese Suche gefunden.")}</p>}
      </>}
    </>}
  </details>;
}
