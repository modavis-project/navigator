const {chromium,firefox}=require(process.env.PLAYWRIGHT_MODULE);const fs=require('node:fs');const assert=require('node:assert/strict');
const base=process.env.BASE_URL,out=process.env.OUTPUT;fs.mkdirSync(out,{recursive:true});
(async()=>{const results=[];try{for(const [name,engine,width] of [['chromium',chromium,1280],['firefox',firefox,390]]){const b=await engine.launch();try{const p=await b.newPage({viewport:{width,height:1000}});p.setDefaultTimeout(30000);const errors=[],checks=[];p.on('pageerror',e=>errors.push(String(e)));const api=async path=>{const r=await p.request.get(base+path);assert.equal(r.status(),200,await r.text());return r.json()};
await p.goto(base+'/vocab/usage/stops?term=Vox%20Humana');await p.getByRole('button',{name:'Explore distributions',exact:true}).click();const section=p.getByRole('region',{name:'Term distributions'});await section.getByText('11,080 matching occurrences',{exact:true}).waitFor();await p.waitForFunction(()=>new URLSearchParams(location.search).has('analysis'));checks.push('Distribution opens from term page with core and analysis snapshot bindings');
await section.getByLabel('Distribution measure').selectOption('accounts');assert((await section.locator('.rx-bar-row strong').first().innerText()).includes('%'));checks.push('Account prevalence uses explicit denominators, not occurrence totals');
await Promise.all([p.waitForResponse(r=>r.url().includes('research-exploration/terms/stops')&&r.url().includes('dimension=country')),section.getByLabel('Distribution group').selectOption('country')]);await section.locator('.rx-table tbody tr').first().waitFor();await p.screenshot({path:out+'/'+name+'-distribution.png'});
const href=await section.locator('.rx-table tbody tr').first().getByRole('link',{name:'Inspect occurrences'}).getAttribute('href');const parsed=new URL(href,base);const exact=await api('/api/vocab/usage/stops?'+parsed.searchParams);await p.goto(base+href);await p.waitForFunction(n=>document.querySelector('.vh-stats strong')?.textContent===n.toLocaleString(),exact.counts.occurrences);await p.getByRole('button',{name:'Clear group filter'}).waitFor();checks.push('Country group opens exact scoped source evidence with matching counts');
await p.getByRole('button',{name:'Clear group filter'}).click();await p.waitForFunction(()=>document.querySelector('.vh-stats strong')?.textContent==='11,080');checks.push('Clearing a group restores the complete exact-wording selection');
await p.getByRole('button',{name:'Explore distributions',exact:true}).click();await section.getByLabel('Distribution group').selectOption('division');await section.getByText('1–15 of 457 groups',{exact:true}).waitFor();let first=await section.locator('.rx-bar-row a').allTextContents();await section.getByRole('button',{name:'Next',exact:true}).click();await section.getByText('16–30 of 457 groups',{exact:true}).waitFor();assert.notDeepEqual(first,await section.locator('.rx-bar-row a').allTextContents());checks.push('All division groups are reachable through server pagination');
let jsonHref=await section.getByRole('link',{name:'Download complete analysis and methods · JSON'}).getAttribute('href');let full=await api(jsonHref);assert.equal(full.items.length,457);assert(full.completeSelection);assert.equal(full.matchingOccurrences,11080);const csvHref=await section.getByRole('link',{name:'Download complete chart table · CSV'}).getAttribute('href');const csv=await p.request.get(base+csvHref);assert.equal(csv.status(),200);assert((await csv.text()).includes('selection_sha256'));checks.push('JSON and CSV exports include the full analysis independently of pagination');
await section.getByLabel('Distribution group').selectOption('period');await section.getByText('1–10 of 10 groups',{exact:true}).waitFor();assert((await section.locator('.rx-bar-row a').allTextContents()).some(t=>t.includes('no single established year')));const saved=p.url();await p.reload();await section.getByText('1–10 of 10 groups',{exact:true}).waitFor();assert.equal(p.url(),saved);checks.push('Qualified period groups retain unestablished dates and survive reload');
await Promise.all([p.waitForResponse(r=>r.url().includes('zeros=yes')&&r.url().includes('research-exploration/terms')),section.getByLabel('Include groups with no matches').check()]);checks.push('Coverage groups with zero matching documentation remain inspectable');
for (const path of ['/organs/5YAY-AGY9-9', '/people/8Z9J-A25M-M']) {
  await p.goto(base + path);
  const entry = p.locator('.connection-entry:visible').first();
  await entry.locator('summary').first().click();
  const link = entry.locator('.cn-top a.cn-open');
  await link.waitFor();
  const contrast = () => link.evaluate(element => {
    const luminance = color => {
      const [r, g, b] = color.match(/[0-9.]+/g).map(Number).map(n => n / 255)
        .map(n => n <= .04045 ? n / 12.92 : ((n + .055) / 1.055) ** 2.4);
      return .2126 * r + .7152 * g + .0722 * b;
    };
    const style = getComputedStyle(element);
    const a = luminance(style.color), b = luminance(style.backgroundColor);
    return (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
  });
  assert(await contrast() >= 4.5, 'Explorer link contrast on ' + path);
  await link.hover();
  assert(await contrast() >= 4.5, 'Explorer link hover contrast on ' + path);
}
checks.push('Explorer links remain legible on instrument and person pages');
for (const [path, scope, summary] of [
  ['/people/9ZSB-TT52-2', 'Around one builder', /Friedrich Christian Knauf.*21 records/],
  ['/organs/7P80-55QP-P', 'Around this organ', /Builders and workshops.*of 3/],
  ['/organizations/0177-F0ZZ-Z', 'Direct connections', /Organs.*of 2/],
]) {
  await p.goto(base + path);
  const entry = p.locator('.connection-entry:visible').first();
  await entry.locator('summary').click();
  await entry.getByRole('link', {name:'Open explorer',exact:true}).click();
  const dialog = p.getByRole('dialog', {name:'Network overview'});
  for (const step of ['initial', 'reopen']) {
    if (step === 'reopen') await p.getByRole('button', {name:'Network overview'}).click();
    await dialog.getByRole('button', {name:scope,pressed:true}).waitFor();
    await dialog.locator('.no-summary, .cn-stats').filter({hasText:summary}).waitFor();
    assert.equal(new URL(p.url()).searchParams.get('focus'),'MDVS:ENTY:' + path.split('/').pop());
    if (scope === 'Around this organ') {
      for (const name of ['Severin Holbeck', 'Friedrich Christian Knauf', 'Waltershausen Orgelbau'])
        await dialog.locator('.conn-node').filter({hasText:name}).waitFor();
    }
    await dialog.getByRole('button', {name:'Close network'}).click();
    await dialog.waitFor({state:'detached'});
  }
}
checks.push('Opening and reopening the overview retains the starting person, organ or workshop');
await p.goto(base + '/featured');
const overviewLink = p.locator('a[href*="overview=focus"]').first();
await overviewLink.click();
const overview = p.getByRole('dialog', { name: 'Network overview' });
await overview.locator('.no-summary').filter({ hasText: '4,863 links' }).waitFor();
await overview.getByRole('searchbox').fill('Steinmeyer');
await overview.locator('.no-list button').filter({ hasText: /Steinmeyer.*27 shared/ }).first().click();
const comparison = await overview.getByRole('link', { name: 'Compare shared organs' }).getAttribute('href');
assert.equal(new URL(comparison, base).searchParams.get('other'), 'MDVS:ENTY:KP39-2XJS-S');
await overview.getByRole('button', { name: 'All builders' }).click();
await overview.locator('.no-summary').filter({ hasText: '59,094 links' }).waitFor();
await overview.getByLabel('Minimum shared organs').selectOption('5');
await overview.locator('.no-summary').filter({ hasText: '2,147 / 59,094 links' }).waitFor();
await overview.getByRole('button', { name: 'Full screen' }).click();
await overview.getByRole('button', { name: 'Exit full screen' }).click();
assert(await overview.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
await overview.getByRole('button', { name: 'Close network' }).click();
await overview.waitFor({state: 'detached'});
checks.push('Featured network opens in a dialog, compares records and filters the full builder index');

await p.goto(base+'/use-cases/builder-workshop-networks?actor=W8AZ-2EJP-P&network=yes');const net=p.getByRole('region',{name:'Interactive builder network'});await net.getByText('1–8 of 163 connections',{exact:true}).waitFor();await p.waitForFunction(()=>new URLSearchParams(location.search).has('assessment'));assert.equal(await net.locator('tbody tr').count(),8);checks.push('Focal network displays eight of 163 connections with explicit scope');
if(width>650){await net.locator('.conn-node').first().focus();await p.keyboard.press('Enter')}else await net.locator('tbody .rx-text-button').first().click();await net.locator('.rx-peer').waitFor();await net.locator('.rx-peer').getByRole('link',{name:'Inspect supporting records'}).waitFor();checks.push('Keyboard or accessible list selection reveals supporting evidence');await p.screenshot({path:out+'/'+name+'-network.png'});
const oldActor=new URL(p.url()).searchParams.get('actor');await net.locator('.rx-peer').getByRole('button',{name:'Explore this actor’s network'}).click();await p.waitForFunction(a=>new URLSearchParams(location.search).get('actor')!==a,oldActor);await net.locator('tbody').waitFor();await p.goBack();await net.getByText('1–8 of 163 connections',{exact:true}).waitFor();assert.equal(new URL(p.url()).searchParams.get('actor'),oldActor);checks.push('Changing focal actor and browser Back preserve the network');
await net.getByRole('button',{name:'Next',exact:true}).click();await net.getByText('9–16 of 163 connections',{exact:true}).waitFor();checks.push('Network pagination exposes further connections');
await net.getByLabel('Network connection type').selectOption('later');await net.getByText('1–8 of 93 connections',{exact:true}).waitFor();const edges=await api('/api/research-exploration/network?actor=W8AZ-2EJP-P&mode=later');assert(edges.items.every(x=>x.directed&&x.from==='MDVS:ENTY:W8AZ-2EJP-P'));const evidence=new URL(edges.items[0].evidenceHref,base);assert.equal(evidence.searchParams.get('section'),'sequences');checks.push('Directed layer links correctly ordered event-sequence evidence');
await net.getByLabel('Network connection type').selectOption('joint');await net.getByText('No qualifying connections for this layer.',{exact:false}).waitFor();checks.push('Empty joint-event layer does not fabricate a connection');
await p.goto(base+'/use-cases/builder-workshop-networks?actor=CSNN-RJ5H-H&network=yes&networkMode=joint');await net.locator('tbody tr').first().waitFor();assert.equal((await net.locator('tbody td').first().innerText()),'2');checks.push('Real joint-event canary retains two source event assertions');
await p.goto(base+'/use-cases/builder-workshop-networks?actor=F4A2-9CQ6-6&network=yes');await net.getByText('The selected builder’s identity remains unresolved.',{exact:false}).waitFor();const nh=await net.getByRole('link',{name:'Download all connections in this layer · JSON'}).getAttribute('href');const nx=await api(nh);assert(nx.completeSelection&&nx.items.length===224&&nx.focus.identityNotes.length);checks.push('Unresolved actor evidence stays explicit; complete network export includes all 224 peers');
assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);assert.deepEqual(errors,[]);results.push({browser:name,width,checks});console.log(name,checks.length,'checks passed');}finally{await b.close()}}fs.writeFileSync(out+'/browser.json',JSON.stringify({status:'passed',results},null,2)+'\n')}catch(e){fs.writeFileSync(out+'/browser.json',JSON.stringify({status:'failed',results,error:String(e)},null,2)+'\n');throw e}})().catch(e=>{console.error(e);process.exit(1)});
