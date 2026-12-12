import type { GraphFocus, GraphPage, GraphRecord } from "./connectionTypes";

type Example = {
  label: string;
  division?: string;
  pitch?: string;
  href: string;
  source: string;
  sourceHref: string;
};

type Wording = {
  id: string;
  label: string;
  family: string;
  href: string;
  organs: number | null;
  occurrences: number;
  localOccurrences: number;
  examples: Example[];
};

type Wordings = {
  organ: string;
  publicCoreSha256: string;
  items: Wording[];
  total: number;
  offset: number;
  hasMore: boolean;
};

const names: Record<string, [string, string]> = {
  stops: ["Stop", "Register"],
  divisions: ["Division", "Werk"],
  key_action: ["Key action", "Spieltraktur"],
  stop_action: ["Stop action", "Registertraktur"],
  action_system: ["Action", "Traktur"],
  windchests: ["Windchest", "Windlade"],
  wind_system: ["Wind supply", "Windversorgung"],
  wind_pressure: ["Wind pressure", "Winddruck"],
  accessory: ["Accessory", "Spielhilfe"],
  coupler: ["Coupler", "Koppel"],
  keyboard: ["Keyboard", "Klaviatur"],
  console: ["Console", "Spieltisch"],
  case: ["Case", "Gehäuse"],
  compound_stop: ["Compound stop", "Gemischtes Register"],
  manual_compass: ["Manual compass", "Manualumfang"],
  pedal_compass: ["Pedal compass", "Pedalumfang"],
  manual_total: ["Manual count", "Manualzahl"],
  stop_total: ["Stop count", "Registerzahl"],
  rank_total: ["Rank count", "Reihenzahl"],
  pipe_total: ["Pipe count", "Pfeifenzahl"],
  pitch_standard: ["Pitch standard", "Stimmton"],
  temperament: ["Temperament", "Stimmung"],
  functional_pipe_position: ["Pipe position", "Pfeifenposition"],
};

export async function fetchTerms(
  focus: GraphFocus, page: number, size: number, q: string, de: boolean, signal: AbortSignal,
): Promise<GraphPage> {
  const params = new URLSearchParams({ organ: focus.id, page: String(page), limit: String(size) });
  if (q) params.set("q", q);
  const response = await fetch("/api/research-exploration/organ-terms?" + params, { signal });
  if (!response.ok) throw new Error(String(response.status));
  const result: Wordings = await response.json();
  if (result.organ !== focus.id) throw new Error("409");
  const format = new Intl.NumberFormat(de ? "de" : "en");
  const items = result.items.map((row): GraphRecord => {
    const kind = names[row.family]?.[de ? 1 : 0] || row.family;
    const count = format.format(row.organs ?? row.occurrences);
    const detail = row.organs === null
      ? de ? count + " Belege im Bestand" : count + " occurrences in the dataset"
      : de ? count + (row.organs === 1 ? " Orgeldatensatz" : " Orgeldatensätze")
        : count + (row.organs === 1 ? " organ record" : " organ records");
    const evidence = row.examples.map(example => ({
      label: example.label,
      detail: [example.division, example.pitch].filter(Boolean).join(" · "),
      href: example.href, source: example.source, sourceHref: example.sourceHref,
    }));
    const note = row.localOccurrences > evidence.length
      ? de ? `Hier sind ${evidence.length} von ${row.localOccurrences} Belegen zu dieser Orgel aufgeführt.`
        : `Showing ${evidence.length} of ${row.localOccurrences} occurrences for this organ.`
      : undefined;
    return { id: row.id, label: row.label, kind, edge: kind, detail, href: row.href, evidence, note };
  });
  return {
    items, total: result.total, offset: result.offset, hasMore: result.hasMore, snapshot: result.publicCoreSha256,
    note: de
      ? "Die Zahlen gelten für den gesamten Bestand einschließlich dieser Orgel. Gleiche Bezeichnungen können unterschiedliche Bauteile meinen. Die Belege stammen aus den Quellen zu dieser Orgel."
      : "Counts cover the whole dataset, including this organ. Identical wording can refer to different components. The examples come from this organ’s sources.",
  };
}
