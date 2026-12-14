export type PlotNode = {
  id: number;
  label: string;
  kind: "person" | "organization" | "organ";
  x: number;
  y: number;
  group: number;
  weight: number;
  degree: number;
};
export type PlotEdge = [number, number, number];

export type Builder = PlotNode & {
  key: string;
  review: boolean;
  organs: number;
};
export type Overview = {
  nodes: Builder[];
  edges: PlotEdge[];
  focus: number | null;
};
export type RawIndex = {
  meta: Record<string, unknown>;
  nodes: [string, number, string, number, number, number, number, number][];
  edges: PlotEdge[];
};
