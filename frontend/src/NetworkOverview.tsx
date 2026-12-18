import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import {
  ArrowRight,
  BookOpen,
  Check,
  ChevronLeft,
  ChevronRight,
  Copy,
  FolderPlus,
  Maximize2,
  Minimize2,
  Network,
  Search,
  X,
} from "lucide-react";
import { connectionsHref } from "./connectionNetwork";
import { LoadingContent } from "./LoadingContent";
import { addViewToWorkspace } from "./researchWorkspace";
import { normalise, visibleGraph } from "./overviewGraph";
import manifest from "./overviewManifest.json";
import OverviewPlot from "./OverviewPlot";
import type { GraphFocus } from "./connectionTypes";
import type { Builder, Overview } from "./overviewTypes";
import "./networkOverview.css";

type Props = { focus?: GraphFocus; recordView?: ReactNode; reader?: string; de: boolean; close: () => void };
type Reply = { key: string; graph?: Overview; error?: "failed" | "unknown" };
type Camera = [number, number, number];
type Scope = "record" | "focus" | "all";
const minima = [1, 2, 5, 10];
const pin = { layer: "shared", snapshot: manifest.publicCoreSha256, assessment: manifest.identityEvidenceSha256 };
const actorRef = (id: string) => ({ type: "actor" as const, id });
const current = () => new URLSearchParams(location.search);
const text = (de: boolean) => (en: string, german: string) => (de ? german : en);

function stale(p: URLSearchParams, reader?: string) {
  return !!(
    (reader && p.has("reader") && p.get("reader") !== reader) ||
    [
      ["edition", manifest.sha256],
      ["snapshot", pin.snapshot],
      ["identity", pin.assessment],
      ["assessment", pin.assessment],
    ].some(([key, value]) => p.has(key) && p.get(key) !== value)
  );
}

function remember(fields: Record<string, string | number | undefined>) {
  const url = new URL(location.href);
  if (!url.searchParams.has("overview")) return;
  for (const [k, v] of Object.entries(fields)) {
    if (v === undefined || v === "") url.searchParams.delete(k);
    else url.searchParams.set(k, String(v));
  }
  if (location.href !== url.href) history.replaceState(history.state, "", url);
}

export default function NetworkOverview({ focus, recordView, reader, de, close }: Props) {
  const t = text(de);
  const dialog = useRef<HTMLDialogElement>(null);
  const worker = useRef<Worker | null>(null);
  const [params] = useState(current);
  const actor = focus?.type === "actor" ? focus.id : "";
  const hasRecord = !!focus && !!recordView;
  const [anchor, setAnchor] = useState(() => {
    const key = params.get("center") || actor;
    return key && !key.startsWith("MDVS:") ? "MDVS:ENTY:" + key : key;
  });
  const [scope, setScope] = useState<Scope>(() => {
    const requested = params.get("overview");
    if (requested === "all") return "all";
    if (hasRecord && (requested === "record" || !anchor)) return "record";
    return anchor ? "focus" : "all";
  });
  const [full, setFull] = useState(false);
  const [result, setResult] = useState<Reply>();
  const [attempt, retry] = useState(0);
  const [min, setMin] = useState(minima.find((v) => v === Number(params.get("minimum"))) || 1);
  const previous = useRef(new Map<string, Record<string, string>>());
  const [lines, setLines] = useState(params.get("lines") !== "off");
  const mismatch = stale(params, reader);
  const key = scope === "focus" ? anchor : "";
  const reply = result?.key === key ? result : undefined;
  const graph = reply?.graph;
  // Only an empty unfiltered neighbourhood warrants a fallback. Raising the
  // minimum must leave the user in control of the builder graph.
  const fallback = hasRecord && key !== "" && key === actor &&
    (reply?.error === "unknown" || graph?.edges.length === 0);
  const direct = scope === "record" || fallback;
  const needsWorker = !mismatch && !direct;

  useLayoutEffect(() => {
    const d = dialog.current!;
    const before = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    d.showModal();
    const exit = () => {
      if (!document.fullscreenElement) setFull(false);
    };
    document.addEventListener("fullscreenchange", exit);
    return () => {
      document.removeEventListener("fullscreenchange", exit);
      if (document.fullscreenElement && document.fullscreenElement === d.firstElementChild)
        void document.exitFullscreen().catch(() => {});
      d.close();
      document.body.style.overflow = before;
    };
  }, []);
  async function fullscreen() {
    const body = dialog.current!.firstElementChild as HTMLElement;
    setFull(!full);
    try {
      if (document.fullscreenElement === body) await document.exitFullscreen();
      else if (!full && !document.fullscreenElement && document.fullscreenEnabled) await body.requestFullscreen();
    } catch {
      /* The full viewport layout also works without native fullscreen. */
    }
  }
  useEffect(() => {
    if (!needsWorker) return;
    let active = true;
    const fail = () => {
      if (active) setResult({ key: "*", error: "failed" });
    };
    try {
      const w = new Worker(new URL("./overviewWorker.ts", import.meta.url), { type: "module" });
      worker.current = w;
      w.onmessage = (e: MessageEvent<Reply>) => {
        if (active) setResult(e.data);
      };
      w.onerror = w.onmessageerror = fail;
      return () => {
        active = false;
        w.terminate();
        worker.current = null;
      };
    } catch {
      fail();
    }
  }, [attempt, needsWorker, reader]);
  useEffect(() => {
    if (needsWorker) worker.current?.postMessage({ key, reader });
  }, [key, attempt, needsWorker, reader]);
  useLayoutEffect(() => {
    if (fallback) {
      setAnchor("");
      setScope("record");
    }
    if (!mismatch)
      remember({
        overview: direct ? "record" : scope,
        center: direct && anchor === actor ? undefined : anchor,
        edition: manifest.sha256,
        minimum: !direct && min > 1 ? min : undefined,
        lines: direct || lines ? undefined : "off",
        ...(direct ? { mark: "", pair: "", lookup: "", unlinked: "", camera: "" } : {}),
      });
  }, [anchor, scope, min, lines, mismatch, direct, fallback, actor]);

  function switchTo(next: Scope, id = anchor) {
    if (scope === next && id === anchor) return;
    const p = current();
    if (!direct)
      previous.current.set(
        key,
        Object.fromEntries(["mark", "pair", "lookup", "unlinked", "camera"].map((k) => [k, p.get(k) || ""])),
      );
    if (previous.current.size > 12) previous.current.delete(previous.current.keys().next().value!);
    setAnchor(id);
    setScope(next);
    if (next !== "record")
      remember(previous.current.get(next === "focus" ? id : "") || { mark: "", pair: "", lookup: "", unlinked: "", camera: "" });
  }
  const recordLabel = focus?.type === "organ"
    ? t("Around this organ", "Verbindungen der Orgel")
    : t("Direct connections", "Direkte Verbindungen");
  const title = t("Network overview", "Netzwerkübersicht");
  const expand = full ? t("Exit full screen", "Vollbild beenden") : t("Full screen", "Vollbild");
  const label = t("Close network", "Netzwerk schließen");
  return createPortal(
    <dialog
      className="no-dialog"
      data-full={full}
      ref={dialog}
      aria-labelledby="no-title"
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div className="no-window" lang={de ? "de" : "en"}>
        <header className="no-head">
          <h2 id="no-title">
            <Network aria-hidden="true" size={23} />
            {title}
          </h2>
          <button type="button" aria-label={expand} title={expand} onClick={fullscreen}>
            {full ? <Minimize2 size={18} /> : <Maximize2 size={18} />}
            <span>{expand}</span>
          </button>
          <button className="no-close" type="button" aria-label={label} title={label} onClick={close}>
            <X size={21} />
          </button>
        </header>
        {!mismatch && (
          <div className="no-toolbar">
            <div className="no-switch" role="group" aria-label={t("Network scope", "Umfang des Netzwerks")}>
              {hasRecord && (
                <button type="button" aria-pressed={direct} onClick={() => switchTo("record")}>
                  {recordLabel}
                </button>
              )}
              {anchor && !fallback && (
                <button type="button" aria-pressed={scope === "focus"} onClick={() => switchTo("focus")}>
                  {t("Around one builder", "Orgelbauer im Fokus")}
                </button>
              )}
              <button type="button" aria-pressed={scope === "all"} onClick={() => switchTo("all")}>
                {t("All builders", "Alle Orgelbauer")}
              </button>
            </div>
            {!direct && graph && (
              <>
                <label>
                  {t("Minimum shared organs", "Mindestens so viele gemeinsame Orgeln")}
                  <select value={min} onChange={(e) => setMin(Number(e.target.value))}>
                    {minima.map((n) => (
                      <option key={n}>{n}</option>
                    ))}
                  </select>
                </label>
                <label>
                  <input type="checkbox" checked={lines} onChange={(e) => setLines(e.target.checked)} />
                  {t("All lines", "Alle Linien")}
                </label>
              </>
            )}
          </div>
        )}
        {mismatch ? (
          <div className="no-message" role="alert">
            <p>
              {t(
                "This view belongs to a different edition. Open the current network to continue.",
                "Diese Ansicht gehört zu einem anderen Datenstand. Öffnen Sie das aktuelle Netzwerk.",
              )}
            </p>
            <a href="/connections?overview=all">{t("Open current network", "Aktuelles Netzwerk öffnen")}</a>
          </div>
        ) : direct ? (
          <section className="no-direct" aria-label={recordLabel}>{recordView}</section>
        ) : reply?.error === "failed" || result?.key === "*" ? (
          <div className="no-message" role="alert">
            <p>
              {t(
                "The network could not be loaded or verified.",
                "Das Netzwerk konnte nicht geladen oder geprüft werden.",
              )}
            </p>
            <button
              onClick={() => {
                setResult(undefined);
                retry((n) => n + 1);
              }}
            >
              {t("Try again", "Erneut versuchen")}
            </button>
          </div>
        ) : reply?.error === "unknown" ? (
          <div className="no-message" role="status">
            <p>
              {t(
                "This record is outside the builder index. Select All builders to find another starting point.",
                "Dieser Eintrag ist im Orgelbauerverzeichnis nicht enthalten. Wählen Sie unter „Alle Orgelbauer“ einen anderen Ausgangspunkt.",
              )}
            </p>
          </div>
        ) : !graph ? (
          <div className="no-message">
            <LoadingContent kind="article" label={t("Preparing network…", "Netzwerk wird vorbereitet …")} />
          </div>
        ) : (
          <Board key={key} {...{ de, graph, min, lines, anchor }} switchTo={(id) => switchTo("focus", id)} />
        )}
      </div>
    </dialog>,
    document.body,
  );
}

const perPage = 12;
function Board({
  graph,
  de,
  min,
  lines,
  switchTo,
  anchor,
}: {
  graph: Overview;
  de: boolean;
  min: number;
  lines: boolean;
  switchTo: (key: string) => void;
  anchor: string;
}) {
  const t = text(de);
  const fmt = useMemo(() => new Intl.NumberFormat(de ? "de-DE" : "en-GB"), [de]);
  const count = (n: number) => fmt.format(n);
  const [params] = useState(current);
  const global = graph.focus === null;
  const byKey = useMemo(() => new Map(graph.nodes.map((n) => [n.key, n])), [graph]);
  const byId = useMemo(() => new Map(graph.nodes.map((n) => [n.id, n])), [graph]);
  const focus = global ? undefined : byId.get(graph.focus!);
  const [chosen, select] = useState<Builder | undefined>(() => byKey.get(params.get("mark") || ""));
  const [other, compare] = useState<Builder | undefined>(() => byKey.get(params.get("pair") || ""));
  const [query, search] = useState(params.get("lookup")?.slice(0, 100) || "");
  const [isolated, unlinked] = useState(global && params.has("unlinked"));
  const [page, go] = useState(0);
  const [locate, zoom] = useState(0);
  const [message, notify] = useState("");
  const [manual, copy] = useState(false);
  const info = useRef<HTMLDivElement>(null);
  const searchField = useRef<HTMLInputElement>(null);
  const detail = useRef<HTMLElement>(null);
  const camera = useRef<Camera | undefined>(readCamera(params));
  const { nodes, edges, degree } = useMemo(() => visibleGraph(graph, min), [graph, min]);
  const isolatedCount = useMemo(() => graph.nodes.filter((n) => !n.degree).length, [graph]);
  const selected = chosen && (degree.has(chosen.id) || !chosen.degree || chosen.id === focus?.id) ? chosen : undefined;
  const connections = useMemo(() => {
    const links = new Map<number, number>();
    if (selected)
      for (const [a, b, n] of edges) {
        if (a === selected.id) links.set(b, n);
        if (b === selected.id) links.set(a, n);
      }
    return links;
  }, [selected, edges]);
  const partner = other && connections.has(other.id) ? other : selected?.id !== focus?.id ? focus : undefined;
  const shared = partner && connections.get(partner.id);
  const terms = useMemo(() => new Map(graph.nodes.map((n) => [n.id, normalise(n.label + " " + n.key)])), [graph]);
  const inSearch = query.trim() !== "";
  const list = useMemo(() => {
    const words = normalise(query).split(" ");
    const base = isolated
      ? graph.nodes.filter((n) => !n.degree)
      : selected && !inSearch
        ? Array.from(connections.keys(), (id) => byId.get(id)!)
        : global && min === 1 && inSearch
          ? graph.nodes
          : nodes;
    return base
      .filter((n) => words.every((w) => terms.get(n.id)!.includes(w)))
      .sort(
        (a, b) =>
          (selected && !inSearch ? (connections.get(b.id) || 0) - (connections.get(a.id) || 0) : b.weight - a.weight) ||
          a.id - b.id,
      );
  }, [isolated, graph, selected, query, inSearch, connections, byId, nodes, terms, global, min]);
  const offset = Math.min(page, Math.max(0, Math.ceil(list.length / perPage) - 1)) * perPage;
  const caption = focus?.label || t("All builders", "Alle Orgelbauer");
  useEffect(() => {
    remember({
      mark: selected?.key,
      pair: other && connections.has(other.id) ? other.key : undefined,
      lookup: query,
      unlinked: isolated ? "yes" : undefined,
    });
  }, [selected, other, connections, query, isolated]);
  useEffect(() => {
    go(0);
  }, [min]);
  function saveCamera() {
    remember({
      camera: camera.current && camera.current[0] > 1 ? camera.current.map((n) => +n.toFixed(5)).join(",") : undefined,
    });
  }
  const pending = useRef<number | undefined>(undefined);
  useEffect(
    () => () => {
      window.clearTimeout(pending.current);
    },
    [],
  );
  function move(next: Camera) {
    camera.current = next;
    clearTimeout(pending.current);
    pending.current = window.setTimeout(saveCamera, 150);
  }
  function choose(node?: Builder, seek = false, peer?: Builder) {
    select(node && byId.get(node.id));
    compare(peer);
    search("");
    go(0);
    unlinked(false);
    notify("");
    if (seek || !node)
      requestAnimationFrame(() => {
        if (node) detail.current?.focus();
        else searchField.current?.focus({ preventScroll: true });
      });
    if (seek && node && degree.has(node.id)) zoom((n) => n + 1);
    if (info.current) info.current.scrollTop = 0;
  }
  function changeSearch(value: string) {
    search(value);
    go(0);
    select(undefined);
    compare(undefined);
    if (info.current) info.current.scrollTop = 0;
  }
  function paginate(next: number) {
    go(next);
    requestAnimationFrame(() => info.current?.querySelector<HTMLButtonElement>(".no-list button")?.focus());
  }
  async function share(save: boolean) {
    saveCamera();
    const url = location.pathname + location.search;
    copy(false);
    if (save) {
      try {
        const saved = await addViewToWorkspace({
          title: (t("Network", "Netzwerk") + " · " + caption).slice(0, 230),
          url,
          count: nodes.length,
        });
        notify(saved.persisted ? t("Saved to workspace", "Im Arbeitsbereich gespeichert") : saved.message);
      } catch {
        notify(t("Could not save this view.", "Ansicht konnte nicht gespeichert werden."));
      }
    } else {
      try {
        await navigator.clipboard.writeText(location.href);
        notify(t("Link copied", "Link kopiert"));
      } catch {
        copy(true);
      }
    }
  }
  // The reader sorts shared-organ pages by descending weight, then by stable ID.
  const noteHref = useMemo(() => {
    if (!selected?.review || !focus || selected.id === focus.id) return;
    const rank = graph.nodes.filter(
      (n) => n.id !== focus.id && (n.weight > selected.weight || (n.weight === selected.weight && n.id < selected.id)),
    ).length;
    return connectionsHref(actorRef(focus.key), {
      ...pin,
      page: Math.floor(rank / 8),
      selected: selected.key,
      list: true,
    });
  }, [selected, focus, graph]);
  const evidence =
    selected && partner && shared ? connectionsHref(actorRef(partner.key), { ...pin, other: selected.key }) : "";
  const visible = (shown: number, total: number) => (min === 1 ? count(shown) : count(shown) + " / " + count(total));
  const clear = t("Clear selection", "Auswahl aufheben");
  const label = global
    ? t("Search builders", "Orgelbauer suchen")
    : t("Search this network", "In diesem Netzwerk suchen");
  return (
    <div className="no-board">
      <section className="no-diagram" aria-label={caption}>
        <div className="no-summary">
          <h3>{caption}</h3>
          <div role="status">
            {visible(nodes.length, graph.nodes.length - (global ? isolatedCount : 0))} {t("records", "Einträge")} ·{" "}
            {visible(edges.length, graph.edges.length)} {t("links", "Verbindungen")}
          </div>
        </div>
        <div className="no-stage">
          {nodes.length > 1 ? (
            <OverviewPlot
              {...{ nodes, edges, de, locate, global }}
              focus={graph.focus}
              selected={selected?.id ?? null}
              onSelect={(id) => choose(byId.get(id))}
              viewKey={global ? "all" : anchor}
              showLinks={lines}
              onEdge={(a, b) => choose(byId.get(a === graph.focus ? b : a), false, byId.get(a === graph.focus ? a : b))}
              initialView={camera.current}
              onView={move}
            />
          ) : (
            <p className="no-message">
              {min > 1
                ? t(
                    "No links at this minimum. Try a lower number.",
                    "Keine Verbindungen bei diesem Mindestwert. Wählen Sie eine kleinere Zahl.",
                  )
                : t(
                    "No shared organs are documented for this entry.",
                    "Für diesen Eintrag sind keine gemeinsamen Orgeln belegt.",
                  )}
            </p>
          )}
        </div>
        <div className="no-key">
          <span>
            <i />
            {t("Person", "Person")}
          </span>
          <span>
            <i />
            {t("Workshop or organisation", "Werkstatt oder Organisation")}
          </span>
          <span>
            <i />
            {t("Selected", "Auswahl")}
          </span>
          {!global && (
            <span>
              <i />
              {t("Starting record", "Ausgangspunkt")}
            </span>
          )}
        </div>
      </section>
      <aside className="no-aside" aria-label={t("Find and compare", "Suchen und vergleichen")}>
        <label className="no-search">
          <Search size={18} aria-hidden="true" />
          <input
            ref={searchField}
            type="search"
            value={query}
            maxLength={100}
            onChange={(e) => changeSearch(e.target.value)}
            aria-label={label}
            placeholder={label}
          />
        </label>
        <div ref={info} className="no-info">
          {selected ? (
            <section ref={detail} tabIndex={-1} aria-label={selected.label} className="no-selected" aria-live="polite">
              <button className="no-dismiss" aria-label={clear} onClick={() => choose()}>
                <X size={17} />
              </button>
              <small>
                {selected.kind === "person" ? "Person" : t("Workshop or organisation", "Werkstatt oder Organisation")}
              </small>
              <h3>{selected.label}</h3>
              <p>
                {count(connections.size)}{" "}
                {connections.size === 1
                  ? t("link in this view", "Verbindung in dieser Ansicht")
                  : t("links in this view", "Verbindungen in dieser Ansicht")}
              </p>
              {selected.review || (shared && partner?.review) ? (
                <p>
                  {t(
                    "There is a note about identity. Check the source records.",
                    "Zur Identität liegt ein Hinweis vor. Bitte prüfen Sie die Quellen.",
                  )}
                </p>
              ) : null}
              {noteHref && <a href={noteHref}>{t("Read identity note", "Hinweis zur Identität lesen")}</a>}
              {shared && partner ? (
                <>
                  <p>
                    <strong>
                      {count(shared)}{" "}
                      {shared === 1
                        ? t("organ in common with", "gemeinsame Orgel mit")
                        : t("organs in common with", "gemeinsame Orgeln mit")}
                    </strong>{" "}
                    {partner.label}
                  </p>
                  <a className="no-primary" href={evidence} onClick={saveCamera}>
                    {t("Compare shared organs", "Gemeinsame Orgeln vergleichen")}
                    <ArrowRight size={16} />
                  </a>
                </>
              ) : null}
              <div className="no-record">
                <a href={(selected.kind === "person" ? "/people/" : "/organizations/") + selected.key.slice(10)}>
                  <BookOpen size={15} />
                  {t("Open record", "Eintrag öffnen")}
                </a>
                <a href={"/organs?builder=" + encodeURIComponent(selected.key)}>
                  {t("Organ catalogue", "Orgelverzeichnis")}
                </a>
              </div>
              {!selected.degree ? (
                <a className="no-primary" href={connectionsHref(actorRef(selected.key), { layer: "organs" }) + "&overview=record"}>
                  <Network size={16} />
                  {t("Direct connections", "Direkte Verbindungen")}
                </a>
              ) : selected.id !== focus?.id && (
                <button onClick={() => switchTo(selected.key)}>
                  <Network size={16} />
                  {t("Start here", "Hier beginnen")}
                </button>
              )}
            </section>
          ) : (
            <>
              {!inSearch && (
                <div className="no-hint">
                  <h3>
                    {global ? t("Choose a group", "Gruppe auswählen") : t("Follow a connection", "Verbindung erkunden")}
                  </h3>
                  {global && (
                    <p>
                      {t(
                        "Each number counts the records in a group. Select a group to zoom in. Groups are only a reading aid.",
                        "Die Zahl zeigt die Anzahl der Einträge in der Gruppe. Wählen Sie eine Gruppe zum Vergrößern. Die Gruppierung dient nur der Übersicht.",
                      )}
                    </p>
                  )}
                  <p>
                    {t(
                      "A line connects builders listed for the same organ. They may have worked years apart.",
                      "Eine Linie verbindet Orgelbauer, die für dieselbe Orgel genannt werden. Sie können in verschiedenen Jahren daran gearbeitet haben.",
                    )}
                  </p>
                  {focus && (
                    <p>
                      {t("Direct links to this builder", "Direkte Verbindungen zum Ausgangspunkt")} ·{" "}
                      <strong>{count(degree.get(focus.id) || 0)}</strong>
                    </p>
                  )}
                  <p>
                    {t(
                      "Choose a point or a name below to see the records.",
                      "Wählen Sie einen Punkt oder einen Namen aus der Liste, um die Belege zu sehen.",
                    )}
                  </p>
                </div>
              )}
              {global && (
                <label className="no-isolates">
                  <input
                    type="checkbox"
                    checked={isolated}
                    onChange={(e) => {
                      unlinked(e.target.checked);
                      go(0);
                    }}
                  />
                  {t("Only records without links", "Nur Einträge ohne Verbindungen")} ({count(isolatedCount)})
                </label>
              )}
            </>
          )}
          <div className="no-list-heading" role="status">
            {selected ? t("Connected records", "Verbundene Einträge") : t("Results", "Treffer")} · {count(list.length)}
          </div>
          {list.length === 0 && (
            <p>
              {selected
                ? t("No links in this view.", "Keine Verbindungen in dieser Ansicht.")
                : t(
                    "Try a shorter name or change the filter.",
                    "Versuchen Sie einen kürzeren Namen oder ändern Sie den Filter.",
                  )}
            </p>
          )}
          <ul className="no-list">
            {list.slice(offset, offset + perPage).map((n) => (
              <li key={n.id}>
                <button onClick={() => choose(n, true, selected)}>
                  <span>
                    {n.label}
                    {n.review && <small>{t("Identity note", "Hinweis zur Identität")}</small>}
                  </span>
                  <small>
                    {selected || (focus && n.id !== focus.id)
                      ? count(connections.get(n.id) || n.weight) + " " + t("shared", "gemeinsam")
                      : count(degree.get(n.id) || 0) +
                        " " +
                        (degree.get(n.id) === 1 ? t("link", "Verbindung") : t("links", "Verbindungen"))}
                  </small>
                </button>
              </li>
            ))}
          </ul>
          {list.length > perPage && (
            <div className="no-pages">
              <button
                aria-label={t("Previous page", "Vorherige Seite")}
                disabled={!offset}
                onClick={() => paginate(offset / perPage - 1)}
              >
                <ChevronLeft size={17} />
              </button>
              <span>
                {count(offset + 1)}–{count(Math.min(offset + perPage, list.length))} / {count(list.length)}
              </span>
              <button
                aria-label={t("Next page", "Nächste Seite")}
                disabled={offset + perPage >= list.length}
                onClick={() => paginate(offset / perPage + 1)}
              >
                <ChevronRight size={17} />
              </button>
            </div>
          )}
        </div>
        <footer className="no-actions">
          <button onClick={() => share(false)}>
            <Copy size={15} />
            {t("Copy link", "Link kopieren")}
          </button>
          <button onClick={() => share(true)}>
            <FolderPlus size={15} />
            {t("Save view", "Ansicht speichern")}
          </button>
          {manual && <input readOnly aria-label="Link" value={location.href} onFocus={(e) => e.target.select()} />}
          {message && (
            <small role="status">
              <Check size={14} />
              {message}
            </small>
          )}
        </footer>
      </aside>
    </div>
  );
}

function readCamera(params: URLSearchParams) {
  const values = params.get("camera")?.split(",").map(Number);
  return values?.length === 3 && values.every(Number.isFinite) ? (values as Camera) : undefined;
}
