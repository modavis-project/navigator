import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, BookOpen, ChevronLeft, ChevronRight, Copy, Download, FolderPlus, List, Maximize2, Network, Search } from "lucide-react";
import { fetchEntitySearch, type EntitySearchResult } from "./api";
import { ConnectionCanvas } from "./ConnectionCanvas";
import { useUiLocale } from "./uiLocale";
import { LoadingContent } from "./LoadingContent";
import { addViewToWorkspace } from "./researchWorkspace";
import { fetchTerms } from "./connectionTerms";
import { fetchRecords, recordLayers, resolveFocus } from "./connectionRecords";
import { buckets, connectionsHref, explorerHref, overviewScope, recordViewHref, fetchNetwork, isNetwork, networkModes, readSelection,
  type Connections, type Row, type Selection } from "./connectionNetwork";
import type { GraphFocus, GraphEvidence } from "./connectionTypes";
import "./connections.css";

const NetworkOverview = lazy(() => import("./NetworkOverview"));
const size = 8;
const overviewOpen = () => ["all","focus","record"].includes(new URLSearchParams(location.search).get("overview") || "");

function OverviewEntry({de,reader,focus,open,setOpen}:{
  de:boolean;reader?:string;focus?:GraphFocus;open:boolean;setOpen:(open:boolean)=>void;
}) {
  const trigger=useRef<HTMLButtonElement>(null);
  useEffect(()=>{
    function pop(){
      const visible=overviewOpen();
      setOpen(visible);
      if(!visible && open) requestAnimationFrame(()=>trigger.current?.focus({preventScroll:true}));
    }
    window.addEventListener("popstate",pop);
    return ()=>window.removeEventListener("popstate",pop);
  },[open]);
  function show(){
    const url=new URL(location.href);
    url.searchParams.set("overview",overviewScope(focus?.type));
    history.pushState({...history.state,networkDialog:true},"",url);
    setOpen(true);
  }
  function close(){
    if(history.state?.networkDialog){ history.back();return; }
    const url=new URL(location.href);
    for(const k of ["overview","center","mark","pair","minimum","camera","lines","edition","lookup","unlinked"])
      url.searchParams.delete(k);
    history.replaceState(history.state,"",url);
    setOpen(false);
    requestAnimationFrame(()=>trigger.current?.focus({preventScroll:true}));
  }
  return <>
    <button className="cn-overview" ref={trigger} aria-haspopup="dialog" onClick={show}>
      <Network size={18}/>{de?"Netzwerkübersicht":"Network overview"}
    </button>
    {open && <Suspense fallback={<span role="status">{de?"Netzwerk wird geladen …":"Loading network…"}</span>}>
      <NetworkOverview de={de} reader={reader} focus={focus} close={close} recordView={focus &&
        <div className="cn-record-view">
          <h3><a href={focus.href}>{focus.label}</a></h3>
          <ConnectionGraph key={focus.id} focus={focus} de={de} reader={reader} large modal/>
        </div>}/>
    </Suspense>}
  </>;
}
const samples = [
  ["Johann Andreas Silbermann", "8Z9J-A25M-M", "actor", "shared", "Builders with shared organs", "Orgelbauer an denselben Instrumenten"],
  ["E. F. Walcker & Cie.", "HP7R-VT8E-E", "actor", "organs", "Search a large workshop catalogue", "Eine umfangreiche Werkliste durchsuchen"],
  ["Sankt Leonhardskirche, Basel", "5YAY-AGY9-9", "organ", "builders", "Follow changes to an instrument", "Die Geschichte einer Orgel verfolgen"],
] as const;

function startingRecord(item:EntitySearchResult) {
  const match = item.url?.match(/^\/(organs|people|persons|organizations)\/([A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9])(?:[?#/]|$)/i);
  if (!match) return null;
  return connectionsHref({type:match[1]==="organs"?"organ":"actor",id:"MDVS:ENTY:"+match[2]});
}

function RecordChooser({de}:{de:boolean}) {
  const [query, setQuery] = useState("");
  const q = query.trim();
  const [result,setResult] = useState<{q:string;items:EntitySearchResult[];failed?:boolean}>();
  useEffect(()=>{
    if (q.length < 2) return;
    const c = new AbortController();
    const timer = setTimeout(()=>{
      fetchEntitySearch({query:q,limit:24},c.signal).then(data=>{
        if(!c.signal.aborted) setResult({q,items:data.items.filter(startingRecord)});
      }).catch(()=>{if(!c.signal.aborted)setResult({q,items:[],failed:true})});
    },260);
    return ()=>{clearTimeout(timer);c.abort()};
  },[q]);
  return <div className="cn-chooser">
    <label><Search size={16}/>{de?"Person, Werkstatt oder Orgel suchen":"Find a person, workshop or organ"}
      <input type="search" maxLength={100} value={query} onChange={e=>setQuery(e.currentTarget.value)}
        placeholder={de?"Name, Ort oder Kennung":"Name, place or identifier"}/>
    </label>
    {q.length>=2 ? <div aria-live="polite" className="cn-results">
      {result?.q!==q ? (de?"Suche läuft …":"Searching…") : result.failed ?
        (de?"Suche derzeit nicht verfügbar.":"Search is temporarily unavailable.") : result.items.length ?
        result.items.map(item=><a key={item.targetId} href={startingRecord(item)!}>
          {item.title}<small>{item.mdvsId || item.targetId}</small></a>) :
        (de?"Keine passenden Einträge unter den ersten Treffern. Bitte präzisieren Sie die Suche.":"No eligible records among the top matches. Try a more specific name.")}
    </div> : <div className="cn-examples">
      {samples.map(([label,short,type,layer,en,german])=>
        <a key={short} href={connectionsHref({type,id:"MDVS:ENTY:"+short},{layer})}>
          <strong>{label}</strong><span>{de?german:en} <ArrowRight size={14}/></span>
        </a>)}
    </div>}
  </div>;
}

function Evidence({rows,de}:{rows:GraphEvidence[];de:boolean}) {
  const item = (v:GraphEvidence,i:number) => <li key={i}>
    {v.href?<a href={v.href}>{v.label}</a>:v.label}
    {v.detail && <small>{v.detail}</small>}
    {v.sourceHref ? <small><a href={v.sourceHref}>{v.source || (de?"Quelle ansehen":"View source")}</a></small> :
      v.source && <small>{v.source}</small>}
  </li>;
  return <><ul>{rows.slice(0,3).map(item)}</ul>
    {rows.length>3 && <details><summary>{de?"Weitere Belege":"More evidence"} ({rows.length-3})</summary>
      <ul>{rows.slice(3).map(item)}</ul></details>}</>;
}

function Inspector({focus,row,data,de,onCompare,onBack,modal}:{
  focus:GraphFocus;row:Row;data:Connections;modal:boolean;de:boolean;onCompare:()=>void;onBack:()=>void;
}) {
  const next = row.actor || row.organ ? (modal ? explorerHref : connectionsHref)({id:row.organId || row.id, type:row.actor?"actor":"organ"}) : undefined;
  const peer = row.peer;
  return <>
    <div className="cn-row cn-between"><small>{row.kind}</small>
      <button className="cn-return" onClick={onBack}><ArrowLeft size={14}/>{de?"Zurück":"Back"}</button></div>
    <h3>{row.label}</h3>
    {row.detail && <p>{row.detail}</p>}
    {row.note && <p className="cn-note">{row.note}</p>}
    {peer && <>
      {peer.shared !== undefined ? <dl>
        <div><dt>{de?"Gemeinsame Orgeln":"Shared organs"}</dt><dd>{peer.shared}</dd></div>
        <div><dt>{de?"Gemeinsame Ereignisangaben":"Joint event assertions"}</dt><dd>{peer.joint}</dd></div>
      </dl> : <strong>{row.edge} · {de?"Zeitliche Abfolge":"Chronological sequence"}</strong>}
      <button className="cn-primary" onClick={onCompare}>{de?"Belege vergleichen":"Compare evidence"} <ArrowRight size={15}/></button>
      <a href={peer.evidenceHref}>{de?"Belege im Forschungsbereich":"Evidence in the workbench"}</a>
    </>}
    {row.comparison && data.other && <>
      <h4>{focus.label}</h4><Evidence de={de} rows={row.comparison.left}/>
      <h4>{data.other.label}</h4><Evidence de={de} rows={row.comparison.right}/>
      {data.workbench && <a href={data.workbench}>{de?"Vergleich im Forschungsbereich":"Comparison in the workbench"}</a>}
    </>}
    {row.evidence && <Evidence rows={row.evidence} de={de}/>}
    {row.href && <a href={row.href}><BookOpen size={15}/> {de?"Eintrag öffnen":"Open record"}</a>}
    {next && <a href={next}><Network size={15}/> {de?"Von hier aus erkunden":"Start from this record"}</a>}
  </>;
}

function SelectionActions({href,data,focus,de,layer,rows}:{
  href:string; data:Connections;focus:GraphFocus;de:boolean;layer:string;rows:Row[];
}) {
  const [message,setMessage] = useState("");
  const [manual,setManual] = useState(false);
  const title = [focus.label, data.other?.label, layer].filter(Boolean).join(" · ").slice(0,230);
  const url = new URL(href, location.origin).href;
  function download() {
    const body = JSON.stringify({title,url,scope:"visible page",focus,other:data.other,layer,
      snapshot:data.snapshot,binding:data.binding,offset:data.offset,total:data.total,items:rows,links:data.links},null,2);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([body],{type:"application/json"}));
    a.download = "navigator-connections.json";
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  }
  return <div className="cn-actions">
    <div className="cn-row">
      <button onClick={async()=>{try{await navigator.clipboard.writeText(url);setMessage(de?"Link kopiert":"Link copied")}
        catch{setManual(true)}}}><Copy size={15}/>{de?"Link kopieren":"Copy link"}</button>
      <button onClick={async()=>{try{
        const saved=await addViewToWorkspace({title,url:href,count:data.total});
        setMessage(saved.persisted?(de?"Im Arbeitsbereich gespeichert":"Saved to workspace"):saved.message);
      }catch(e){setMessage(String(e))}}}><FolderPlus size={15}/>{de?"Ansicht speichern":"Save view"}</button>
      {rows.length>0 && <button onClick={download}><Download size={15}/>{de?"Diese Seite · JSON":"This page · JSON"}</button>}
      {data.download && <a href={data.download} download>{de?"Alle Treffer · JSON":"All matches · JSON"}</a>}
    </div>
    {manual && <input readOnly aria-label={de?"Link":"Link"} value={url} onFocus={e=>e.currentTarget.select()}/>}
    {message && <small role="status">{message}</small>}
  </div>;
}

function Pagination({data,de,page,go}:{data:Connections;de:boolean;page:number;go:(page:number)=>void}) {
  const pages = Math.ceil(data.total/size);
  if (pages<2 && !page) return null;
  return <div className="cn-pager cn-row">
    <button disabled={!page} onClick={()=>go(page-1)} aria-label={de?"Vorherige Seite":"Previous page"}><ChevronLeft size={16}/></button>
    <form key={page} onSubmit={e=>{
      e.preventDefault();
      const p=Number(new FormData(e.currentTarget).get("n"));
      if (p>0 && p<=pages) go(p-1);
    }}>
      <label>{de?"Seite":"Page"} <input aria-label={de?"Seitenzahl":"Page number"} type="number" name="n" required min={1} max={Math.max(1,pages)} defaultValue={page+1}/> / {pages}</label>
      <button>{de?"Los":"Go"}</button>
    </form>
    <button disabled={!data.hasMore} onClick={()=>go(page+1)} aria-label={de?"Nächste Seite":"Next page"}><ChevronRight size={16}/></button>
  </div>;
}

function layerNote(s:Selection,de:boolean) {
  if(s.other && s.layer==="shared") return de?
    "Die Linien zeigen die erste datierte Quellenangabe pro Seite. Wählen Sie eine Orgel, um alle Belege zu vergleichen.":
    "Lines show the first dated entry listed for each builder. Select an organ to compare all the evidence.";
  switch(s.layer){
    case "shared": return de?"Gezählt werden Orgeldatensätze, die mit beiden Namen verknüpft sind. Die Arbeiten können Jahrzehnte auseinanderliegen.":"Counts refer to distinct organ records linked to both names. The work may have taken place decades apart.";
    case "joint": return de?"Gezählt werden Quellenangaben, die beide Beteiligten nennen. Mehrere Angaben können dasselbe Ereignis beschreiben.":"Each source event assertion names both participants. More than one assertion can describe the same event.";
    case "earlier": case "later": return de?"Die Pfeile folgen der zeitlichen Reihenfolge zweier belegter Arbeiten an derselben Orgel. Daraus lässt sich keine Nachfolge ableiten.":"Arrows follow dated work on the same organ from earlier to later. Chronology alone cannot establish succession.";
    default:return "";
  }
}

type GraphProps = {focus:GraphFocus;de:boolean;large?:boolean;modal?:boolean;reader?:string};
export function ConnectionGraph({focus,de,large=false,modal=false,reader}:GraphProps) {
  const direct = recordLayers(focus,de);
  if(focus.type==="organ") direct.push({key:"terms", label:de?"Register und technische Angaben":"Stops and technical evidence",search:true});
  const modes = de ?
    {shared:"Gemeinsame Orgeln",joint:"Gemeinsame Ereignisse",earlier:"Frühere Arbeiten anderer",later:"Spätere Arbeiten anderer"} :
    {shared:"Shared organs",joint:"Joint participation",earlier:"Earlier work by others",later:"Later work by others"};
  const layers = [...direct,...(focus.type==="actor"?networkModes.map(key=>({key,label:modes[key],search:true})):[])];
  const initial = () => {
    const params = new URLSearchParams(large?location.search:"");
    const selection = readSelection(params,layers[0].key);
    // A builder without shared instruments can still have direct organ records.
    if(modal && focus.type==="actor" && isNetwork(selection.layer) && params.get("overview")!=="record")
      return readSelection(new URLSearchParams(),"organs");
    return selection;
  };
  const [s,set] = useState(initial);
  const [attempt,retry] = useState(0);
  const [input,edit] = useState(s.q);
  const [result,store] = useState<{key:string;data?:Connections;error?:string}>();
  const inspector = useRef<HTMLElement>(null);
  const board = useRef<HTMLDivElement>(null);
  const previous = useRef<Selection | null>(null);
  const layer = layers.find(l=>l.key===s.layer);
  const network = isNetwork(s.layer);
  const key = JSON.stringify([focus.id,s.layer,s.page,s.kind,s.bucket,s.q,s.cross,s.other,s.snapshot,s.assessment,de,reader,attempt]);
  const data = result?.key===key ? result.data : undefined;
  const error = result?.key===key ? result.error : undefined;
  const rows = data?.items || [];
  const selected = rows.find(x=>x.id===s.selected) || rows[0];
  const pinned = {...s, selected:selected?.id || s.selected,snapshot:data?.snapshot || s.snapshot,assessment:data?.assessment || s.assessment};
  function viewHref(selection:Selection) {
    const url = connectionsHref(focus,selection,isNetwork(selection.layer)?undefined:reader);
    return modal ? recordViewHref(url,new URLSearchParams(location.search)) : url;
  }
  const href = viewHref(pinned);
  const layoutKey = connectionsHref(focus,{...pinned,selected:"",list:false,cross:false},network?undefined:reader);
  const number = new Intl.NumberFormat(de?"de-DE":"en-GB");
  const count = (n:number)=>number.format(n);
  function change(update:Partial<Selection>,push=false) {
    const next = {...s,...update};
    if (large) history[push && !modal?"pushState":"replaceState"](history.state,"",viewHref(next));
    if(update.q!==undefined)edit(update.q);
    set(next);
  }
  function filter(update:Partial<Selection>){
    change({selected:"",page:0,...update});
  }
  function page(n:number) {
    change({page:n,selected:""});
    board.current?.scrollIntoView({block:"nearest"});
  }
  useEffect(()=>{
    if(!large || modal)return;
    function pop(){
      const next = initial();
      set(next);edit(next.q);previous.current=null;
    }
    window.addEventListener("popstate",pop);
    return ()=>window.removeEventListener("popstate",pop);
  },[large,modal,focus.id]);
  useEffect(()=>{
    if(input.trim()===s.q)return;
    const timer=setTimeout(()=>{ if(!large || overviewOpen()===modal) filter({q:input.trim()}); },280);
    return ()=>clearTimeout(timer);
  },[input,s]);
  useEffect(()=>{
    if(!layer)return;
    const controller=new AbortController();
    const signal=controller.signal;
    const load = network ? fetchNetwork(focus.id,s,size,de,signal)
      : s.layer==="terms" ? fetchTerms(focus,s.page,size,s.q,de,signal)
      : fetchRecords(focus,s.layer,s.page,size,s.q,de,signal);
    load.then(data=>{if(!signal.aborted)store({key,data})})
      .catch(e=>{if(!signal.aborted)store({key,error:String(e)})});
    return ()=>controller.abort();
  },[key]);
  useEffect(()=>{
    if(large && data && overviewOpen()===modal && location.pathname+location.search!==href)
      history.replaceState(history.state,"",viewHref(pinned));
  },[large,href,data]);
  function select(id:string){
    change({selected:id});
    requestAnimationFrame(()=>{
      if(inspector.current && board.current && inspector.current.offsetTop >= board.current.offsetTop + board.current.offsetHeight - 5) {
        inspector.current.focus({preventScroll:true});inspector.current.scrollIntoView({block:"start"});
      }
    });
  }
  function compare() {
    previous.current=s;
    change({other:selected.id,q:"",kind:"",bucket:"",cross:false,page:0,selected:""},true);
    board.current?.scrollIntoView({block:"start"});
  }
  function back(){
    const prior=previous.current;previous.current=null;
    change(prior || {other:"",q:"",page:0,selected:s.other});
  }
  const clear = {page:0,kind:"",bucket:"",q:"",selected:""};
  const bucketTotal = data?.buckets && Object.values(data.buckets).reduce((a,b)=>a+b,0);
  const label = layer?.label || (de?"Verbindungen":"Connections");
  const note = data?.note || layerNote(s,de);
  const supportsLinks = large && !s.other && ["shared","joint"].includes(s.layer);
  const story = "/use-cases/builder-workshop-networks?actor="+encodeURIComponent(focus.id)+"&network=yes";
  return <section className="connections" data-expanded={large} aria-label={de?"Verbindungen":"Connections"}>
    <div className="cn-top cn-row cn-between">
      {s.other ? <button onClick={back}><ArrowLeft size={16}/> {de?"Zurück zum Netzwerk":"Back to network"}</button> :
        <label>{de?"Verbindung":"Connection"}
          <select value={s.layer} onChange={e=>{
            previous.current=null;
            change({...clear,layer:e.target.value,cross:false,other:"",snapshot:"",assessment:""},true);
          }}>
            {layers.map(l=><option key={l.key} value={l.key}>{l.label}</option>)}
          </select>
        </label>}
      <div className="cn-row">
        <div className="cn-segment">
          <button aria-pressed={!s.list} onClick={()=>change({list:false})}><Network size={16}/>{de?"Diagramm":"Graph"}</button>
          <button aria-pressed={s.list} onClick={()=>change({list:true})}><List size={16}/>{de?"Liste":"List"}</button>
        </div>
        {!large && <a className="cn-open" href={explorerHref(focus,pinned,network?undefined:reader)}><Maximize2 size={15}/>{de?"Großansicht":"Open explorer"}</a>}
      </div>
    </div>
    {s.other && data?.other && <h2 className="cn-pair-title">{focus.label} &amp; {data.other.label}</h2>}
    {layer && <div className="cn-filters cn-row">
      {layer.search && <label><Search size={16}/><input aria-label={de?"Alle Treffer durchsuchen":"Search all results"}
        type="search" maxLength={100} value={input} placeholder={de?"Alle Treffer durchsuchen":"Search all results"}
        onChange={e=>edit(e.target.value)}/></label>}
      {network && !s.other && <select aria-label={de?"Art des Eintrags":"Record type"} value={s.kind}
        onChange={e=>filter({kind:e.target.value,bucket:""})}>
        <option value="">{de?"Personen und Organisationen":"People and organisations"}</option>
        <option value="person">{de?"Personen":"People"}</option>
        <option value="organization">{de?"Organisationen":"Organisations"}</option>
      </select>}
      {supportsLinks && <label><input type="checkbox" checked={s.cross} onChange={e=>change({cross:e.target.checked})}/>
        {de?"Querverbindungen auf dieser Seite":"Cross-links on this page"}</label>}
      {(input || s.kind || s.bucket) && <button onClick={()=>change(clear)}>{de?"Zurücksetzen":"Clear filters"}</button>}
    </div>}
    {data?.buckets && (!!s.bucket || (bucketTotal||0)>size) && <div className="cn-row cn-buckets">
      <strong>{s.layer==="shared"?(de?"Gemeinsame Orgeln":"Shared organs"):s.layer==="joint"?(de?"Ereignisangaben":"Event assertions"):(de?"Ereignispaare":"Event pairs")}</strong>
      {["",...buckets].map(b=>{
        const n = (b ? data.buckets?.[b] : bucketTotal) || 0;
        return <button key={b} disabled={!n && s.bucket!==b} aria-pressed={b===s.bucket}
          onClick={()=>filter({bucket:b})}>{b.replace("-","–") || (de?"Alle":"All")} <span>{count(n)}</span></button>
      })}
    </div>}
    {(!layer || error) ? <div role="alert" className="cn-message">
      {!layer ? (de?"Diese Ansicht ist für den Eintrag nicht verfügbar.":"This view is unavailable for this record.") :
       error?.includes("409") ? (de?"Dieser Datenstand ist nicht mehr verfügbar.":"The requested snapshot is unavailable.") :
       error?.includes("404") && network ? (de?"Für diesen Eintrag ist kein Orgelbaunetzwerk verfügbar.":"The builder network has no entry for this record.") :
       (de?"Verbindungen konnten nicht geladen werden.":"Connections could not be loaded.")}
      {layer && <button onClick={()=>retry(n=>n+1)}>{de?"Erneut versuchen":"Retry"}</button>}
      <a href={connectionsHref(focus)}>{de?"Aktuellen Eintrag laden":"Load current record"}</a>
    </div> : !data ? <LoadingContent kind="article" label={de?"Verbindungen werden geladen …":"Loading connections…"}/> : <>
      <div className="cn-row cn-between cn-stats">
        <span role="status">{label} · <strong>{rows.length ? count(data.offset+1)+"–"+count(data.offset+rows.length)+(de?" von ":" of "):""}{count(data.total)}</strong></span>
        <Pagination data={data} de={de} page={s.page} go={page}/>
      </div>
      {!rows.length ? <div className="cn-message"><p>{data.total?
        (de?"Diese Seite liegt außerhalb der Auswahl.":"This page is outside the selection."):
        (de?"Für diese Auswahl sind keine Verbindungen belegt.":"No connections are documented for this selection.")}</p>
        {!!s.page && <button onClick={()=>page(0)}>{de?"Zur ersten Seite":"Go to first page"}</button>}
      </div> :
      <div className="cn-body">
        <div className="cn-graph" ref={board}>
          {s.list ? <ul className="cn-list">
            {rows.map(x=><li key={x.id}><button aria-pressed={selected.id===x.id}
              onClick={()=>select(x.id)}><span><strong>{x.label}</strong><small>{x.detail || x.kind}</small></span>
              <span>{x.edge}{x.otherEdge && " / "+x.otherEdge}</span></button></li>)}
          </ul> :
            <ConnectionCanvas focus={focus} other={data.other} large={large} selected={selected.id}
              nodes={rows} onSelect={select} de={de} links={data.links} layoutKey={layoutKey}/>}
          {s.cross && <small className="cn-method">{data.truncated ?
            (de?"Die stärksten Querverbindungen dieser Seite sind sichtbar.":"Showing the strongest cross-links on this page.") :
            (de?"Querverbindungen auf dieser Seite":"Cross-links on this page")+" · "+(data.links?.length || 0)}</small>}
        </div>
        <aside tabIndex={-1} ref={inspector} className="cn-inspector" aria-live="polite">
          <Inspector key={selected.id} modal={modal} focus={focus} row={selected} data={data} de={de} onCompare={compare}
            onBack={()=>board.current?.querySelector<HTMLButtonElement>('[data-active="true"],button[aria-pressed="true"]')?.focus()}/>
        </aside>
      </div>}
      {note && <p className="cn-method">{note}</p>}
      <SelectionActions key={href} href={href} data={data} focus={focus} layer={label} de={de} rows={rows}/>
      {focus.type==="actor" && s.layer==="organs" && <div className="cn-row cn-refs">
        <a className="cn-open" href={"/organs?builder="+encodeURIComponent(focus.id)}>
          <BookOpen size={16} aria-hidden="true"/>{de?"Alle zugeordneten Orgeln im Katalog ansehen":"Browse all linked organs in the catalogue"}
        </a>
      </div>}
      {network && <div className="cn-row cn-refs">
        <a href={story}>{de?"Orgelbau und Werkstätten":"Builder and workshop networks"}</a>
        <a href={"/use-cases/research-workbench?view=occurrences&actor="+encodeURIComponent(focus.id)}>{de?"Zuschreibungen prüfen":"Review attributions"}</a>
        <details><summary>{de?"Datenstand und Auswahl":"Dataset and selection"}</summary>
          {Object.entries(data.binding||{}).map(([k,v])=><p key={k}>{k}<br/><code>{v}</code></p>)}
        </details>
      </div>}
    </>}
  </section>;
}

export default function ConnectionsPage({reader}:{reader?:string}) {
  const de = useUiLocale().locale==="de";
  const p = new URLSearchParams(location.search);
  const id = p.get("focus");
  const [open,setOpen] = useState(overviewOpen);
  const type = p.get("type")==="organ"?"organ":"actor";
  const requested = p.get("reader");
  const [record,setRecord] = useState<{focus?:GraphFocus;error?:boolean}>();
  const [attempt,retry] = useState(0);
  useEffect(()=>{
    if(!id)return;
    const c=new AbortController();
    setRecord(undefined);
    resolveFocus(id,type,de,c.signal).then(focus=>{
      if(!c.signal.aborted)setRecord({focus});
    }).catch(()=>{if(!c.signal.aborted)setRecord({error:true})});
    return ()=>c.abort();
  },[id,type,de,attempt]);
  const focus=record?.focus;
  const title=de?"Verbindungen":"Connections";
  return <section className="cn-page">
    <header>
      <div>
        <p className="eyebrow">{focus?.kind || (de?"Forschung":"Research")}</p>
        <h1>{focus?.label || title}</h1>
      </div>
      <div className="cn-row">
      {(!id || focus) && <OverviewEntry key={focus?.id} de={de} reader={reader} focus={focus} open={open} setOpen={setOpen}/>}
      {focus && <a href={focus.href}>{de?"Zum Eintrag":"Open record"} <ArrowRight size={15}/></a>}
      </div>
    </header>
    {!id ? <>
      <p>{de?"Wählen Sie einen Ausgangspunkt. Vergleichen Sie die Arbeit zweier Orgelbauer oder folgen Sie den Quellen zu einem Instrument.":"Choose a starting point. Compare two builders’ work or trace the sources for an instrument."}</p>
      <RecordChooser de={de}/>
    </> : <>
      <details className="cn-choose"><summary>{de?"Ausgangspunkt wechseln":"Change starting record"}</summary>
        <RecordChooser de={de}/>
      </details>
      {requested && reader && requested!==reader ?
        <p role="alert">{de?"Diese Ansicht wurde mit einem anderen Datenstand gespeichert.":"This view was saved on a different reader version."} <a
          href={connectionsHref({id,type},readSelection(p,type==="actor"?"organs":"builders"))}>{de?"Aktuelle Ansicht öffnen":"Open current view"}</a></p> :
        record?.error ? <div role="alert" className="cn-message">
          <p>{de?"Ausgangspunkt konnte nicht geladen werden.":"Could not load the starting record."}</p>
          <button onClick={()=>retry(n=>n+1)}>{de?"Erneut versuchen":"Retry"}</button>
          <a href="/connections">{de?"Eintrag auswählen":"Choose a record"}</a>
        </div> : focus && (!requested || reader) ?
          !open && <ConnectionGraph key={focus.id} focus={focus} de={de} large reader={reader}/> :
          <LoadingContent kind="article" label={title}/>}
    </>}
  </section>;
}
