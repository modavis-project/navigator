import { VenueReport, type VenueEvidence } from "./VenueReport";
import { useEffect, useRef } from "react";
import { ChevronRight, X } from "lucide-react";
import { useUiLocale } from "./uiLocale";
import { mapOrganRecordCount, mapPositionDescription, mapPositionKind, mapPositionTitle } from "./mapPositionPresentation";

export type MapSiteGroupMember = {
  organMdvsId: string;
  venueReport?: VenueEvidence;
  organCode?: string;
  title: string;
  builder?: string;
  dateLabel?: string;
  sourceRecordId?: string;
  locationMdvsId?: string;
  locationLabel?: string;
  placeUrl?: string;
  navigatorUrl: string;
  specification: {
    manuals?: string | number;
    stops?: string | number;
    manualSummary?: string;
    keyAction?: string;
    stopAction?: string;
    windchests?: string;
  };
  lifecycle: {
    state: string;
    label: string;
    year?: number;
    sourceBacked: boolean;
    relationBacked?: boolean;
    relation?: string;
    relatedOrganMdvsId?: string;
    relatedOrganUrl?: string;
  };
};

function MapSiteMemberLink({
  member,
  primary = false,
}: {
  member: MapSiteGroupMember;
  primary?: boolean;
}) {
  const { t } = useUiLocale();
  const identityLabel = [member.dateLabel, member.builder && t("map.member.builder",
    "Associated builder · {name}", "Zugeordneter Orgelbauer · {name}", { name: member.builder })]
    .filter(Boolean)
    .join(" · ");
  const specificationLabels = [
    member.specification.manualSummary,
    !member.specification.manualSummary && member.specification.manuals
      ? t("map.member.manuals", "Manuals · {count}", "Manuale · {count}", {count: member.specification.manuals})
      : "",
    !member.specification.manualSummary && member.specification.stops
      ? t("map.member.stops", "{count} reported stops", "{count} angegebene Register", {count: member.specification.stops})
      : "",
    member.specification.keyAction
      ? t("map.member.keyAction", "Key action · {value}", "Spieltraktur · {value}", {value: member.specification.keyAction})
      : "",
    member.specification.stopAction
      ? t("map.member.stopAction", "Stop action · {value}", "Registertraktur · {value}", {value: member.specification.stopAction})
      : "",
  ].filter(Boolean) as string[];
  return (
    <article
      className={`${primary ? "map-site-group-primary-link " : ""}map-site-member-card`}
    >
      <span className="map-site-member-heading">
        <strong><a href={member.navigatorUrl}>{identityLabel || member.title}</a></strong>
        <i className={`map-site-member-lifecycle is-${member.lifecycle.state}`}>
          {member.lifecycle.state === "documented" && member.lifecycle.label === "Documented instrument"
            ? t("map.member.documented", "Documented instrument", "Dokumentiertes Instrument") : member.lifecycle.label}
        </i>
      </span>
      {identityLabel && <span className="map-site-member-venue"><a href={member.navigatorUrl}>{member.title}</a></span>}
      <VenueReport compact evidence={member.venueReport} />
      {member.locationLabel && (
        <span className="map-site-member-venue">
          {member.placeUrl ? <a href={member.placeUrl}>{member.locationLabel}</a> : member.locationLabel}
        </span>
      )}
      {specificationLabels.length > 0 && (
        <span className="map-site-member-specification" aria-label={t("map.member.specification", "Instrument specification", "Disposition")}>
          {specificationLabels.map((label) => <em key={label}>{label}</em>)}
        </span>
      )}
      <small className="map-site-member-identifier">{member.organMdvsId}</small>
      {primary && (
        <small className="map-site-member-open">
          {t("map.member.open", "Open organ", "Orgel öffnen")} <ChevronRight size={14} aria-hidden="true" />
        </small>
      )}
    </article>
  );
}

export default function MapSiteDrawer({ id, approximate, precision, total, page,
  loading, error, opener, onClose, onRetry, setSiteGroupOffset }: {
  id: string;
  approximate: boolean;
  precision: string;
  total: number | null;
  page: { total: number; offset: number; limit: number; hasPrevious: boolean; hasMore: boolean; items: MapSiteGroupMember[] } | null;
  loading: boolean;
  error: boolean;
  opener: HTMLButtonElement | null;
  onClose: () => void;
  onRetry: () => void;
  setSiteGroupOffset: (offset: number) => void;
}) {
  const { t } = useUiLocale();
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (!opener) return;
    heading.current?.focus({ preventScroll: true });
    heading.current?.closest(".geolibre-map-shell")?.scrollIntoView({ block: "center" });
  }, [opener, id]);
  const member = page?.total === 1 ? page.items[0] : undefined;
  const kind = mapPositionKind(approximate, precision);
  const title = mapPositionTitle(t, kind, total, member?.locationLabel || member?.title);
  const description = mapPositionDescription(t, kind, total, precision);
  const placeUrl = kind === "recorded" && member?.locationLabel ? member.placeUrl : undefined;
  const close = () => {
    const frame = heading.current?.closest(".geolibre-map-shell")?.querySelector("iframe");
    onClose();
    if (opener?.isConnected) {
      opener.focus({ preventScroll: true });
      opener.scrollIntoView({ block: "center" });
    } else frame?.focus({ preventScroll: true });
  };
  return (
    <aside
      id="map-site-group-details"
      className={`map-site-group-inspector is-map-drawer ${kind === "locality" ? "is-fallback" : kind === "source-grid" ? "is-source-grid" : "is-exact"}`}
      aria-live="polite"
      aria-labelledby="map-site-group-title"
      onKeyDown={event => {
        if (event.key === "Escape") {
          event.stopPropagation();
          close();
        }
      }}
    >
      <div className="map-site-group-inspector-head">
        <div>
          <h3 ref={heading} tabIndex={-1} id="map-site-group-title">{placeUrl ? <a href={placeUrl}>{title}</a> : title}</h3>
        </div>
        <button
          type="button"
          className="icon-button"
          onClick={close}
          aria-label={t("map.member.close", "Close map site details", "Standortangaben schließen")}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </div>
      {error && <p role="alert">
        {t("map.siteRecordsError", "Site records could not be loaded.", "Die Standortdatensätze konnten nicht geladen werden.")}
        {" "}<button type="button" className="secondary" onClick={onRetry}>
          {t("map.retry", "Try again", "Erneut versuchen")}
        </button>
      </p>}
      {description && <p>{description}</p>}
      <div className="map-site-group-count">
        {loading
          ? t("map.marker.loadingRecords", "Loading mapped records…", "Kartierte Datensätze werden geladen …")
          : total !== null
            ? mapOrganRecordCount(t, total)
            : t("map.marker.mappedRecords", "Mapped records", "Kartierte Datensätze")}
      </div>
      {!loading && member && (
        <MapSiteMemberLink member={member} primary />
      )}
      {!loading && page && page.total > 1 && (
        <>
          <nav className="map-site-group-members" aria-label={t("map.marker.positionRecords", "Records at this map position", "Datensätze zu dieser Kartenposition")}>
            {page.items.map((member) => (
              <MapSiteMemberLink key={member.organMdvsId} member={member} />
            ))}
          </nav>
          {(page.hasPrevious || page.hasMore) && (
            <div className="map-site-group-pagination" aria-label={t("map.member.pages", "Grouped entity pages", "Seiten zum Standort")}>
              <button
                type="button"
                disabled={!page.hasPrevious}
                onClick={() => setSiteGroupOffset(Math.max(0, page.offset - page.limit))}
              >
                {t("map.browse.previous", "Previous", "Zurück")}
              </button>
              <span>
                {page.offset + 1}–
                {Math.min(page.total, page.offset + page.items.length)}
                {" / "}{page.total}
              </span>
              <button
                type="button"
                disabled={!page.hasMore}
                onClick={() => setSiteGroupOffset(page.offset + page.limit)}
              >
                {t("map.browse.next", "Next", "Weiter")}
              </button>
            </div>
          )}
        </>
      )}
    </aside>
  );
}
