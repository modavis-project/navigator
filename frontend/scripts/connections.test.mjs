import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import test from "node:test";
import ts from "typescript";

const source = readFileSync(new URL("../src/connectionNetwork.ts", import.meta.url), "utf8");
const context = { exports: {}, URLSearchParams };
vm.runInNewContext(ts.transpileModule(source, {compilerOptions: {
  target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
}}).outputText, context);

const { connectionsHref, readSelection, networkParams, fetchNetwork } = context.exports;
const focus = {id:"MDVS:ENTY:8Z9J-A25M-M", type:"actor"};

test("the overview starts at the originating record and keeps its selection", () => {
  const {explorerHref, overviewScope} = context.exports;
  assert.equal(overviewScope(), "all");
  for (const [type,id,layer,scope] of [
    ["actor","9ZSB-TT52-2","organs","focus"],
    ["actor","0177-F0ZZ-Z","shared","focus"],
    ["organ","7P80-55QP-P","builders","record"],
  ]) {
    const record = {type,id:"MDVS:ENTY:"+id};
    const view = {layer, selected:focus.id, page:3, q:"Gotha"};
    const p = new URL(explorerHref(record,view,"current"),"https://navigator.modavis.org").searchParams;
    assert.equal(p.get("overview"),scope);
    assert.equal(p.get("type"),type);
    assert.equal(p.get("focus"),record.id);
    assert.equal(p.get("reader"),"current");
    assert.equal(p.has("center"),false);
    assert.equal(readSelection(p,"").selected,focus.id);
    assert.equal(readSelection(p,"").page,3);
  }
});

test("direct connections retain the edition and deliberate builder choice without stale diagram state", () => {
  const record = {id:"MDVS:ENTY:7P80-55QP-P",type:"organ"};
  const previous = new URLSearchParams({edition:"edition",center:focus.id,overview:"all",mark:"obsolete",camera:"old"});
  const href = context.exports.recordViewHref(connectionsHref(record,{layer:"places",q:"Gotha"},"reader"),previous);
  const p = new URL(href,"https://navigator.modavis.org").searchParams;
  assert.deepEqual(Object.fromEntries(p),{
    focus:record.id,type:"organ",layer:"places",find:"Gotha",reader:"reader",
    overview:"record",edition:"edition",center:focus.id,
  });
});

test("shared graph URLs preserve search, late pages, nodes, filters and pinned versions", () => {
  const view = {layer:"shared",page:264,q:"Mühleisen + fils",kind:"organization",
    bucket:"5+",cross:true,selected:"MDVS:ENTY:SADS-Y14M-M",list:true,other:"",
    snapshot:"a".repeat(64),assessment:"b".repeat(64)};
  const url = new URL(connectionsHref(focus,view),"https://navigator.modavis.org");
  assert.equal(url.pathname,"/connections");
  assert.equal(url.searchParams.get("identity"),view.assessment);
  assert.ok(!url.searchParams.has("assessment"));
  const parsed = readSelection(url.searchParams,"organs");
  assert.deepEqual({...parsed},view);
  const api = networkParams(focus.id,parsed,8);
  assert.equal(api.get("q"),view.q);
  assert.equal(api.get("limit"),"8");
  assert.equal(api.get("assessment"),view.assessment);
  assert.equal(api.get("bucket"),"5+");
  assert.equal(api.get("crosslinks"),"yes");
  assert.ok(!api.has("selected"));
});

test("pair queries preserve organ search and exclude filters on peer type and weight", () => {
  const view = readSelection(new URLSearchParams("layer=joint&other=xyz&bucket=1&kind=person&find=Basel&cross=yes&page=-2"),"");
  assert.deepEqual(Object.fromEntries(networkParams(focus.id,view,8)),{
    actor:focus.id,mode:"joint",page:"0",limit:"8",other:"xyz",q:"Basel",
  });
});

test("comparison links keep separate event identities and point back to the same instrument",async () => {
  const pair = {id:"pair-1",organ:"organ-1",label:"Basel",organHref:"/organs/organ-1",
    left:[{date:"1771",role:"enlargement",sourceActivity:"activity",activity:"activity",source:"orgbase",sourceUrl:"/source/1"}],
    right:[{date:"1718",role:"new organ",eventUrl:"/events/1"}]};
  const data = {focus,other:{id:"other"},items:[pair],total:1,offset:0,publicCoreSha256:"current"};
  context.fetch = async()=>({ok:true,json:async()=>data});
  const view = readSelection(new URLSearchParams("layer=earlier&other=other"),"");
  const response = await fetchNetwork(focus.id,view,8,false);
  const item = response.items[0];
  assert.equal(item.organId,pair.organ);
  assert.equal(item.id,pair.id);
  assert.equal(item.edge,"1771");
  assert.equal(item.otherEdge,"1718");
  assert.equal(item.comparison.left[0].sourceHref,"/source/1");
  assert.equal(item.comparison.left[0].detail,"activity");
  assert.equal(item.comparison.right[0].href,"/events/1");
  await assert.rejects(fetchNetwork(focus.id,{...view,snapshot:"old"},8,false),/409/);
});

const overview = { exports: {} };
vm.runInNewContext(ts.transpileModule(
  readFileSync(new URL("../src/overviewGraph.ts", import.meta.url), "utf8"),
  {compilerOptions: {target:ts.ScriptTarget.ES2022, module:ts.ModuleKind.CommonJS}},
).outputText, overview);
const {buildIndex, visibleGraph, normalise} = overview.exports;
const indexFixture = {
  nodes: Array.from({length:6}, (_, i) => ["A"+i, i%2, "Builder "+i, +(i===2), 8, i, 5-i, i===5?-1:0]),
  edges: [[0,2,2],[0,3,7],[0,4,1],[1,2,4],[2,3,3],[2,4,1]],
};

test("a focal network includes lateral links, skips second-degree strangers and keeps identity flags", () => {
  const idx=buildIndex(indexFixture);
  const local=idx.around("MDVS:ENTY:A0");
  assert.equal(local.focus,0);
  assert.deepEqual(Array.from(local.nodes,n=>n.id).sort(),[0,2,3,4]);
  assert.equal(local.nodes.find(n=>n.id===2).review,true);
  assert.equal(local.edges.length,5);
  const before=local.nodes.find(n=>n.id===2);
  const atTwo=visibleGraph(local,2);
  assert.equal(atTwo.nodes.length,3);
  assert.equal(atTwo.edges.length,3);
  assert.equal(atTwo.degree.get(2),2);
  assert.equal(atTwo.nodes.find(n=>n.id===2).x,before.x);
  assert.equal(visibleGraph(local,10).nodes.length,1);
  assert.equal(visibleGraph(local,1).edges.length,5);
  assert.equal(idx.around("bad"),undefined);
  assert.equal(idx.around("MDVS:ENTY:A5").nodes.length,1);
  assert.equal(idx.all.nodes.length,6);
  assert.equal(visibleGraph(idx.all,1).nodes.length,5);
  assert.equal(visibleGraph(idx.all,2).edges.length,4);
  assert.equal(normalise(" GROẞ & Mühleisen"),"gross muhleisen");
});

test("inconsistent network inputs fail before display", () => {
  for (const invalid of [[0,2,2],[2,1,1],[3,3,1],[1,9,1],[1,3,0]]) {
    assert.throws(()=>buildIndex({...indexFixture,edges:[...indexFixture.edges,invalid]}),/Invalid pair/);
  }
  assert.throws(()=>buildIndex({...indexFixture,edges:[]}),/Invalid builder/);
});

test("large networks keep every direct neighbour, including records beyond the page limit", () => {
  const n=3000;
  const graph=buildIndex({
    nodes:Array.from({length:n+1},(_,i)=>["N"+i,i%2,"Builder "+i,0,1,i,0,i%5]),
    edges:Array.from({length:n},(_,i)=>[0,i+1,1]),
  }).around("MDVS:ENTY:N0");
  assert.equal(graph.edges.length,n);
  assert.equal(graph.nodes.length,n+1);
  assert.equal(new Set(graph.nodes.map(row=>[row.x,row.y].join())).size,n+1);
});

test("the overview accepts another host only with matching data and query versions", async () => {
  const script = ts.transpileModule(
    readFileSync(new URL("../src/overviewWorker.ts", import.meta.url), "utf8"),
    {compilerOptions: {target:ts.ScriptTarget.ES2022, module:ts.ModuleKind.CommonJS}},
  ).outputText;
  const {sha256, records, links, ...meta} =
    JSON.parse(readFileSync(new URL("../src/overviewManifest.json", import.meta.url), "utf8"));
  const bytes = new TextEncoder().encode(JSON.stringify({meta,...indexFixture}));
  const pin = {...meta, records:indexFixture.nodes.length, links:indexFixture.edges.length,
    sha256:Buffer.from(await crypto.subtle.digest("SHA-256",bytes)).toString("hex")};
  for (const [reader, live, expected] of [
    [meta.readSnapshot, null, null],
    ["another origin", meta, null],
    ["another origin", {...meta,querySha256:"changed"}, "failed"],
    [undefined, {...meta,connectionIndexSha256:"changed"}, "failed"],
  ]) {
    const replies = [], requests = [];
    const self = {postMessage:reply => replies.push(reply)};
    vm.runInNewContext(script, {
      exports:{}, self, TextDecoder, URLSearchParams, crypto,
      require: name=>name === "./overviewGraph" ? overview.exports : {default:pin},
      fetch: async path => {
        requests.push(path);
        if (path.startsWith("/network/")) return new Response(bytes);
        return Response.json(live);
      },
    });
    await self.onmessage({data:{key:"",reader}});
    assert.equal(replies[0].error,expected);
    if (!expected) await self.onmessage({data:{key:"MDVS:ENTY:A0",reader}});
    assert.deepEqual(requests.filter(path=>path.startsWith("/network/")),
      ["/network/builder-network-"+pin.sha256+".json"]);
    const verification = requests.filter(path=>path.startsWith("/api/"));
    assert.equal(verification.length,live ? 1 : 0);
    if (live) assert.equal(new URL(verification[0],"https://example.org").searchParams.get("limit"),"1");
  }
});
