import { useId, useLayoutEffect, useRef } from "react";
import { Minus, Plus, Scan } from "lucide-react";
import type { PlotEdge, PlotNode } from "./overviewTypes";
import "./overviewPlot.css";

type Camera = [zoom: number, x: number, y: number];
type Props = {
  nodes: PlotNode[];
  edges: PlotEdge[];
  focus: number | null;
  selected: number | null;
  onSelect: (id: number) => void;
  de: boolean;
  viewKey: string;
  locate: number;
  global: boolean;
  onEdge?: (a: number, b: number) => void;
  onView?: (camera: Camera) => void;
  initialView?: Camera;
  showLinks?: boolean;
};
type Point = { x: number; y: number };
type Mark = Point & {
  record?: PlotNode;
  members?: PlotNode[];
  internal?: number;
  sx: number;
  sy: number;
  radius: number;
  links: Link[];
};
type Link = { a: Mark; b: Mark; weight: number };
type Hit = Mark | Link | null;
type Label = { x: number; y: number; width: number; mark: Mark };
type Scene = { marks: Mark[]; links: Link[] };
type Brush = CanvasRenderingContext2D;
type Actions = { select: (id: number | null, locate: number) => void; zoom: (factor: number) => void };

const green = "#145847",
  ink = "#123e34",
  gold = "#b06011",
  paper = "#fffefa";
const fit: Camera = [1, 0.5, 0.5];
const maxZoom = 48;
const clamp = (x: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, x));
const distance = (a: Point, b: Point) => Math.hypot(a.x - b.x, a.y - b.y);
function mark(x: number, y: number): Mark {
  return { x, y, sx: 0, sy: 0, radius: 0, links: [] };
}

function connect(scene: Scene, a: Mark, b: Mark, weight: number) {
  const link = { a, b, weight };
  a.links.push(link);
  b.links.push(link);
  scene.links.push(link);
  return link;
}

// Resolve sparse actor IDs once. The two scales share the same coordinates.
function prepare({ nodes, edges, global }: Props) {
  const byId = new Map<number, Mark>(),
    byGroup = new Map<number, Mark>();
  const detail: Scene = { marks: [], links: [] },
    overview: Scene = { marks: [], links: [] };
  for (const n of nodes) {
    const m = mark(n.x, n.y);
    m.record = n;
    byId.set(n.id, m);
    detail.marks.push(m);
    if (!global) continue;
    let group = byGroup.get(n.group);
    if (!group) {
      group = mark(0, 0);
      group.members = [];
      byGroup.set(n.group, group);
      overview.marks.push(group);
    }
    group.x += n.x;
    group.y += n.y;
    group.members!.push(n);
  }
  for (const g of overview.marks) {
    g.x /= g.members!.length;
    g.y /= g.members!.length;
  }
  const weights = new Map<number, Map<number, Link>>();
  for (const [i, j, w] of edges) {
    const a = byId.get(i),
      b = byId.get(j);
    if (!a || !b || a === b) continue;
    connect(detail, a, b, w);
    if (!global) continue;
    const left = Math.min(a.record!.group, b.record!.group);
    const right = Math.max(a.record!.group, b.record!.group);
    if (left === right) {
      const g = byGroup.get(left)!;
      g.internal = (g.internal || 0) + 1;
      continue;
    }
    let row = weights.get(left);
    if (!row) weights.set(left, (row = new Map()));
    const existing = row.get(right);
    if (existing) existing.weight++;
    else row.set(right, connect(overview, byGroup.get(left)!, byGroup.get(right)!, 1));
  }
  detail.marks.sort((a, b) => b.record!.weight - a.record!.weight || b.links.length - a.links.length);
  return { byId, byGroup, detail, overview };
}

function line(c: Brush, { a, b }: Link) {
  c.moveTo(a.sx, a.sy);
  c.lineTo(b.sx, b.sy);
}

function symbol(c: Brush, m: Mark, color: string, extra = 0) {
  const { sx: x, sy: y, radius, record } = m;
  const r = radius + extra;
  c.fillStyle = color;
  if (record?.kind === "organ") {
    c.fillRect(x - r, y - r, 2 * r, 2 * r);
    return;
  }
  c.beginPath();
  if (record?.kind === "organization") {
    c.moveTo(x, y - r * 1.22);
    c.lineTo(x + r * 1.22, y);
    c.lineTo(x, y + r * 1.22);
    c.lineTo(x - r * 1.22, y);
    c.closePath();
  } else c.arc(x, y, r, 0, 2 * Math.PI);
  c.fill();
}

function numberMark(c: Brush, m: Mark, active: boolean) {
  symbol(c, m, paper, 2);
  symbol(c, m, active ? "#89480b" : green);
  c.fillStyle = paper;
  c.font = "bold 12px system-ui, sans-serif";
  c.textAlign = "center";
  c.textBaseline = "middle";
  c.fillText(String(m.members!.length), m.sx, m.sy);
}

// A line can open evidence only when its endpoints are unambiguous.
function pick(p: Point, marks: Mark[], links: Link[], touch: boolean): Hit {
  let target: Mark | null = null,
    nearest = Infinity;
  for (const m of marks) {
    const dx = p.x - m.sx,
      dy = p.y - m.sy;
    const r = Math.max(touch ? 17 : 9, m.radius * 1.2 + 3);
    const d = dx * dx + dy * dy;
    if (d < nearest && d <= r * r) {
      target = m;
      nearest = d;
    }
  }
  if (target || links.length > 8000) return target;
  let edge: Link | null = null,
    second = Infinity;
  const pad = touch ? 8 : 4;
  for (const l of links) {
    const { a, b } = l;
    if (
      p.x < Math.min(a.sx, b.sx) - pad ||
      p.x > Math.max(a.sx, b.sx) + pad ||
      p.y < Math.min(a.sy, b.sy) - pad ||
      p.y > Math.max(a.sy, b.sy) + pad
    )
      continue;
    const dx = b.sx - a.sx,
      dy = b.sy - a.sy;
    const t = ((p.x - a.sx) * dx + (p.y - a.sy) * dy) / (dx * dx + dy * dy);
    if (!(t > 0 && t < 1)) continue;
    const d = Math.hypot(p.x - a.sx - dx * t, p.y - a.sy - dy * t);
    if (d < nearest) {
      second = nearest;
      nearest = d;
      edge = l;
    } else if (d < second) second = d;
  }
  return nearest <= pad && second - nearest > pad / 2 ? edge : null;
}

function viewport(view: Camera): Camera {
  const [z, x, y] = view;
  if (!view.every(Number.isFinite) || z <= 1) return fit;
  return [clamp(z, 1, maxZoom), clamp(x, 0, 1), clamp(y, 0, 1)];
}

export default function OverviewPlot(props: Props) {
  const { nodes, edges, viewKey, global, de, selected, focus, locate, showLinks = true } = props;
  const canvas = useRef<HTMLCanvasElement>(null),
    mini = useRef<HTMLCanvasElement>(null);
  const tip = useRef<HTMLDivElement>(null),
    zoomText = useRef<HTMLSpanElement>(null);
  const api = useRef<Actions | null>(null),
    latest = useRef(props);
  const view = useRef({ key: viewKey, camera: viewport(props.initialView || fit), locate });
  const help = useId();
  useLayoutEffect(() => {
    latest.current = props;
  });
  useLayoutEffect(() => {
    const surface = canvas.current!,
      inset = mini.current!,
      tooltip = tip.current!,
      percent = zoomText.current!;
    const buffer = document.createElement("canvas"),
      thumbnail = document.createElement("canvas");
    const screen = surface.getContext("2d"),
      back = buffer.getContext("2d"),
      map = inset.getContext("2d");
    if (!screen || !back || !map) return;
    const { detail, overview, byId, byGroup } = prepare(latest.current);
    const origin = focus == null ? undefined : byId.get(focus);
    const names = new Intl.NumberFormat(de ? "de-DE" : "en-GB");
    if (view.current.key !== viewKey)
      view.current = { key: viewKey, camera: viewport(latest.current.initialView || fit), locate };
    let [zoom, cx, cy] = view.current.camera;
    let choice = selected,
      hovered: Hit = null;
    let w = 0,
      h = 0,
      ratio = 1,
      spanX = 1,
      spanY = 1,
      midX = 0,
      midY = 0;
    let visible: Mark[] = [],
      wires: Link[] = [];
    let boxes: Label[] = [];
    let frame = 0,
      timer = 0,
      idle = false,
      repaint = true;
    const pointers = new Map<number, Point>();
    let down: Point | null = null;
    const grouped = () => global && zoom < 1.65 && nodes.length > 70;
    const center = () => ({ x: midX, y: midY });
    const fromScreen = (p: Point) => ({ x: cx + (p.x - midX) / (spanX * zoom), y: cy + (p.y - midY) / (spanY * zoom) });
    const relative = (e: MouseEvent) => {
      const r = surface.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    };
    function node(id: number | null) {
      const m = id == null ? undefined : byId.get(id);
      return m && grouped() ? byGroup.get(m.record!.group) : m;
    }

    function project(scene: Scene) {
      const sparse = scene.marks.length < 45;
      const pitch = clamp((Math.sqrt(spanX * spanY) * zoom) / 275, 3.5, 21);
      visible = [];
      for (const m of scene.marks) {
        m.sx = midX + (m.x - cx) * spanX * zoom;
        m.sy = midY + (m.y - cy) * spanY * zoom;
        if (m.record) {
          const base = m === origin ? 9 : (sparse ? 5 : 2) + 0.89 * Math.sqrt(Math.min(40, m.record.weight));
          const size = sparse || m === origin ? 1 : clamp(spanX / 580, 0.65, 1);
          m.radius =
            global && !sparse
              ? pitch * (0.21 + 0.032 * Math.min(9, Math.log2(1 + m.record.weight)))
              : Math.min(12, base * size * Math.pow(zoom, 0.26));
        } else {
          m.radius = Math.max(m.members!.length > 99 ? 14 : 11, Math.min(23, 10 + Math.sqrt(m.members!.length) * 0.44));
        }
        if (m.sx >= -20 && m.sx <= w + 20 && m.sy >= -20 && m.sy <= h + 20) visible.push(m);
      }
    }

    // Keep group counts legible even when the dialog is narrow.
    function separate() {
      for (let pass = 0; pass < 34; pass++) {
        for (let i = 0; i < visible.length; i++) {
          const a = visible[i];
          for (let j = 0; j < i; j++) {
            const b = visible[j],
              dx = a.sx - b.sx,
              dy = a.sy - b.sy;
            const d = Math.hypot(dx, dy),
              min = a.radius + b.radius + 5;
            if (d >= min) continue;
            const delta = (min - d) * 0.5,
              x = d ? dx / d : 1,
              y = d ? dy / d : 0;
            a.sx += x * delta;
            a.sy += y * delta;
            b.sx -= x * delta;
            b.sy -= y * delta;
          }
          a.sx = clamp(a.sx, a.radius + 4, w - a.radius - 4);
          a.sy = clamp(a.sy, a.radius + 4, h - a.radius - 54);
        }
      }
    }

    function drawMark(c: Brush, m: Mark, active = false) {
      if (!m.record) return numberMark(c, m, active);
      symbol(c, m, paper, Math.min(1, m.radius * 0.22));
      const color = m.record.kind === "person" ? green : m.record.kind === "organ" ? "#75435d" : "#25597d";
      symbol(c, m, m === origin ? ink : color);
      if (m === origin) symbol(c, m, paper, -4);
    }

    // Only the static layer needs to traverse the complete edge table.
    function drawBase(c: Brush) {
      const scene = grouped() ? overview : detail;
      project(scene);
      if (grouped()) separate();
      c.clearRect(0, 0, w, h);
      wires = [];
      const buckets: Link[][] = [[], [], [], []];
      if (showLinks && (idle || scene.links.length < 5000)) {
        for (const l of scene.links) {
          const { a, b } = l;
          if (Math.max(a.sx, b.sx) < 0 || Math.min(a.sx, b.sx) > w || Math.max(a.sy, b.sy) < 0 || Math.min(a.sy, b.sy) > h)
            continue;
          wires.push(l);
          buckets[l.weight >= 20 ? 3 : l.weight >= 6 ? 2 : l.weight >= 2 ? 1 : 0].push(l);
        }
        for (let i = 0; i < buckets.length; i++) {
          const bucket = buckets[i];
          if (!bucket.length) continue;
          c.strokeStyle = green;
          const dense = global && !grouped() && wires.length > 450;
          c.globalAlpha = dense ? 0.033 + 0.016 * i : grouped() ? 0.1 + 0.052 * i : (wires.length > 450 ? 0.12 : 0.23) + 0.08 * i;
          c.lineWidth = dense ? 0.67 + 0.14 * i : 0.9 + 0.35 * i;
          c.beginPath();
          for (const link of bucket) line(c, link);
          c.stroke();
        }
        c.globalAlpha = 1;
      }
      for (let i = visible.length - 1; i >= 0; i--) drawMark(c, visible[i]);
      percent.textContent = Math.round(100 * zoom) + "%";
      inset.hidden = zoom <= 1;
      if (!inset.hidden) {
        const c = map!;
        c.clearRect(0, 0, 108, 62);
        c.drawImage(thumbnail, 0, 0, 108, 62);
        const dx = midX / (spanX * zoom),
          dy = midY / (spanY * zoom);
        const x = clamp(cx - dx, 0, 1),
          y = clamp(cy - dy, 0, 1);
        const width = Math.max(3, (Math.min(cx + dx, 1) - x) * 100);
        const height = Math.max(3, (Math.min(cy + dy, 1) - y) * 54);
        c.fillStyle = "rgba(188,109,32,.14)";
        c.fillRect(4 + x * 100, 4 + y * 54, width, height);
        c.strokeStyle = gold;
        c.lineWidth = 1.75;
        c.strokeRect(4 + x * 100, 4 + y * 54, width, height);
      }
    }

    function highlight(c: Brush, m: Mark) {
      if (m.sx < 0 || m.sx > w || m.sy < 0 || m.sy > h) return;
      symbol(c, m, paper, 6);
      symbol(c, m, gold, 4);
      drawMark(c, m, true);
    }

    function labels(c: Brush, priority: (Mark | undefined)[]) {
      c.textBaseline = "middle";
      c.textAlign = "left";
      const cap = clamp(Math.floor((w * h) / 30000), 3, 26);
      const candidates = new Set([...priority, ...(idle && visible.length < 600 ? visible.slice(0, 130) : [])]);
      for (const m of candidates) {
        if (!m?.record || m.sx < 0 || m.sx > w || m.sy < 0 || m.sy > h) continue;
        const strong = priority.includes(m);
        c.font = (strong ? "bold 13" : "600 12") + "px system-ui, sans-serif";
        let label = m.record.label;
        const limit = Math.min(w - 25, strong ? 220 : 150);
        if (c.measureText(label).width > limit) {
          let n = Math.min(48, label.length);
          while (n && c.measureText(label.slice(0, n) + "…").width > limit) n--;
          label = label.slice(0, n) + "…";
        }
        const width = c.measureText(label).width + 12,
          x = clamp(m.sx - width / 2, 4, w - width - 4);
        const y = [1, -1]
          .map((side) => m.sy + side * (m.radius + 17))
          .find(
            (y) =>
              y >= 12 &&
              y <= h - 65 &&
              !boxes.some((b) => Math.abs(b.y - y) < 24 && b.x < x + width + 4 && b.x + b.width + 4 > x) &&
              !visible.some((v) => Math.abs(v.sy - y) < 11 + v.radius && v.sx + v.radius > x && v.sx - v.radius < x + width),
          );
        if (y === undefined) continue;
        boxes.push({ x, y, width, mark: m });
        c.fillStyle = strong ? ink : "rgba(255,254,250,.94)";
        c.fillRect(x, y - 10, width, 20);
        c.fillStyle = strong ? paper : ink;
        c.fillText(label, x + 6, y);
        if (boxes.length >= cap) break;
      }
    }

    function draw() {
      frame = 0;
      const c = screen!;
      if (repaint) {
        drawBase(back!);
        repaint = false;
      }
      c.clearRect(0, 0, w, h);
      c.drawImage(buffer, 0, 0, w, h);
      const selection = node(choice),
        target = hovered || selection;
      if (target) {
        const links = "a" in target ? [target] : target.links;
        if (links.length) {
          c.fillStyle = "rgba(255,254,250,.60)";
          c.fillRect(0, 0, w, h);
          c.strokeStyle = links.length === 1 ? gold : green;
          c.globalAlpha = links.length > 200 ? 0.16 : links.length > 60 ? 0.32 : 0.8;
          c.lineWidth = links.length === 1 ? 2.75 : links.length > 200 ? 1.1 : 1.55;
          c.beginPath();
          for (const l of links) line(c, l);
          c.stroke();
          c.globalAlpha = 1;
          for (const l of links) {
            if (l.a !== target) drawMark(c, l.a);
            if (l.b !== target) drawMark(c, l.b);
          }
        }
      }
      if (origin) drawMark(c, origin);
      if (selection) highlight(c, selection);
      if (hovered) {
        if ("a" in hovered) {
          highlight(c, hovered.a);
          highlight(c, hovered.b);
        } else highlight(c, hovered);
      }
      boxes = [];
      if (!grouped()) labels(c, [selection, origin]);
    }

    function schedule(full = false) {
      repaint ||= full;
      if (!frame) frame = requestAnimationFrame(draw);
    }
    function clearHover() {
      tooltip.hidden = true;
      surface.style.cursor = "grab";
      if (hovered) {
        hovered = null;
        schedule();
      }
    }
    function shared(weight: number) {
      return (
        names.format(weight) +
        (de ? (weight === 1 ? " gemeinsame Orgel" : " gemeinsame Orgeln") : weight === 1 ? " shared organ" : " shared organs")
      );
    }
    function describe(hit: Mark | Link) {
      if ("a" in hit) return hit.a.record!.label + " ↔ " + hit.b.record!.label + " · " + shared(hit.weight);
      if (!hit.record) {
        const n = hit.members!.length,
          count = hit.internal || 0;
        const members = names.format(n) + (de ? (n === 1 ? " Eintrag" : " Einträge") : n === 1 ? " record" : " records");
        const links =
          names.format(count) +
          (de
            ? count === 1
              ? " interne Verbindung"
              : " interne Verbindungen"
            : count === 1
              ? " internal link"
              : " internal links");
        return members + " · " + links + (de ? " · Zum Vergrößern auswählen" : " · Select to zoom in");
      }
      if (hit === origin) return hit.record.label + (de ? " · Ausgangspunkt" : " · Starting record");
      if (!global) return hit.record.label + " · " + shared(hit.record.weight);
      const degree = hit.record.degree;
      return (
        hit.record.label +
        " · " +
        names.format(degree) +
        (de ? (degree === 1 ? " Verbindung" : " Verbindungen") : degree === 1 ? " connection" : " connections")
      );
    }
    function hitAt(p: Point, touch: boolean) {
      const box = boxes.find((b) => p.x >= b.x && p.x <= b.x + b.width && Math.abs(p.y - b.y) <= 10);
      if (box) return box.mark;
      return pick(p, visible, grouped() || !latest.current.onEdge ? [] : wires, touch);
    }
    function hover(p: Point) {
      const hit = hitAt(p, false);
      if (!hit) return clearHover();
      if (hit !== hovered) {
        hovered = hit;
        tooltip.textContent = describe(hit);
        tooltip.hidden = false;
        surface.style.cursor = "pointer";
        schedule();
      }
      tooltip.style.left = clamp(p.x + 14, 6, w - tooltip.offsetWidth - 6) + "px";
      tooltip.style.top = (p.y > tooltip.offsetHeight + 32 ? p.y - tooltip.offsetHeight - 25 : p.y + 24) + "px";
    }
    function move(camera: Camera) {
      clearHover();
      view.current.camera = viewport(camera);
      [zoom, cx, cy] = view.current.camera;
      latest.current.onView?.(view.current.camera);
      idle = false;
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        idle = true;
        schedule(true);
      }, 100);
      schedule(true);
    }
    function scale(factor: number, start = center(), end = start) {
      const p = fromScreen(start),
        z = clamp(zoom * factor, 1, maxZoom);
      move([z, p.x - (end.x - midX) / (spanX * z), p.y - (end.y - midY) / (spanY * z)]);
    }
    function activate(p: Point, touch: boolean) {
      const hit = hitAt(p, touch);
      if (!hit) return;
      if ("a" in hit) return latest.current.onEdge?.(hit.a.record!.id, hit.b.record!.id);
      if (hit.record) return latest.current.onSelect(hit.record.id);
      let left = 1,
        top = 1,
        right = 0,
        bottom = 0;
      for (const m of hit.members!) {
        left = Math.min(left, m.x);
        top = Math.min(top, m.y);
        right = Math.max(right, m.x);
        bottom = Math.max(bottom, m.y);
      }
      move([clamp(0.88 / Math.max(0.05, right - left, bottom - top), 1.7, 18), (left + right) / 2, (top + bottom) / 2]);
    }

    function begin(e: PointerEvent) {
      if (e.button !== 0) return;
      clearHover();
      surface.setPointerCapture(e.pointerId);
      pointers.set(e.pointerId, relative(e));
      down = pointers.size === 1 ? relative(e) : null;
    }
    function drag(e: PointerEvent) {
      const was = pointers.get(e.pointerId),
        p = relative(e);
      if (!was) {
        if (!pointers.size && e.pointerType === "mouse") hover(p);
        return;
      }
      if (down && distance(down, p) < 5) return;
      down = null;
      pointers.set(e.pointerId, p);
      if (pointers.size === 1) scale(1, was, p);
      else if (pointers.size === 2) {
        const other = Array.from(pointers.values()).find((q) => q !== p)!;
        const midpoint = (q: Point) => ({ x: (other.x + q.x) / 2, y: (other.y + q.y) / 2 });
        scale(distance(other, p) / Math.max(1, distance(other, was)), midpoint(was), midpoint(p));
      }
      surface.style.cursor = "grabbing";
    }
    function finish(e: PointerEvent) {
      if (!pointers.delete(e.pointerId)) return;
      const p = relative(e);
      if (down && e.type === "pointerup" && distance(down, p) < 5) activate(p, e.pointerType !== "mouse");
      down = null;
      clearHover();
    }
    function wheel(e: WheelEvent) {
      if (e.ctrlKey || e.metaKey || !e.deltaY) return;
      e.preventDefault();
      scale(Math.exp(clamp(-e.deltaY * (e.deltaMode === 0 ? 0.002 : 0.06), -0.5, 0.5)), relative(e));
    }
    function key(e: KeyboardEvent) {
      if (e.altKey || e.metaKey || e.ctrlKey) return;
      const { x, y } = center();
      switch (e.key) {
        case "+":
        case "=":
          scale(1.5);
          break;
        case "-":
          scale(1 / 1.5);
          break;
        case "Home":
        case "0":
          move(fit);
          break;
        case "ArrowUp":
          scale(1, { x, y: y - 70 }, center());
          break;
        case "ArrowDown":
          scale(1, { x, y: y + 70 }, center());
          break;
        case "ArrowLeft":
          scale(1, { x: x - 70, y }, center());
          break;
        case "ArrowRight":
          scale(1, { x: x + 70, y }, center());
          break;
        default:
          return;
      }
      e.preventDefault();
    }
    function recenter(e: MouseEvent) {
      const r = inset.getBoundingClientRect();
      move([zoom, (((e.clientX - r.left) * 108) / r.width - 4) / 100, (((e.clientY - r.top) * 62) / r.height - 4) / 54]);
    }
    function resize() {
      w = Math.max(1, surface.clientWidth);
      h = Math.max(1, surface.clientHeight);
      ratio = clamp(window.devicePixelRatio || 1, 1, 2);
      for (const c of [screen!, back!]) {
        c.canvas.width = Math.round(w * ratio);
        c.canvas.height = Math.round(h * ratio);
        c.setTransform(ratio, 0, 0, ratio, 0, 0);
      }
      spanX = Math.max(1, Math.min(w - 50, (h - 80) * 2.1));
      spanY = Math.max(1, Math.min(h - 92, (w - 45) * 1.17));
      midX = w / 2;
      midY = (h - 46) / 2;
      clearHover();
      schedule(true);
    }

    thumbnail.width = inset.width = 216;
    thumbnail.height = inset.height = 124;
    map.setTransform(2, 0, 0, 2, 0, 0);
    const dots = thumbnail.getContext("2d")!;
    dots.fillStyle = nodes.length > 1000 ? "rgba(20,88,71,.34)" : green;
    const size = nodes.length > 1000 ? 1.1 : 3;
    for (const n of nodes) dots.fillRect(8 + n.x * 200 - size / 2, 8 + n.y * 108 - size / 2, size, size);
    const observer = new ResizeObserver(resize);
    observer.observe(surface);
    idle = true;
    resize();
    api.current = {
      zoom: (factor) => (factor ? scale(factor) : move(fit)),
      select(id, signal) {
        choice = id;
        const m = id == null ? undefined : byId.get(id);
        if (m && view.current.locate !== signal) {
          view.current.locate = signal;
          move([Math.max(zoom, global ? 7 : 2), m.x, m.y]);
        } else schedule();
      },
    };
    surface.addEventListener("pointerdown", begin);
    surface.addEventListener("pointermove", drag);
    surface.addEventListener("pointerleave", clearHover);
    surface.addEventListener("pointerup", finish);
    surface.addEventListener("pointercancel", finish);
    surface.addEventListener("lostpointercapture", finish);
    surface.addEventListener("wheel", wheel, { passive: false });
    surface.addEventListener("keydown", key);
    inset.addEventListener("click", recenter);
    return () => {
      api.current = null;
      observer.disconnect();
      window.clearTimeout(timer);
      cancelAnimationFrame(frame);
      surface.removeEventListener("pointerdown", begin);
      surface.removeEventListener("pointermove", drag);
      surface.removeEventListener("pointerleave", clearHover);
      surface.removeEventListener("pointerup", finish);
      surface.removeEventListener("pointercancel", finish);
      surface.removeEventListener("lostpointercapture", finish);
      surface.removeEventListener("wheel", wheel);
      surface.removeEventListener("keydown", key);
      inset.removeEventListener("click", recenter);
    };
  }, [nodes, edges, viewKey, global, de, focus, showLinks]);
  useLayoutEffect(
    () => api.current?.select(selected, locate),
    [selected, locate, nodes, edges, viewKey, global, de, focus, showLinks],
  );

  const reset = de ? "Gesamtes Netzwerk anzeigen" : "Fit whole network";
  return (
    <div className="overview-plot">
      <span className="overview-plot-help" id={help}>
        {de
          ? "Mit Plus und Minus zoomen, mit den Pfeiltasten den Ausschnitt verschieben und mit 0 das ganze Netzwerk anzeigen. Einträge lassen sich auch über die Liste auswählen."
          : "Use plus and minus to zoom, arrow keys to pan and 0 to show the whole network. You can also select records from the list."}
      </span>
      <canvas
        ref={canvas}
        className="overview-plot-main"
        tabIndex={0}
        role="img"
        aria-label={de ? "Interaktives Netzwerk" : "Interactive network"}
        aria-describedby={help}
      />
      <div ref={tip} className="overview-plot-tip" hidden aria-hidden="true" />
      <div className="overview-plot-tools" role="group" aria-label={de ? "Ansicht ändern" : "View controls"}>
        <button type="button" aria-label={de ? "Verkleinern" : "Zoom out"} onClick={() => api.current?.zoom(1 / 1.5)}>
          <Minus size={17} aria-hidden="true" />
        </button>
        <span ref={zoomText} aria-live="off">
          100%
        </span>
        <button type="button" aria-label={de ? "Vergrößern" : "Zoom in"} onClick={() => api.current?.zoom(1.5)}>
          <Plus size={17} aria-hidden="true" />
        </button>
        <button type="button" title={reset} aria-label={reset} onClick={() => api.current?.zoom(0)}>
          <Scan size={17} aria-hidden="true" />
          <span>{de ? "Alles" : "Fit"}</span>
        </button>
      </div>
      <canvas
        className="overview-plot-mini"
        ref={mini}
        aria-hidden="true"
        hidden
        title={de ? "Ausschnitt verschieben" : "Recenter view"}
      />
    </div>
  );
}
