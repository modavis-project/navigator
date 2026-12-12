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
