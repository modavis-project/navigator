import type { CrossLink, GraphEvidence, GraphFocus, GraphNode, GraphPage, GraphRecord } from "./connectionTypes";

export const networkModes = ["shared", "joint", "earlier", "later"] as const;
export type Mode = typeof networkModes[number];
export const buckets = ["1", "2", "3-4", "5+"] as const;

export function isNetwork(layer: string): layer is Mode {
  return networkModes.some(m => m === layer);
}

export type Selection = {
  layer: string;
  page: number;
  q: string;
  kind: string;
  bucket: string;
  cross: boolean;
  other: string;
  selected: string;
  list: boolean;
  snapshot: string;
  assessment: string;
};

export function readSelection(params: URLSearchParams, fallback: string): Selection {
  const get = (key: string) => params.get(key) || "";
  const layer = get("layer") || fallback;
  const network = isNetwork(layer);
  const other = network ? get("other") : "";
  const page = Number(get("page"));
  return {
    layer, page: Number.isSafeInteger(page) && page >= 0 && page <= 100000 ? page : 0,
    q: get("find").slice(0,100),
    kind: network && !other && ["person", "organization"].includes(get("kind")) ? get("kind") : "",
    bucket: network && !other && buckets.some(b => b === get("bucket")) ? get("bucket") : "",
    other, selected: get("selected"), list: get("view") === "list",
    cross: !other && (layer === "shared" || layer === "joint") && get("cross") === "yes",
    snapshot: network ? get("snapshot") : "", assessment: network ? get("identity") || get("assessment") : "",
  };
}

export function connectionsHref(focus: Pick<GraphFocus,"id"|"type">, s: Partial<Selection> = {}, reader?: string) {
  const p = new URLSearchParams({focus: focus.id, type: focus.type});
  for (const [k,v] of Object.entries({
    layer: s.layer, page: s.page, find: s.q, kind: s.kind, bucket: s.bucket,
    cross: s.cross && "yes", other: s.other, selected: s.selected, view: s.list && "list",
    // The workspace reserves "assessment" for the occurrence assessment.
    snapshot: s.snapshot, identity: s.assessment, reader
  })) if (v) p.set(k, String(v));
  return "/connections?" + p;
}

export function overviewScope(type?: GraphFocus["type"]) {
  return type === "organ" ? "record" : type === "actor" ? "focus" : "all";
}

// Keep the originating record distinct from any builder selected inside the dialog.
export function explorerHref(focus: Pick<GraphFocus,"id"|"type">, s: Partial<Selection> = {}, reader?: string) {
  return connectionsHref(focus,s,reader) + "&overview=" + overviewScope(focus.type);
}

export function recordViewHref(href: string, params: URLSearchParams) {
  const view = new URLSearchParams({overview:"record"});
  for(const field of ["edition","center"]) {
    const value = params.get(field);
    if(value) view.set(field,value);
  }
  return href + "&" + view;
}

type Attribution = { activity?: string; sourceActivity?: string; date?: string; role?: string; source?: string; eventUrl?: string; sourceUrl?: string };
type Actor = {id:string; label:string; href:string; kind:string; identityNotes?:{finding:string;remaining:string}[]};
type Peer = Actor & {weight:number; shared:number; joint:number; evidenceHref:string; audit?:boolean};
type Pair = {id:string; label:string; organ:string; organHref:string; href:string; left:Attribution[]; right:Attribution[]};
type Result = {
  focus:Actor;other?:Actor;items:(Peer|Pair)[];buckets?: Record<string,number>;
  offset:number;total:number;hasMore:boolean;publicCoreSha256:string;identityEvidenceSha256:string;
  selectionSha256:string;connectionIndexSha256:string;querySha256:string;evidenceHref?:string;
  crossLinks?:{from:string;to:string;weight:number;evidenceHref:string}[];crossLinksTruncated?:boolean;
};
export type Row = GraphRecord & {
  peer?:Peer;
  organId?:string;
  comparison?:{left:GraphEvidence[];right:GraphEvidence[]};
};
export type Connections = Omit<GraphPage,"items"> & {
  items:Row[]; other?:GraphNode; buckets?:Record<string,number>; links?:CrossLink[];
  truncated?:boolean; assessment?:string; workbench?:string; download?:string;
  binding?:Record<string,string>;
};

export function networkParams(id:string, s:Selection, size:number) {
  const p = new URLSearchParams({actor:id,mode:s.layer,page:String(s.page),limit:String(size)});
  for(const [key,value] of Object.entries({
    snapshot:s.snapshot, assessment:s.assessment, other:s.other, q:s.q,
    kind:s.kind, bucket:s.bucket, crosslinks:s.cross && "yes"
  })) if(value) p.set(key,String(value));
  return p;
}

function evidence(items:Attribution[],de:boolean) {
  return items.map(v=>({
    label: [v.date, v.role || (de ? "Zuschreibung" : "Attribution")].filter(Boolean).join(" · "),
    detail: [...new Set([v.sourceActivity,v.activity].filter(value=>value && value!==v.role))].join(" · "),
    href:v.eventUrl, source:v.source, sourceHref:v.sourceUrl,
  }));
}
function actorLabel(actor:Actor) {
  return actor.kind === "organization" ? "Organisation" : "Person";
}
export async function fetchNetwork(id:string,s:Selection,size:number,de:boolean,signal:AbortSignal):Promise<Connections> {
  const p = networkParams(id,s,size);
  const path = "/api/research-exploration/network";
  const response = await fetch(path+"?"+p,{signal});
  if(!response.ok) throw new Error(String(response.status));
  const result:Result = await response.json();
  if (result.focus.id !== id || (s.other && result.other?.id !== s.other) ||
      (s.snapshot && result.publicCoreSha256 !== s.snapshot) ||
      (s.assessment && result.identityEvidenceSha256 !== s.assessment)) throw new Error("409");
  const count = (n:number) => {
    if(s.layer==="shared") return de ? (n===1?"1 Orgel":n+" Orgeln") : (n===1?"1 organ":n+" organs");
    if(s.layer==="joint") return de ? (n===1?"1 Angabe":n+" Angaben") : (n===1?"1 assertion":n+" assertions");
    return de ? (n===1?"1 Paar":n+" Paare") : (n===1?"1 pair":n+" pairs");
  };
  const date = (list:Attribution[]) => list.find(v=>v.date)?.date || (de?"Undatiert":"Undated");
  const items = result.items.map((row):Row=>{
    if ("left" in row) {
      return {
        id:row.id,organId:row.organ,label:row.label,kind:de?"Orgel":"Organ",href:row.organHref||row.href,organ:true,
        edge:date(row.left),otherEdge:date(row.right),
        comparison:{left:evidence(row.left,de),right:evidence(row.right,de)},
      };
    }
    const note = row.identityNotes?.map(n=>n.remaining || n.finding).join(" ");
    return {
      id:row.id,label:row.label,kind:actorLabel(row),href:row.href,actor:true,
      edge:count(row.weight),derived:true,peer:row,
      direction:s.layer==="earlier"?"in":s.layer==="later"?"out":undefined,
      note:note || (row.audit ? (de?"Identitätszuordnung prüfen.":"Check the identity assessment.") : undefined),
    };
  });
  const params = new URLSearchParams(p);
  for (const k of ["page","limit","crosslinks"]) params.delete(k);
  params.set("snapshot",result.publicCoreSha256);
  if(result.identityEvidenceSha256) params.set("assessment",result.identityEvidenceSha256);
  return {
    items, total:result.total,offset:result.offset,hasMore:result.hasMore,buckets:result.buckets,
    other:result.other && {...result.other,kind:actorLabel(result.other)},
    links:result.crossLinks?.map(x=>({from:x.from,to:x.to,evidenceHref:x.evidenceHref,label:count(x.weight)})),
    truncated:result.crossLinksTruncated,workbench:result.evidenceHref,
    download:!s.other && result.total>0 && result.total<=5000 ? path+"/export?"+params : undefined,
    snapshot:result.publicCoreSha256,assessment:result.identityEvidenceSha256,
    binding:{selectionSha256:result.selectionSha256,querySha256:result.querySha256,
      connectionIndexSha256:result.connectionIndexSha256,identityEvidenceSha256:result.identityEvidenceSha256,
      publicCoreSha256:result.publicCoreSha256}
  };
}
