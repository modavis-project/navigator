import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {createRequire} from "node:module";
import vm from "node:vm";
import test from "node:test";
import * as React from "react";
import {renderToStaticMarkup} from "react-dom/server";
import ts from "typescript";
import {testUiLocale} from "./ui-locale-test-support.mjs";

const require = createRequire(import.meta.url);
const source = readFileSync(new URL("../src/organOverview.tsx", import.meta.url), "utf8");
function compile(code, globals = {}, modules = {}) {
  const context = {exports: {}, URL, require: id => id.endsWith(".css") ? {} : modules[id] || (id === "./uiLocale" ? {useUiLocale: testUiLocale} : require(id)), ...globals};
  vm.runInNewContext(ts.transpileModule(code, {compilerOptions: {
    target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX,
  }}).outputText, context);
  return context;
}
const comparisonHelpers = compile(readFileSync(new URL("../src/sourceComparisonPresentation.ts", import.meta.url), "utf8")).exports;
const venue = compile(readFileSync(new URL("../src/VenueReport.tsx", import.meta.url), "utf8")).exports;
const {OrganOverview} = compile(source, {}, {"./VenueReport": venue, "./sourceComparisonPresentation": comparisonHelpers}).exports;
const organ = {
  mdvsId: "MDVS:ENTY:EXAMPLE", title: "Example organ", pageUrl: "/organs/EXAMPLE", canonicalUrl: "https://w3id.org/modavis/entity/EXAMPLE",
  quickFacts: [], sources: [{id:"s1",source:"src:First catalogue",url:"https://example.org/record"}],
  sourceSummary:{sourceRecords:14,collections:3},
  specificationDescriptions:[{id:"a1",kind:"main",periodLabel:"Undated listing"},{id:"a2",kind:"alternative",periodLabel:"Source account of 1862"}],
  publicProfile:{sections:[{key:"overview",items:[{label:"Source-reported stops",value:"64",source:"Catalogue account",evidenceSummary:"Attributed source summary"}]}]},
  documentedStateSummary:{yearLabel:"1862–2000",assertionCount:29},
  technicalEvidence:{descriptions:[{text:"Long source description",source:"First catalogue"}]},
  sourceComparisons:[{groups:[{groupId:"g1",status:"conflicting"},{groupId:"g2",status:"agreed"}]}],
  virtualInstruments:{linked:2},
};
const props = {
  organ, onOpenTab:()=>{}, facts:React.createElement("p",null,"Essential fact evidence"), factCount:1,
  moreFacts:React.createElement("p",null,"Additional fact evidence"), moreFactCount:2,
  accountContext:React.createElement("p",null,"All account totals and source links"),
  narrative:React.createElement("p",null,"Complete attributed narrative"),
  comparisons:React.createElement("p",null,"Complete conflicting source values"),
};
const render = (component, value) => renderToStaticMarkup(React.createElement(component, value));
test("overview keeps cited venue reports separate from the event review count", () => {
  const reported = render(OrganOverview, {...props, organ: {...organ,
    documentedStateSummary: {...organ.documentedStateSummary, attributionReviewCount: 2},
    locationReadiness: {venueReport: {kind: "destruction", year: 1945, url: "https://example.org/venue", basis: "external_reference"}},
  }});
  assert.match(reported, /Destruction reported · 1945/);
  assert.match(reported, /href="https:\/\/example.org\/venue"/);
  assert.match(reported, /2 events have uncertain attributions/);
  assert.doesNotMatch(render(OrganOverview, props), /Destruction reported|uncertain attribution/);
  assert.equal(render(venue.VenueReport, {evidence: {kind: "loss", basis: "external_reference", url: "javascript:alert(1)"}}), "");
});

const visibleSummary = html => html.slice(0,html.indexOf('<div class="overview-details"'));

test("an initial summary with no quick facts keeps useful source-qualified facts and primary routes visible", () => {
  const html = render(OrganOverview,{...props,facts:[],factCount:0});
  const visible = visibleSummary(html);
  assert.match(visible,/64<\/strong><span>source-reported stops/);
  assert.match(visible,/Catalogue account/);
  assert.match(visible,/Attributed source summary/);
  assert.match(visible,/2 specification descriptions/);
  assert.match(visible,/1862–2000/);
  assert.match(visible,/Dates reported for events/);
  assert.match(visible,/29 source assertions about events/);
  assert.match(visible,/14 source records from 3 collections/);
  assert.match(visible,/do not establish the organ’s present condition/);
  assert.match(visible,/href="\/organs\/EXAMPLE\?tab=specification"/);
  assert.match(visible,/href="\/organs\/EXAMPLE\?tab=history"/);
  assert.match(visible,/href="https:\/\/example.org\/record"/);
  assert.match(visible,/2 linked virtual instruments/);
  assert.doesNotMatch(visible,/Documented facts/);
});

test("sparse metadata never invents zero totals, collection counts or a lack of history", () => {
  const sparse={...organ,sourceSummary:undefined,sourceCount:14,sources:[],publicProfile:undefined,documentedStateSummary:undefined,specificationDescriptions:[],technicalEvidence:undefined,sourceComparisons:[],virtualInstruments:undefined};
  const html=render(OrganOverview,{...props,organ:sparse,facts:[],factCount:0,moreFacts:[],moreFactCount:0});
  const visible=visibleSummary(html);
  assert.match(visible,/Technical details from the available sources/);
  assert.match(visible,/Activities, participants and dates reported by the sources/);
  assert.match(visible,/Source records and their identifiers/);
  assert.doesNotMatch(visible,/0 stops|0 source|14 collections|No dated activities|No history/);
  assert.match(html,/Instrument and source details/);
});

test("qualified aggregate wording stays literal and never becomes a selected maximum", () => {
  const qualified={...organ,publicProfile:{sections:[{key:"overview",items:[{label:"Source-reported stops",value:"Sources differ: 41 and 44; no single total",source:"Two retained accounts"}]}]}};
  const html=render(OrganOverview,{...props,organ:qualified});
  assert.match(visibleSummary(html),/Sources differ: 41 and 44; no single total/);
  assert.doesNotMatch(visibleSummary(html),/class="overview-stop-total"/);
  assert.match(html,/2 compared facts · 1 fact differs between sources/);
});

test("complete secondary evidence stays inside native closed disclosures while differences remain signposted", () => {
  const html=render(OrganOverview,props);
  assert.ok(html.indexOf("Essential fact evidence")<html.indexOf('class="overview-details"'));
  for(const content of ["Additional fact evidence","Complete attributed narrative","Complete conflicting source values","All account totals and source links"]) {
    assert.ok(html.indexOf(content)>html.indexOf('class="overview-details"'),content);
  }
  assert.equal((html.match(/<details class="overview-disclosure/g)||[]).length,4);
  assert.doesNotMatch(html,/<details[^>]*\sopen(?:=|\s|>)/);
  assert.match(html,/<summary><span>Compare source assertions<small>2 compared facts · 1 fact differs between sources/);
});

test("a long source list previews only three links and preserves the route to every source", () => {
  const sources=Array.from({length:7},(_,index)=>({id:"s"+index,source:"src:Source "+index,url:"https://example.org/source/"+index}));
  const html=render(OrganOverview,{...props,organ:{...organ,sources}});
  const visible=visibleSummary(html);
  assert.equal((visible.match(/https:\/\/example.org\/source\//g)||[]).length,3);
  assert.match(visible,/See all source records under Sources and identifiers/);
  assert.match(visible,/href="\/organs\/EXAMPLE\?tab=identifiers"/);
  assert.match(html,/All account totals and source links/);
});

test("zero event assertions are shown only when supplied, without reinterpreting dates as present condition", () => {
  const value={...organ,documentedStateSummary:{assertionCount:0,yearLabel:null},sourceSummary:{sourceRecords:null,collections:null}};
  const html=visibleSummary(render(OrganOverview,{...props,organ:value}));
  assert.match(html,/0 source assertions about events/);
  assert.match(html,/Source records and their identifiers/);
  assert.doesNotMatch(html,/No dated activities|No history|0 source records|present-day/);
});

test("the German summary keeps source names and localizes counts for a single description", () => {
  const GermanOverview = compile(source, {}, {
    "./VenueReport": venue, "./sourceComparisonPresentation": comparisonHelpers,
    "./uiLocale": {useUiLocale: () => testUiLocale("de")},
  }).exports.OrganOverview;
  const sparse = {...organ, specificationDescriptions: organ.specificationDescriptions.slice(0, 1), publicProfile: undefined,
    documentedStateSummary: {assertionCount: 1234, yearLabel: "1957"}, sourceSummary: {sourceRecords: 1, collections: 1}};
  const visible = visibleSummary(render(GermanOverview, {...props, organ: sparse, facts: [], factCount: 0}));
  assert.match(visible, /Quellenlage im Überblick/);
  assert.match(visible, /1 Beschreibung der Disposition/);
  assert.match(visible, /1\.234 Ereignisangaben aus Quellen/);
  assert.match(visible, /1 Quelldatensatz aus 1 Sammlung/);
  assert.match(visible, /First catalogue/);
  assert.doesNotMatch(visible, /Technical details|Specification|Sources and identifiers|0 Register/);
});

test("primary links preserve normal tab actions and modified browser navigation", () => {
  const PureOverview=compile(source,{},{"react":{...React,useId:()=>"test"}, "./VenueReport": venue, "./sourceComparisonPresentation": comparisonHelpers}).exports.OrganOverview;
  const selected=[];
  const tree=PureOverview({...props,onOpenTab:tab=>selected.push(tab)});
  const nodes=[];
  function visit(node) {
    if(Array.isArray(node)){node.forEach(visit);return;}
    if(!React.isValidElement(node))return;
    if(node.type==="a")nodes.push(node);
    visit(node.props.children);
  }
  visit(tree);
  const link=nodes.find(node=>node.props.href==="/organs/EXAMPLE?tab=specification");
  assert.ok(link);
  let prevented=0;
  link.props.onClick({button:0,preventDefault(){prevented++;}});
  assert.deepEqual(selected,["specification"]);assert.equal(prevented,1);
  for(const event of [{button:1},{button:0,metaKey:true},{button:0,ctrlKey:true},{button:0,shiftKey:true},{button:0,altKey:true}]) {
    link.props.onClick({...event,preventDefault(){prevented++;}});
  }
  assert.deepEqual(selected,["specification"]);assert.equal(prevented,1);
});

const app=readFileSync(new URL("../src/App.tsx",import.meta.url),"utf8");
const overviewSource=app.slice(app.indexOf("function OverviewTab("),app.indexOf("function FactReviewModal("));
const integration=compile(overviewSource,{
  useState:React.useState,useMemo:React.useMemo,useEffect:React.useEffect,PUBLIC_OVERVIEW_FACT_LIMIT:6,
  ConnectionEntry: ({id})=>React.createElement("div",{"data-connections":id}),
  OrganOverview,OrganLanding:()=>React.createElement("p",null,"Existing complete landing retained"),
  OrganNarrativeEvidence:()=>React.createElement("p",null,"Existing complete narrative retained"),
  SourceComparisonDisclosure:()=>React.createElement("p",null,"Existing complete comparisons retained"),
  TechnicalSourceComparisons:()=>React.createElement("p",null,"Technical field comparisons retained"),
  PublicFactCard:({fact})=>React.createElement("article",{"data-fact":fact.key},fact.label),
  FactRow:({fact})=>React.createElement("article",{"data-staff-fact":fact.key},fact.label),
  OrganPublicProfileSections:({mode})=>React.createElement("p",null,"Existing staff profile ",mode),
});
const full={...organ,quickFacts:Array.from({length:8},(_,index)=>({key:"f"+index,label:"Fact "+index,normalizerEvidence:[]}))};
const integrationProps={actorId:"",organ:full,onActorIdChange:()=>{},onOrganRefresh:async()=>{},onOpenTab:()=>{},staffMode:false};

test("OverviewTab retains every fact and original evidence component in the public layout", () => {
  const html=render(integration.OverviewTab,integrationProps);
  assert.match(html,/data-connections=/);
  assert.equal((visibleSummary(html).match(/data-fact=/g)||[]).length,6);
  assert.equal((html.match(/data-fact=/g)||[]).length,8);
  for(const marker of ["Existing complete landing retained","Existing complete narrative retained","Existing complete comparisons retained"])assert.match(html,new RegExp(marker));
});

test("staff Overview keeps the original full fact review and profile route", () => {
  const html=render(integration.OverviewTab,{...integrationProps,staffMode:true});
  assert.equal((html.match(/data-staff-fact=/g)||[]).length,8);
  assert.match(html,/Existing staff profile primary/);
  assert.match(html,/Existing staff profile disclosure/);
  assert.match(html,/Existing complete narrative retained/);
  assert.match(html,/Existing complete comparisons retained/);
  assert.doesNotMatch(html,/class="organ-overview"/);
});

test("overview flags related action scope review before its evidence disclosure opens", () => {
  const technicalGroups = [
    {family: "action_system", status: "single_source", assertions: [{sourceRecordId: "french", displayValue: "Transmission mécanique"}]},
    {family: "key_action", status: "single_source", assertions: [{sourceRecordId: "orgbase", displayValue: "Electrical"}]},
  ];
  const html = render(OrganOverview, {...props, organ: {...organ, sourceComparisons: [], technicalEvidence: {comparisonGroups: technicalGroups}}});
  assert.match(html, /overview-disclosure-differences/);
  assert.match(html, /Action descriptions need comparison<\/small>/);
  assert.doesNotMatch(html, /<details[^>]*\sopen(?:=|\s|>)/);
});

test("external reports retain separate subjects, date ranges and references in both languages", () => {
  const report = {
    id: "p1", scope: "predecessor", kind: "destruction", year: 1945, url: "https://example.org/older",
    publisher: "Archive", note: { en: "The earlier instrument was lost.", de: "Das Vorgängerinstrument ging verloren." },
    verifiedOn: "2026-12-01", relatedOrganId: "MDVS:ENTY:FTJR-30J3-3",
  };
  const component = {
    ...report, id: "p2", scope: "component", kind: "restoration", year: 1951, endYear: 1954,
    note: { en: "The case was restored.", de: "Das Gehäuse wurde restauriert." },
    eventId: "event:restoration", contextEventIds: ["event:context"], relatedOrganId: undefined, url: "https://example.org/case",
  };
  const evidence = {
    basis: "external_reference", ...report,
    reports: [
      component,
      { ...report, id: "p3", scope: "instrument", year: null, kind: "relocation",
        note: { en: "The organ was moved.", de: "Die Orgel wurde versetzt." } },
      report,
    ],
  };
  const summary = render(OrganOverview, { ...props, organ: { ...organ, locationReadiness: { venueReport: evidence } } });
  assert.match(summary, /Predecessor · Destruction reported · 1945.*Component · Restoration reported · 1951–1954.*This instrument · Relocation reported · Year unknown/);
  assert.match(summary, /The case was restored/);
  assert.match(summary, /href="\/organs\/FTJR-30J3-3\?tab=history"/);
  assert.match(summary, /href="\/events\/event%3Arestoration"/);
  assert.match(summary, /href="\/events\/event%3Acontext"/);
  const event = render(venue.VenueReport, { evidence, eventId: "event:restoration" });
  assert.match(event, /External evidence · Component · Restoration reported · 1951–1954/);
  assert.match(event, /The case was restored/);
  assert.doesNotMatch(event, /Predecessor|Relocation reported/);
  assert.match(render(venue.VenueReport, { evidence, eventId: "event:context" }), /Historical context · Component/);
  assert.equal(render(venue.VenueReport, { evidence, eventId: "event:unrelated" }), "");
  assert.match(summary, /href="https:\/\/example.org\/case"/);
  assert.match(summary, /dateTime="2026-12-01"/i);
  assert.doesNotMatch(summary, /This instrument · Destruction/);
  const compact = render(venue.VenueReport, { evidence, compact: true });
  assert.match(compact, /Predecessor · Destruction reported · 1945/);
  assert.match(compact, /Component · Restoration reported · 1951–1954/);
  assert.doesNotMatch(compact, /The case was restored/);

  const de = compile(readFileSync(new URL("../src/VenueReport.tsx", import.meta.url), "utf8"), {},
    { "./uiLocale": { useUiLocale: () => testUiLocale("de") } }).exports;
  const detail = render(de.VenueReport, { evidence });
  assert.match(detail, /Vorgängerinstrument · Zerstörung belegt · 1945/);
  assert.match(detail, /Das Gehäuse wurde restauriert/);
  assert.match(detail, /Versetzung belegt · Jahr unbekannt/);
  assert.doesNotMatch(detail, /Predecessor|The case was restored/);
  const select = render(de.HistoricalStatusFilter, { value: "partial_loss", onChange() {} });
  assert.match(select, /Teilverlust belegt/);
  assert.equal((select.match(/<option /g) || []).length, 11);
  for (const invalid of [{ scope: "unknown" }, { url: "javascript:alert(1)" }, { url: "https://wrong@example.org" }]) {
    assert.equal(render(venue.VenueReport, { evidence: { ...evidence, reports: [{ ...report, ...invalid }] } }), "");
  }
});
