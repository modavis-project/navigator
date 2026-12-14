import type { Builder, Overview, PlotEdge, RawIndex } from "./overviewTypes";

export function buildIndex({ nodes, edges }: RawIndex) {
  const adjacency = nodes.map(() => new Map<number, number>());
  const identifiers = new Map<string, number>();
  for (const [a, b, n] of edges) {
    if (
      !Number.isSafeInteger(a) ||
      !Number.isSafeInteger(b) ||
      a < 0 ||
      a >= b ||
      b >= nodes.length ||
      !Number.isSafeInteger(n) ||
      n < 1 ||
      adjacency[a].has(b)
    )
      throw Error("Invalid pair");
    adjacency[a].set(b, n);
    adjacency[b].set(a, n);
  }
  const builders = nodes.map(([short, org, label, review, organs, x, y, group], id): Builder => {
    const degree = adjacency[id].size;
    const key = "MDVS:ENTY:" + short;
    if (
      identifiers.has(key) ||
      !label ||
      group < 0 !== !degree ||
      ![x, y].every((v) => Number.isInteger(v) && v >= 0 && v <= 65535)
    )
      throw Error("Invalid builder");
    identifiers.set(key, id);
    return {
      id,
      label,
      key,
      kind: org ? "organization" : "person",
      review: !!review,
      organs,
      x: x / 65535,
      y: y / 65535,
      group,
      weight: degree,
      degree,
    };
  });

  function around(key: string): Overview | undefined {
    const focus = identifiers.get(key);
    if (focus === undefined) return;
    const peers = adjacency[focus];
    const linked: PlotEdge[] = [];
    const others: Builder[] = [];
    for (const [id, weight] of peers) {
      linked.push([focus, id, weight]);
      let degree = 1;
      for (const [other, n] of adjacency[id]) {
        if (!peers.has(other)) continue;
        degree++;
        if (other > id) linked.push([id, other, n]);
      }
      others.push({ ...builders[id], weight, degree });
    }
    arrange(others);
    const center = { ...builders[focus], x: 0.5, y: 0.5, weight: 0 };
    return { focus, nodes: [center, ...others], edges: linked };
  }
  return { all: { nodes: builders, edges, focus: null }, around };
}

// Neighbours from the same layout group occupy adjacent angular sectors.
// Assign each a distinct position on a golden-angle spiral. Stronger links
// sit nearer the centre. Neither thresholds nor selection move the dots.
function arrange(peers: Builder[]) {
  const n = peers.length;
  const slots = peers
    .map((_, i) => {
      const angle = n < 11 ? (2 * Math.PI * i) / n : i * Math.PI * (3 - Math.sqrt(5));
      const r = n < 11 ? 0.36 : 0.47 * Math.sqrt((i + 5) / (n + 4));
      return { angle: angle % (2 * Math.PI), x: 0.5 + r * Math.cos(angle), y: 0.5 + r * Math.sin(angle), r };
    })
    .sort((a, b) => a.angle - b.angle);
  peers.sort((a, b) => a.group - b.group || b.weight - a.weight || b.degree - a.degree || a.id - b.id);
  for (let i = 0; i < n; ) {
    let end = i + 1;
    while (end < n && peers[end].group === peers[i].group) end++;
    const sector = slots.slice(i, end).sort((a, b) => a.r - b.r);
    for (const { x, y } of sector) {
      peers[i].x = x;
      peers[i++].y = y;
    }
  }
}

export function visibleGraph(graph: Overview, min: number) {
  // At higher minima the focal neighbourhood itself must shrink before
  // counting links between remaining peers. Keep unlinked entries in search.
  const allowed =
    graph.focus === null
      ? null
      : new Set(graph.nodes.filter((n) => n.id === graph.focus || n.weight >= min).map((n) => n.id));
  const degree = new Map<number, number>();
  const edges = graph.edges.filter(([a, b, w]) => {
    if (w < min || (allowed && (!allowed.has(a) || !allowed.has(b)))) return false;
    degree.set(a, (degree.get(a) || 0) + 1);
    degree.set(b, (degree.get(b) || 0) + 1);
    return true;
  });
  const nodes = graph.nodes
    .filter((n) => n.id === graph.focus || degree.has(n.id))
    .map((n) => ({
      ...n,
      degree: degree.get(n.id) || 0,
      weight: allowed ? n.weight : degree.get(n.id) || 0,
    }));
  return { nodes, edges, degree };
}

export function normalise(text: string) {
  return text
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .replace(/ß/g, "ss")
    .replace(/[^\p{L}\p{N}]+/gu, " ")
    .trim();
}
