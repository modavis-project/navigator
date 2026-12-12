import {
  publicGetJson,
  type ActorCollectionPage, type EventSummary, type IdentifierResolution,
  type ParticipationRoleReference, type RelatedEntity,
} from "./api";
import { activityLabel } from "./activityLabels";
import type { GraphEvidence, GraphFocus, GraphPage, GraphRecord } from "./connectionTypes";

const enc = encodeURIComponent;
const sourcePage = (id: string) => "/source/" + enc(id);
const actorKind = (organization: boolean) => organization ? "Organisation" : "Person";
const organKind = (de: boolean) => de ? "Orgel" : "Organ";
const sourceKind = (de: boolean) => de ? "Quellenbeleg" : "Source record";
const undated = (de: boolean) => de ? "Undatiert" : "Undated";
const text = (...values: (string | null | undefined)[]) => values.filter(Boolean).join(" · ");

export function recordLayers(focus: GraphFocus, de: boolean) {
  const layers = focus.type === "actor"
    ? [["organs", de ? "Orgeln" : "Organs"], ["musixplora", de ? "Beziehungen in musiXplora" : "musiXplora relationships"]]
    : [["builders", de ? "Orgelbauer und Werkstätten" : "Builders and workshops"], ["places", de ? "Orte" : "Places"],
       ["virtual", de ? "Virtuelle Instrumente" : "Virtual instruments"]];
  return [...layers, ["activities", de ? "Ereignisse" : "Events"], ["transfers", de ? "Versetzungen" : "Relocations"],
    ["sources", de ? "Quellen" : "Sources"]].map(([key, label]) => ({ key, label, search: true }));
}

export async function resolveFocus(id: string, type: GraphFocus["type"], de: boolean, signal: AbortSignal): Promise<GraphFocus> {
  const key = id.startsWith("MDVS:") ? id : "MDVS:ENTY:" + id;
  const item = await publicGetJson<IdentifierResolution>("/api/id/" + enc(key), signal);
  const href = item.pageUrl;
  if (!href || !(type === "actor" ? /^\/(?:people|organizations)\// : /^\/organs\//).test(href)) {
    throw new Error(de ? "Kein passender Eintrag gefunden." : "No matching record found.");
  }
  return {
    id: item.entityMdvsId || item.mdvsId, label: item.title, type, href,
    kind: type === "organ" ? organKind(de) : actorKind(href.startsWith("/organizations/")),
  };
}

interface Attribution {
  date?: string;
  role?: string;
  eventUrl?: string;
  status?: string;
  source: string;
  sourceUrl: string;
  participationRole?: ParticipationRoleReference;
}

interface OrganLink {
  mdvsId: string;
  label: string;
  relatedUrl: string;
  attributions: Attribution[];
}

function attributionWarning(status: string | undefined, de: boolean) {
  if (status === "outside_person_lifetime") return de
    ? "Die Datierung liegt außerhalb der belegten Lebenszeit. Bitte prüfen Sie die Zuschreibung."
    : "The date falls outside the documented lifetime. Check the attribution.";
  if (status === "conflicting_canonical_targets") return de
    ? "Die Kennung in der Quelle verweist auf mehrere Identitäten."
    : "The source identifier points to conflicting identities.";
}

function attributionDetails(attributions: Attribution[], de: boolean) {
  const dated = attributions.find(a => a.date);
  const first = dated ?? attributions[0];
  return {
    edge: dated?.date ?? undated(de),
    detail: first?.participationRole?.labels[de ? "de" : "en"] || first?.role || (de ? "Zuschreibung" : "Attribution"),
    evidence: attributions.map(a => ({
      label: text(a.date || undated(de), a.participationRole?.labels[de ? "de" : "en"] || a.role),
      href: a.eventUrl || a.participationRole?.href,
      detail: text(a.participationRole && a.role !== a.participationRole.labels[de ? "de" : "en"] ? a.role : "", attributionWarning(a.status, de)),
      source: a.source, sourceHref: a.sourceUrl,
    })),
    note: attributions.some(a => a.status) ? (de ? "Zuschreibung überprüfen" : "Check the attribution") : undefined,
  };
}

function organRecord(row: OrganLink, de: boolean): GraphRecord {
  return {
    id: row.mdvsId, label: row.label, kind: organKind(de), href: row.relatedUrl, organ: true,
    ...attributionDetails(row.attributions, de),
  };
}

interface Mention {
  sourceRecordId: string;
  sourceFamily: string;
  sourceIdentifier: string;
  sourcePageUrl: string;
  relatedItems: {label: string; url: string}[];
}

interface Relation {
  id: string;
  mdvsId: string | null;
  nativeId: string;
  label: string | null;
  kind: string | null;
  url: string | null;
  connections: {
    id: string;
    direction: "in" | "out";
    source: string;
    target: string;
    labels: { en: string; de: string } | null;
    term: string | null;
    wording: string | null;
    state: string;
  }[];
}

function relationRecord(row: Relation, de: boolean): GraphRecord {
  const mxp = (id: string) => "https://musixplora.modavis.org/" + (de ? "de" : "en") + "/id/" + enc(id);
  const evidence = row.connections.map(link => ({
    label: link.labels?.[de ? "de" : "en"] || (de ? "Beziehung" : "Relationship"),
    href: link.term || undefined,
    detail: text(link.source + " → " + link.target, link.wording, link.id),
    source: "musiXplora · " + link.source, sourceHref: mxp(link.source),
  }));
  const first = row.connections[0];
  return {
    id: row.id, actor: Boolean(row.mdvsId), label: row.label || "musiXplora · " + row.nativeId,
    kind: row.mdvsId ? actorKind(row.kind === "organization") : sourceKind(de),
    href: row.url || mxp(row.nativeId),
    detail: row.mdvsId ? "musiXplora · " + row.nativeId : (de ? "Nur in der Quelle" : "Source reference"),
    direction: row.connections.every(link => link.direction === first.direction) ? first.direction : undefined,
    edge: evidence[0].label + (evidence.length > 1 ? " +" + (evidence.length - 1) : ""),
    evidence,
    note: !row.mdvsId ? (de ? "Kein eindeutiger Navigator-Eintrag für diese Kennung." : "This identifier has no unique Navigator match.") : undefined,
  };
}

interface EventItem extends Omit<EventSummary, "participants"> {
  source: { id: string; source: string };
  participants: {mdvsId?: string; title: string; role?: string; pageUrl?: string; attributionReview?: {issue?: string}}[];
}

function eventRecord(item: EventItem, focus: GraphFocus, de: boolean): GraphRecord {
  const lang = (_: string, en: string, german: string) => de ? german : en;
  const title = item.sourceOnly ? item.sourceEventType || item.title : activityLabel(lang, item.title, item.type.code);
  const date = item.when.rawExpression || undated(de);
  const evidence: GraphEvidence[] = [{
    label: text(date, title), href: item.pageUrl || undefined,
    source: item.source.source, sourceHref: sourcePage(item.source.id),
  }];
  if (item.subject && focus.type === "actor") evidence.push({
    label: item.subject.title, href: item.subject.pageUrl || undefined, detail: organKind(de),
  });
  const review = item.participants.find(p => p.mdvsId === focus.id && p.attributionReview)?.attributionReview;
  for (const actor of item.participants) {
    evidence.push({
      label: actor.title, href: actor.pageUrl,
      detail: text(actor.role, attributionWarning(actor.attributionReview?.issue, de)),
    });
  }
  for (const role of ["origin", "destination"] as const) {
    const endpoints = item.transferEndpoints?.[role] || [];
    for (const endpoint of endpoints) if (endpoint.title) {
      evidence.push({
        label: endpoint.title, href: endpoint.pageUrl || undefined,
        detail: role === "origin" ? (de ? "Ausgangsort" : "Origin") : (de ? "Zielort" : "Destination"),
      });
    }
  }
  if (item.movement?.mapUrl) evidence.push({ label: de ? "Auf der Karte anzeigen" : "Show on map", href: item.movement.mapUrl });
  return {
    id: item.id, kind: de ? "Ereignis" : "Event", label: title, href: item.pageUrl || undefined,
    edge: date, detail: focus.type === "actor" ? item.subject?.title : item.source.source,
    note: attributionWarning(review?.issue, de), evidence,
  };
}

interface RelatedBundle {
  relatedEntities: (RelatedEntity & {sourceWording?: string; temporalScope?: string; attributions?: Attribution[]})[];
  virtualInstruments: {items: {id: string; title: string; canonicalUrl: string; relationshipState: string}[]};
}

function relatedRecords(bundle: RelatedBundle, layer: string, de: boolean): GraphRecord[] {
  if (layer === "virtual") return bundle.virtualInstruments.items.map(item => {
    const accepted = ["accepted", "accepted_canonical_organ_relation"].includes(item.relationshipState);
    const status = accepted ? (de ? "Zugeordnet" : "Accepted") : (de ? "Vorschlag" : "Suggested");
    return {
      id: item.id, kind: de ? "Virtuelles Instrument" : "Virtual instrument", label: item.title,
      href: item.canonicalUrl, edge: status, derived: !accepted,
      evidence: [{label: status, href: item.canonicalUrl, detail: item.relationshipState}],
    };
  });
  return bundle.relatedEntities
    .filter(x => layer === "places" ? x.entityCategory === "places" : ["people", "organizations", "source-actors"].includes(x.entityCategory || ""))
    .map(item => {
      const place = item.entityCategory === "places";
      const canonical = Boolean(item.mdvsId);
      const kind = place ? (de ? "Ort" : "Place") : canonical
        ? actorKind(item.entityCategory === "organizations") : (de ? "Nennung in der Quelle" : "Source mention");
      const edge = place ? (item.temporalScope === "current" ? (de ? "Aktuell" : "Current")
        : item.temporalScope === "historical" ? (de ? "Historisch" : "Historical") : (de ? "Belegt" : "Recorded"))
        : canonical ? (de ? "Zuschreibung" : "Attribution") : (de ? "Nennung" : "Mention");
      const href = item.entityPageUrl || undefined;
      return {
        id: item.mdvsId || item.id, actor: !place && canonical, label: item.label || item.id,
        kind, href, edge,
        evidence: [{label: item.sourceWording || item.label, href, detail: item.relationship,
          source: item.sourceRecordId || undefined, sourceHref: item.sourceRecordId ? sourcePage(item.sourceRecordId) : undefined}],
        ...(item.attributions?.length ? attributionDetails(item.attributions, de) : {}),
      };
    });
}

// Organ bundles contain just the relationships on one instrument. Actor
// collections and event sets are always filtered and paged by the server.
function localPage(items: GraphRecord[], q: string, offset: number, limit: number): GraphPage {
  const term = q.trim().toLowerCase();
  const matches = term ? items.filter(x => text(x.label, x.id, x.detail, x.edge).toLowerCase().includes(term)) : items;
  return { items: matches.slice(offset, offset + limit), offset, total: matches.length, hasMore: offset + limit < matches.length };
}

export async function fetchRecords(
  focus: GraphFocus, layer: string, page: number, size: number, q: string, de: boolean, signal: AbortSignal,
): Promise<GraphPage> {
  const offset = page * size;
  const search = new URLSearchParams({ q: q.trim(), offset: String(offset), limit: String(size) });
  const id = enc(focus.id);
  if (layer === "activities" || layer === "transfers") {
    search.set("view", "connections");
    search.set(focus.type === "actor" ? "participant" : "subject", focus.id);
    if (layer === "transfers") search.set("type", "transfer");
    const result = await publicGetJson<{items: EventItem[]; total: number}>("/api/events?" + search, signal);
    const items = result.items.map(x => eventRecord(x, focus, de));
    return { items, total: result.total, offset, hasMore: offset + items.length < result.total };
  }
  if (focus.type === "actor") {
    async function collection<T>(name: string, toRecord: (row: T) => GraphRecord, note?: string): Promise<GraphPage> {
      const data = await publicGetJson<ActorCollectionPage<T>>(`/api/actors/${id}/${name}?${search}`, signal);
      return {items: data.items.map(toRecord), total: data.total, offset: data.offset, hasMore: data.hasMore, note};
    }
    if (layer === "organs") return collection<OrganLink>("relationships", x => organRecord(x, de),
      de ? "Jahr der ersten datierten Angabe in der Quellenliste. Weitere Angaben finden Sie beim Eintrag."
        : "Dates show the first dated entry in each source list. Select a record for all attributions.");
    if (layer === "musixplora") return collection<Relation>("musixplora", x => relationRecord(x, de),
      de ? "Die Rollen beziehen sich auf den Ausgangseintrag. Pfeile zeigen die Richtung in der Quelle."
        : "Roles describe the neighbour relative to the starting record. Arrows follow the source direction.");
    if (layer === "sources") return collection<Mention>("mentions", x => ({
      id: x.sourceRecordId, label: text(x.sourceFamily, x.sourceIdentifier), href: x.sourcePageUrl,
      kind: sourceKind(de), edge: de ? "Beleg" : "Evidence",
      evidence: x.relatedItems.map(item => ({label: item.label, href: item.url})),
    }));
  } else {
    if (layer === "sources") {
      const data = await publicGetJson<{items: {id: string; source: string}[]}>(`/api/organs/${id}/sources`, signal);
      return localPage(data.items.map(x => ({
        id: x.id, label: text(x.source, x.id.split(":").pop()), kind: sourceKind(de),
        edge: de ? "Beleg" : "Evidence", href: sourcePage(x.id), evidence: [{label: x.id, href: sourcePage(x.id)}],
      })), q, offset, size);
    }
    if (["builders", "places", "virtual"].includes(layer)) {
      const data = await publicGetJson<RelatedBundle>(`/api/organs/${id}/related?view=connections`, signal);
      return localPage(relatedRecords(data, layer, de), q, offset, size);
    }
  }
  throw new Error(de ? "Unbekannte Beziehung" : "Unknown relationship");
}
