import { useEffect, useState } from "react";
import { Search } from "lucide-react";
import { LoadingContent } from "./LoadingContent";
import { useRecord } from "./usePublicRecord";
import { useUiLocale } from "./uiLocale";
import "./publicSourcesGuide.css";

type LocalizedText = { en: string; de: string };

type SourceCatalogue = {
  releaseVersion: string;
  categories: {
    id: string;
    label: LocalizedText;
    sources: {
      id: string;
      name: LocalizedText;
      purpose: LocalizedText;
      url?: string;
      recordCount?: number;
    }[];
  }[];
};

function categoryAnchor(id: string) {
  return `sources-${id}`;
}

const sourceSearchLimit = 200;

function sourceSearchText(value: string) {
  return value.normalize("NFKD").toLowerCase().replace(/\p{M}/gu, "").replace(/ß/g, "ss")
    .replace(/[^\p{L}\p{N}]+/gu, " ");
}

function currentSourceQuery() {
  return (new URLSearchParams(window.location.search).get("q") ?? "").slice(0, sourceSearchLimit);
}

export function PublicSourcesGuide() {
  const { locale, t } = useUiLocale();
  const { data, error, retry } = useRecord<SourceCatalogue>("/api/about/sources");
  const [query, setQuery] = useState(currentSourceQuery);
  const words = sourceSearchText(query).trim().split(/\s+/u).filter(Boolean);
  const categories = data?.categories ?? [];
  const visibleCategories = words.length ? categories.flatMap(category => {
    const sources = category.sources.filter(source => {
      const titleAndPurpose = sourceSearchText([source.name.en, source.name.de, source.purpose.en, source.purpose.de].join(" "));
      return words.every(word => titleAndPurpose.includes(word));
    });
    return sources.length ? [{ ...category, sources }] : [];
  }) : categories;
  const resultCount = visibleCategories.reduce((total, category) => total + category.sources.length, 0);
  const filterLabel = t("guide.sources.filter", "Filter sources", "Quellen filtern");
  const indexLabel = t("guide.sources.index", "Source categories", "Quellenkategorien");
  const categoryLinks = visibleCategories.map(category => <li key={category.id}>
    <a href={`#${categoryAnchor(category.id)}`}>{category.label[locale]}</a>
  </li>);

  useEffect(() => {
    if (!data) return;
    const anchor = window.location.hash.slice(1);
    if (anchor.startsWith("sources-")) document.getElementById(anchor)?.scrollIntoView();
  }, [data]);

  useEffect(() => {
    function restoreQuery() { setQuery(currentSourceQuery()); }
    window.addEventListener("popstate", restoreQuery);
    return () => window.removeEventListener("popstate", restoreQuery);
  }, []);

  function updateQuery(value: string) {
    setQuery(value);
    const url = new URL(window.location.href);
    if (value) url.searchParams.set("q", value);
    else url.searchParams.delete("q");
    window.history.replaceState(window.history.state, "", url);
  }

  return <article className="entity-section release-guide sources-guide" aria-labelledby="sources-guide-heading">
    <header className="sources-guide-header">
      <h1 id="sources-guide-heading">{t("guide.sources.title", "Sources used in Navigator", "Quellen des Navigators")}</h1>
      {data && <p>{t("guide.sources.scope", "Each entry describes what the source contributes. Catalogue counts refer to source records in POD {version}.", "Jeder Eintrag erläutert, welche Daten die Quelle beigesteuert hat. Die Katalogzahlen beziehen sich auf die Quelldatensätze in POD {version}.", { version: data.releaseVersion })}</p>}
    </header>

    {error ? <div className="notice error" role="alert">
      <p>{t("guide.sources.error", "The source catalogue could not be loaded.", "Das Quellenverzeichnis konnte nicht geladen werden.")}</p>
      <button type="button" className="secondary" onClick={retry}>{t("guide.sources.retry", "Try again", "Erneut versuchen")}</button>
    </div> : !data ? <LoadingContent kind="rows" label={t("guide.sources.loading", "Loading sources…", "Quellen werden geladen …")} /> : <>
      <div className="sources-guide-search" role="search" aria-label={filterLabel}>
        <label className="search-field">
          <Search size={17} aria-hidden="true" />
          <input type="search" aria-label={filterLabel} placeholder={t("guide.sources.filterExample", "Source name or use", "Name oder Verwendung der Quelle")}
            value={query} maxLength={sourceSearchLimit} onChange={event => updateQuery(event.currentTarget.value)} />
        </label>
        {words.length > 0 && <p role="status">{resultCount > 0
          ? t("guide.sources.filterCount", "{count, plural, one {# matching source} other {# matching sources}}",
            "{count, plural, one {# passende Quelle} other {# passende Quellen}}", { count: resultCount })
          : t("guide.sources.filterEmpty", "No matching sources.", "Keine passenden Quellen.")}</p>}
      </div>
      {visibleCategories.length > 1 && <nav className="sources-guide-index" aria-label={indexLabel}>
        <ul className="sources-index-wide">{categoryLinks}</ul>
        <details className="sources-index-narrow">
          <summary>{indexLabel}</summary>
          <ul>{categoryLinks}</ul>
        </details>
      </nav>}

      {visibleCategories.map(category => <section key={category.id} className="release-guide-section sources-guide-category" aria-labelledby={categoryAnchor(category.id)}>
        <h2 id={categoryAnchor(category.id)}>{category.label[locale]}</h2>
        <dl>{category.sources.map(source => {
          const name = source.name[locale];
          return <div key={source.id}>
            <dt>
              {source.url ? <a href={source.url}>{name}</a> : name}
              {source.recordCount !== undefined && <span className="sources-guide-count">{t("guide.sources.recordCount", "{count, plural, one {# source record} other {# source records}}", "{count, plural, one {# Quelldatensatz} other {# Quelldatensätze}}", { count: source.recordCount })}</span>}
            </dt>
            <dd>{source.purpose[locale]}</dd>
          </div>;
        })}</dl>
      </section>)}
    </>}
  </article>;
}
