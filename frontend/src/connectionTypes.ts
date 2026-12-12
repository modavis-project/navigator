export type GraphNode = {
  id: string;
  label: string;
  kind: string;
  href?: string;
  detail?: string;
  edge?: string;
  otherEdge?: string;
  direction?: "in" | "out";
  derived?: boolean;
};

export type CrossLink = { from: string; to: string; evidenceHref?: string; label: string };

export type GraphEvidence = {
  label: string;
  href?: string;
  detail?: string;
  source?: string;
  sourceHref?: string;
};
export type GraphRecord = GraphNode & {
  evidence?: GraphEvidence[];
  note?: string;
  actor?: boolean;
  organ?: boolean;
};
export type GraphPage = {
  items: GraphRecord[];
  total: number;
  offset: number;
  hasMore: boolean;
  snapshot?: string;
  note?: string;
};
export type GraphFocus = GraphNode & { type: "actor" | "organ" };
