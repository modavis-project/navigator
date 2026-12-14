import manifest from "./overviewManifest.json";
import { buildIndex } from "./overviewGraph";
import type { RawIndex } from "./overviewTypes";

// The reader snapshot also includes the installation URL. Other origins
// must match the underlying data and query, even when the host differs.
async function checkReader() {
  const params = new URLSearchParams({
    actor: "MDVS:ENTY:HP7R-VT8E-E", mode: "shared", limit: "1",
    snapshot: manifest.publicCoreSha256, assessment: manifest.identityEvidenceSha256,
  });
  const reply = await fetch("/api/research-exploration/network?" + params);
  if (!reply.ok) throw Error("Reader unavailable");
  const live = await reply.json();
  const keys = ["publicCoreSha256", "connectionIndexSha256", "identityEvidenceSha256",
    "researchIndexSha256", "querySha256"] as const;
  if (keys.some(key => live[key] !== manifest[key])) throw Error("Reader mismatch");
}

async function openIndex(reader?: string) {
  const { sha256, records, links, ...binding } = manifest;
  const [response] = await Promise.all([
    fetch("/network/builder-network-" + sha256 + ".json", { cache: "force-cache" }),
    reader === manifest.readSnapshot ? undefined : checkReader(),
  ]);
  if (!response.ok) throw Error("Network unavailable");
  const bytes = await response.arrayBuffer();
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  if (Array.from(hash, (v) => v.toString(16).padStart(2, "0")).join("") !== sha256) throw Error("Digest mismatch");
  const index: RawIndex = JSON.parse(new TextDecoder().decode(bytes));
  if (
    Object.entries(binding).some(([k, v]) => index.meta[k] !== v) ||
    index.nodes.length !== records ||
    index.edges.length !== links
  )
    throw Error("Wrong edition");
  return buildIndex(index);
}

let pending: ReturnType<typeof openIndex> | undefined;
self.onmessage = async ({ data: { key, reader } }: MessageEvent<{key: string; reader?: string}>) => {
  try {
    const index = await (pending ??= openIndex(reader));
    const graph = key ? index.around(key) : index.all;
    self.postMessage({ key, graph, error: graph ? null : "unknown" });
  } catch {
    self.postMessage({ key, error: "failed" });
  }
};
