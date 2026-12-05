import { useEffect } from "react";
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

export function PublicSourcesGuide() {
  const { locale, t } = useUiLocale();
  const { data, error, retry } = useRecord<SourceCatalogue>("/api/about/sources");
  const indexLabel = t("guide.sources.index", "Source categories", "Quellenkategorien");
  const categoryLinks = data?.categories.map(category => <li key={category.id}>
    <a href={`#${categoryAnchor(category.id)}`}>{category.label[locale]}</a>
  </li>);

  useEffect(() => {
    if (!data) return;
    const anchor = window.location.hash.slice(1);
    if (anchor.startsWith("sources-")) document.getElementById(anchor)?.scrollIntoView();
  }, [data]);

  return <article className="entity-section release-guide sources-guide" aria-labelledby="sources-guide-heading">
    <header className="sources-guide-header">
      <h1 id="sources-guide-heading">{t("guide.sources.title", "Sources used in Navigator", "Quellen des Navigators")}</h1>
      {data && <p>{t("guide.sources.scope", "Each entry describes what the source contributes. Catalogue counts refer to source records in POD {version}.", "Jeder Eintrag erläutert, welche Daten die Quelle beigesteuert hat. Die Katalogzahlen beziehen sich auf die Quelldatensätze in POD {version}.", { version: data.releaseVersion })}</p>}
    </header>

    {error ? <div className="notice error" role="alert">
      <p>{t("guide.sources.error", "The source catalogue could not be loaded.", "Das Quellenverzeichnis konnte nicht geladen werden.")}</p>
      <button type="button" className="secondary" onClick={retry}>{t("guide.sources.retry", "Try again", "Erneut versuchen")}</button>
    </div> : !data ? <LoadingContent kind="rows" label={t("guide.sources.loading", "Loading sources…", "Quellen werden geladen …")} /> : <>
      {data.categories.length > 1 && <nav className="sources-guide-index" aria-label={indexLabel}>
        <ul className="sources-index-wide">{categoryLinks}</ul>
        <details className="sources-index-narrow">
          <summary>{indexLabel}</summary>
          <ul>{categoryLinks}</ul>
        </details>
      </nav>}

      {data.categories.map(category => <section key={category.id} className="release-guide-section sources-guide-category" aria-labelledby={categoryAnchor(category.id)}>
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
