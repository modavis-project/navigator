import { useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { ArrowLeft, ArrowRight, Building2, CalendarDays, FileText, GripVertical, MapPin, Maximize, Music2, Pin, RotateCcw, Undo2, UserRound, ZoomIn, ZoomOut } from "lucide-react";
import { explorerHref } from "./connectionNetwork";
import type { CrossLink, GraphNode } from "./connectionTypes";
import "./connectionCanvas.css";

type Props = {
  focus: GraphNode;
  other?: GraphNode;
  nodes: GraphNode[];
  selected: string;
  onSelect: (id: string) => void;
  large: boolean;
  links?: CrossLink[];
  de: boolean;
  layoutKey: string;
};

type Point = { x: number; y: number };
type Layout = { positions: Record<string, Point>; pinned: string[] };
type Wire = { d: string; selected: boolean; derived?: boolean; cross?: boolean };
const home: Layout = { positions: {}, pinned: [] };
const storage = "modavis.connections.layouts.v1";
const crossLinkThreshold = 12;
const clamp = (x: number, min: number, max: number) => Math.min(max, Math.max(min, x));

function layouts(): [string, Layout][] {
  try {
    const data = JSON.parse(sessionStorage.getItem(storage) || "[]");
    return Array.isArray(data) ? data.filter(row => Array.isArray(row) && row[1]?.positions && Array.isArray(row[1]?.pinned)) : [];
  } catch { return []; }
}

function persist(key: string, layout: Layout) {
  const recent = layouts().filter(([k]) => k !== key).slice(-19);
  if (layout.pinned.length || Object.keys(layout.positions).length) recent.push([key, layout]);
  try { sessionStorage.setItem(storage, JSON.stringify(recent)); } catch { /* The in-memory layout still works. */ }
}

function recordIcon(kind: string) {
  switch (kind.toLowerCase()) {
    case "person": case "actor": return UserRound;
    case "organization": case "organisation": case "workshop": return Building2;
    case "ort": case "gebiet": case "place": case "area": return MapPin;
    case "orgel": case "organ": case "instrument": return Music2;
    case "ereignis": case "event": case "activity": return CalendarDays;
    default: return FileText;
  }
}

// Measure the actual card boxes so translated labels and wrapped names determine the wire endpoints.
function paths(board: HTMLElement, props: Props, stacked: boolean): Wire[] {
  const origin = board.getBoundingClientRect();
  const scale = origin.width / board.offsetWidth;
  if (!scale) return [];
  const cards = new Map(Array.from(board.querySelectorAll<HTMLElement>("[data-card]"), card => {
    const r = card.getBoundingClientRect();
    const l = (r.left - origin.left) / scale, t = (r.top - origin.top) / scale;
    return [card.dataset.card!, { l, t, r: l + r.width / scale, b: t + r.height / scale, y: t + r.height / (2 * scale) }];
  }));
  const result: Wire[] = [];
  for (const [i, node] of props.nodes.entries()) {
    const target = cards.get(String(i));
    if (!target) continue;
    for (const source of ["focus", "other"]) {
      const start = cards.get(source);
      if (!start) continue;
      const left = stacked ? source === "other" : target.l < start.l;
      const a = left ? -1 : 1;
      const endX = left ? target.r : target.l;
      let d: string;
      if (stacked) {
        const rail = left ? start.r - 5 : start.l + 5;
        const bend = target.y - a * 7;
        d = `M${rail} ${left ? start.t : start.b} V${bend} Q${rail} ${target.y} ${rail + a * 7} ${target.y} H${endX}`;
      } else {
        const x = left ? start.l : start.r;
        const gap = endX - x;
        d = `M${x} ${start.y} C${x + gap * .28} ${start.y} ${x + gap * .16} ${target.y} ${x + gap * .57} ${target.y} H${endX}`;
      }
      result.push({ d, selected: node.id === props.selected, derived: node.derived });
    }
  }
  const index = new Map(props.nodes.map((node, i) => [node.id, String(i)]));
  for (const link of props.links || []) {
    const selected = link.from === props.selected || link.to === props.selected;
    if ((props.links?.length || 0) > crossLinkThreshold && !selected) continue;
    const a = cards.get(index.get(link.from)!), b = cards.get(index.get(link.to)!);
    if (!a || !b || a === b) continue;
    const left = (a.r + b.r) / 2 < board.offsetWidth / 2;
    const x = left ? a.l : a.r, end = left ? b.l : b.r;
    const rail = left ? 1 : board.offsetWidth - 1;
    const d = a.r < b.l || a.l > b.r
      ? `M${a.l < b.l ? a.r : a.l} ${a.y} Q${board.offsetWidth / 2} 0 ${a.l < b.l ? b.l : b.r} ${b.y}`
      : `M${x} ${a.y} C${rail} ${a.y} ${rail} ${b.y} ${end} ${b.y}`;
    result.push({ d, selected, cross: true });
  }
  return result.sort((a, b) => Number(a.selected) - Number(b.selected));
}

export function ConnectionCanvas(props: Props) {
  const key = JSON.stringify([props.layoutKey, props.large, props.focus.id, props.other?.id, props.nodes.map(n => n.id)]);
  return <Diagram key={key} {...props} layoutKey={key} />;
}

function Diagram(props: Props) {
  const { focus, other, nodes, selected, onSelect, large, links, de, layoutKey } = props;
  const viewport = useRef<HTMLDivElement>(null);
  const surface = useRef<HTMLDivElement>(null);
  const hint = useId();
  const [size, setSize] = useState({ width: 0, height: 0 });
  const stacked = size.width < (other ? 690 : 510);
  const split = large && !other && nodes.length > 6 && size.width >= 730;
  const mode = stacked ? "stacked" : split ? "split" : other ? "compare" : "single";
  const [layout, setLayout] = useState<Layout>(() => large ? layouts().find(([k]) => k === layoutKey)?.[1] || home : home);
  const [history, setHistory] = useState<Layout[]>([]);
  const [zoom, setZoom] = useState(1);
  const [wires, setWires] = useState<Wire[]>([]);
  const drag = useRef<{
    pointer: number; start: Point; initial: Point; moved: boolean;
    card?: HTMLElement; latest?: Point;
  } | null>(null);
  const blockClick = useRef(false);

  useLayoutEffect(() => {
    const board = surface.current!, view = viewport.current!;
    function measure() {
      const width = view.clientWidth, height = board.offsetHeight;
      setSize(old => old.width === width && old.height === height ? old : { width, height });
    }
    const observer = new ResizeObserver(measure);
    observer.observe(view);
    observer.observe(board);
    measure();
    return () => observer.disconnect();
  }, []);

  function redraw() {
    setWires(paths(surface.current!, props, stacked));
  }

  useLayoutEffect(() => {
    const board = surface.current!;
    // A saved desktop arrangement must never hide a card after a resize.
    board.querySelectorAll<HTMLElement>("[data-move]").forEach(card => {
      if (!layout.positions[mode + card.dataset.move!]) return;
      const pos = savedPosition(card);
      card.style.transform = `translate(${pos.x}px,${pos.y}px)`;
    });
    const observer = new ResizeObserver(redraw);
    board.querySelectorAll("[data-card]").forEach(card => observer.observe(card));
    redraw();
    return () => observer.disconnect();
  }, [layout, size, selected, links, de, zoom]);

  useLayoutEffect(() => {
    if (!large) return;
    const view = viewport.current!;
    const current = view.querySelector<HTMLElement>(".conn-node[data-active=true] .conn-paper");
    if (!current) return;
    const box = view.getBoundingClientRect(), card = current.getBoundingClientRect();
    if (card.top < box.top || card.bottom > box.bottom) view.scrollTop += card.top - box.top - 10;
    if (card.left < box.left || card.right > box.right) view.scrollLeft += card.left - box.left - 10;
  }, [selected, large]);

  function commit(next: Layout, undo = false) {
    setHistory(h => undo ? h.slice(0, -1) : [...h.slice(-19), layout]);
    setLayout(next);
    persist(layoutKey, next);
  }

  function adjustZoom(next: number) {
    const view = viewport.current!;
    const ratio = clamp(next, .25, 2.5);
    const x = (view.scrollLeft + view.clientWidth / 2) / zoom;
    const y = (view.scrollTop + view.clientHeight / 2) / zoom;
    setZoom(ratio);
    requestAnimationFrame(() => view.scrollTo(x * ratio - view.clientWidth / 2, y * ratio - view.clientHeight / 2));
  }

  function offset(card: HTMLElement, point: Point): Point {
    const board = surface.current!;
    return {
      x: clamp(point.x, 6 - card.offsetLeft, board.offsetWidth - card.offsetWidth - card.offsetLeft - 6),
      y: clamp(point.y, 6 - card.offsetTop, board.offsetHeight - card.offsetHeight - card.offsetTop - 6)
    };
  }

  function savedPosition(card: HTMLElement) {
    const saved = layout.positions[mode + card.dataset.move!];
    return saved ? offset(card, saved) : { x: 0, y: 0 };
  }

  function pointerDown(e: PointerEvent<HTMLDivElement>) {
    if (!large || e.button !== 0 || !e.isPrimary) return;
    blockClick.current = false;
    const target = e.target as HTMLElement;
    if (target.closest("a, .conn-lock")) return;
    const card = target.closest<HTMLElement>("[data-move]") || undefined;
    if (card && (layout.pinned.includes(card.dataset.move!) || (e.pointerType === "touch" && !target.closest(".conn-grip")))) return;
    if (!card && e.pointerType === "touch") return; // Native scrolling keeps the surrounding page reachable.
    const view = viewport.current!;
    drag.current = {
      pointer: e.pointerId, card, moved: false,
      start: { x: e.clientX, y: e.clientY },
      initial: card ? savedPosition(card) : { x: view.scrollLeft, y: view.scrollTop }
    };
  }

  function pointerMove(e: PointerEvent<HTMLDivElement>) {
    const d = drag.current;
    if (!d || e.pointerId !== d.pointer) return;
    const dx = e.clientX - d.start.x, dy = e.clientY - d.start.y;
    if (!d.moved && Math.hypot(dx, dy) < 5) return;
    if (!d.moved) {
      e.currentTarget.setPointerCapture(e.pointerId);
      d.moved = true;
      blockClick.current = true;
      d.card?.classList.add("conn-moving");
    }
    if (d.card) {
      d.latest = offset(d.card, { x: d.initial.x + dx / zoom, y: d.initial.y + dy / zoom });
      d.card.style.transform = `translate(${d.latest.x}px,${d.latest.y}px)`;
      redraw();
    } else {
      viewport.current!.scrollTo(d.initial.x - dx, d.initial.y - dy);
    }
  }

  function pointerEnd(e: PointerEvent<HTMLDivElement>) {
    const d = drag.current;
    if (!d || e.pointerId !== d.pointer) return;
    drag.current = null;
    if (d.moved && d.card && d.latest) {
      d.card.classList.remove("conn-moving");
      if (e.type === "pointerup") {
        commit({ ...layout, positions: { ...layout.positions, [mode + d.card.dataset.move!]: d.latest } });
      } else {
        d.card.style.transform = `translate(${d.initial.x}px,${d.initial.y}px)`;
        redraw();
      }
    }
  }

  function keyboardMove(e: KeyboardEvent<HTMLDivElement>) {
    if (!large || !e.shiftKey || !["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
    const id = e.currentTarget.dataset.move!;
    if (layout.pinned.includes(id)) return;
    e.preventDefault();
    const pos = savedPosition(e.currentTarget);
    const next = offset(e.currentTarget, {
      x: pos.x + (e.key === "ArrowRight" ? 12 : e.key === "ArrowLeft" ? -12 : 0),
      y: pos.y + (e.key === "ArrowDown" ? 12 : e.key === "ArrowUp" ? -12 : 0)
    });
    commit({ ...layout, positions: { ...layout.positions, [mode + id]: next } });
  }

  const half = Math.ceil(nodes.length / 2);
  const rows = split ? half : nodes.length;
  function placement(id: string, row: string, column: number) {
    const pos = layout.positions[mode + id];
    return {
      gridRow: row, gridColumn: column,
      transform: pos ? `translate(${pos.x}px,${pos.y}px)` : undefined
    };
  }

  function tools(node: GraphNode) {
    if (!large) return null;
    const pinned = layout.pinned.includes(node.id);
    const pin = pinned ? de ? "Fixierung lösen" : "Unpin" : de ? "Karte fixieren" : "Pin card";
    return <div className="conn-card-tools">
      <button type="button" className="conn-lock" title={pin} aria-label={`${pin} · ${node.label}`} onClick={() =>
        commit({ ...layout, pinned: pinned ? layout.pinned.filter(id => id !== node.id) : [...layout.pinned, node.id] })}>
        <Pin size={14} fill={pinned ? "currentColor" : "none"} aria-hidden />
      </button>
      {!pinned && <span className="conn-grip" title={de ? "Karte verschieben" : "Move card"}><GripVertical size={16} aria-hidden /></span>}
    </div>;
  }

  function anchor(node: GraphNode, second = false) {
    const heading = second ? de ? "Vergleich" : "Compared with" : de ? "Fokus" : "Starting record";
    return <div className="conn-anchor" data-move={node.id} data-card={second ? "other" : "focus"}
      data-pinned={layout.pinned.includes(node.id)}
      style={placement(node.id, stacked ? String(second ? rows + 2 : 1) : `1 / span ${Math.max(1, rows)}`, stacked ? 1 : second ? 3 : split ? 2 : 1)}
      onKeyDown={keyboardMove}>
      <span>{heading}</span>
      {node.href ? <a href={node.href} draggable={false}>{node.label}</a> : <strong>{node.label}</strong>}
      {tools(node)}
    </div>;
  }

  function nodeCard(node: GraphNode, i: number) {
    const left = split && i < half;
    const row = stacked ? i + 2 : split && !left ? i + 1 - half : i + 1;
    const col = stacked ? 1 : split ? left ? 1 : 3 : 2;
    const current = node.id === selected;
    const duplicate = nodes.some(n => n.id !== node.id && n.label === node.label);
    const description = [node.detail || node.kind, duplicate && node.id.replace(/^MDVS:[^:]+:/, "")].filter(Boolean).join(" · ");
    const Icon = recordIcon(node.kind);
    const Arrow = (node.direction === "in") !== left ? ArrowLeft : ArrowRight;
    const semantics = node.direction === "in" ? [node.label, node.edge, focus.label] : [focus.label, node.edge, node.label];
    return <div key={node.id} data-move={node.id} data-pinned={layout.pinned.includes(node.id)}
      className="conn-placement" data-left={left} style={placement(node.id, String(row), col)}
      onKeyDown={keyboardMove}>
      <button className="conn-node" type="button" data-conn-id={node.id} data-active={current}
        aria-current={current} onClick={() => onSelect(node.id)}
        aria-label={[...semantics, description, node.otherEdge, other?.label].filter(Boolean).join(" · ")}>
        {(node.edge || node.direction) && <span className="conn-edge" title={focus.label}>
          {node.direction && <Arrow size={14} aria-hidden />}{node.edge}
        </span>}
        <span className="conn-paper" data-card={i}>
          <span className="conn-icon"><Icon size={16} aria-hidden /></span>
          <span className="conn-copy"><strong>{node.label}</strong>{description && <small>{description}</small>}</span>
        </span>
        {other && node.otherEdge && <span className="conn-edge conn-second" title={other.label}>{node.otherEdge}</span>}
      </button>
      {tools(node)}
    </div>;
  }

  const width = size.width || undefined;
  const height = size.height || undefined;
  const name = (id: string) => nodes.find(x => x.id === id)?.label || id;
  return <div className="conn-canvas" data-large={large}>
    {large && <div className="conn-tools" role="group" aria-label={de ? "Diagrammansicht" : "Diagram controls"}>
      <button type="button" disabled={zoom <= .25} onClick={() => adjustZoom(zoom / 1.25)}
        aria-label={de ? "Verkleinern" : "Zoom out"}><ZoomOut aria-hidden size={16} /></button>
      <button type="button" onClick={() => adjustZoom(1)} title={de ? "Originalgröße" : "Actual size"}>{Math.round(zoom * 100)}%</button>
      <button type="button" disabled={zoom >= 2.5} onClick={() => adjustZoom(zoom * 1.25)}
        aria-label={de ? "Vergrößern" : "Zoom in"}><ZoomIn aria-hidden size={16} /></button>
      <button type="button" onClick={() => adjustZoom(Math.min(1, (viewport.current?.clientHeight || 1) / size.height))}>
        <Maximize aria-hidden size={15} />{de ? "Einpassen" : "Fit"}
      </button>
      <button type="button" disabled={!history.length} onClick={() => commit(history[history.length - 1], true)}>
        <Undo2 aria-hidden size={15} />{de ? "Rückgängig" : "Undo"}
      </button>
      <button type="button" onClick={() => {
        if (layout !== home) commit(home);
        setZoom(1);
        viewport.current!.scrollTo(0, 0);
      }}>
        <RotateCcw aria-hidden size={15} />{de ? "Zurücksetzen" : "Reset"}
      </button>
    </div>}
    <div className="conn-viewport" ref={viewport} role="group" tabIndex={large ? 0 : undefined}
      aria-label={de ? "Verbindungen" : "Connections"} aria-describedby={large ? hint : undefined}
      onPointerDown={pointerDown} onPointerMove={pointerMove} onPointerUp={pointerEnd}
      onPointerCancel={pointerEnd} onLostPointerCapture={pointerEnd}
      onClickCapture={e => {
        if (blockClick.current && e.detail > 0) { e.preventDefault(); e.stopPropagation(); }
        blockClick.current = false;
      }}>
      <div className="conn-size" style={{ width: width && width * zoom, height: height && height * zoom }}>
        <div className="conn-board" data-layout={mode} data-pair={!!other} ref={surface}
          style={{ width, transform: `scale(${zoom})` }}>
          <svg className="conn-wires" aria-hidden>
            {wires.map((w, index) => <path key={index} d={w.d} data-cross={w.cross} data-active={w.selected}
              strokeDasharray={w.derived ? "4 3" : undefined} />)}
          </svg>
          {anchor(focus)}
          {nodes.map(nodeCard)}
          {other && anchor(other, true)}
        </div>
      </div>
    </div>
    {large && <small className="conn-hint" id={hint}>{de
      ? "Karten am Griff oder mit Umschalt- und Pfeiltaste verschieben. Die Stecknadel fixiert die Position."
      : "Move a card by its handle or with Shift and arrow keys. Pin a card to lock its position."}</small>}
    {links && links.length > crossLinkThreshold && <small className="conn-hint">{de
      ? "Die ockerfarbenen Linien zeigen die Querverbindungen der ausgewählten Karte. Die Liste enthält alle geladenen Querverbindungen."
      : "Gold lines show cross-links for the selected card. The list includes all loaded cross-links."}</small>}
    {links && links.length > 0 && <details className="conn-cross">
      <summary>{de ? "Querverbindungen" : "Cross-links"} ({links.length})</summary>
      <ul>{links.map((link, i) => <li key={i}>
        <button type="button" onClick={() => onSelect(link.from)}>{name(link.from)}</button>
        {link.evidenceHref ? <a href={link.evidenceHref}>{link.label}</a> : <span>{link.label}</span>}
        <button type="button" onClick={() => onSelect(link.to)}>{name(link.to)}</button>
      </li>)}</ul>
    </details>}
  </div>;
}

export type StoryResult = {
  focus: GraphNode;
  items: (GraphNode & {weight:number; directed:boolean; from:string})[];
  mode: string;
  offset: number;
  publicCoreSha256: string;
  identityEvidenceSha256?: string;
};

export function StoryDiagram({result, ...props}: Pick<Props, "selected"|"onSelect"|"de"|"layoutKey"> & {result:StoryResult}) {
  const format = new Intl.NumberFormat(props.de ? "de-DE" : "en-GB");
  const href = explorerHref({id:result.focus.id,type:"actor"},{
    layer:result.mode, page:Math.floor(result.offset/8), selected:props.selected,
    snapshot:result.publicCoreSha256, assessment:result.identityEvidenceSha256,
  });
  return <>
    <p><a href={href}>{props.de?"Großansicht öffnen":"Open explorer"}</a></p>
    <ConnectionCanvas {...props} large={false} focus={result.focus} nodes={result.items.map(row=>({
      ...row,edge:format.format(row.weight),derived:true,
      direction:row.directed?(row.from===result.focus.id?"out":"in"):undefined,
    }))}/>
  </>;
}
