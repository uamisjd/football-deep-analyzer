// Browser test del calendario nella build originale, con dati sintetici.
import assert from 'node:assert/strict';
import http from 'node:http';
import {readFile} from 'node:fs/promises';
import {resolve, relative, sep, extname} from 'node:path';
import {chromium} from 'playwright';
import {addDays, italyDay} from '../src/fda/site/assets/sportscore-helpers.js';

const root = resolve(process.env.FDA_SITE_DIR || 'site');
const mime = {'.html':'text/html', '.css':'text/css', '.js':'text/javascript', '.woff2':'font/woff2'};
const server = http.createServer(async (req,res) => {
  try {
    const name = decodeURIComponent(new URL(req.url,'http://local.invalid').pathname);
    const file = resolve(root, '.' + name + (name.endsWith('/') ? 'index.html' : ''));
    if (relative(root,file).split(sep).includes('..')) { res.writeHead(403).end(); return; }
    const bytes = await readFile(file);
    res.writeHead(200, {'Content-Type':mime[extname(file)] || 'application/octet-stream'}).end(bytes);
  } catch { res.writeHead(404).end(); }
});
await new Promise(resolve => server.listen(0,'127.0.0.1',resolve));
const browser = await chromium.launch({headless:true, args:['--no-sandbox']});
try {
  const page = await browser.newPage({viewport:{width:375,height:812},colorScheme:'dark'});
  let calls=0;
  const today=italyDay(new Date()), tomorrow=addDays(today,1);
  const yesterday=new Date(`${today}T12:00:00Z`); yesterday.setUTCDate(yesterday.getUTCDate()-1);
  const past=yesterday.toISOString().slice(0,10);
  await page.route('https://sportscore.com/api/v1/fixtures/**', async route => {
    calls++;
    const url=new URL(route.request().url()), day=url.searchParams.get('date');
    const matches=day===tomorrow ? [{competition_slug:url.searchParams.get('competition'),
      home:'Squadra A',away:'Squadra B',time:`${day}T12:00:00Z`,status:'upcoming',
      url:'/football/match/example/abc/'}, {competition_slug:url.searchParams.get('competition'),
      home:'Squadra R',away:'Squadra S',time:`${day}T13:00:00Z`,status:'upcoming',status_text:'Delayed',
      url:'/football/match/example/ghi/'}] : day===past ? [{competition_slug:url.searchParams.get('competition'),
      home:'Squadra C',away:'Squadra D',time:`${day}T12:00:00Z`,status:'finished',
      home_score:2,away_score:1,odds:{home:5},url:'/football/match/example/def/'}] : [];
    await route.fulfill({status:200,contentType:'application/json',headers:{'Access-Control-Allow-Origin':'*'},
      body:JSON.stringify({sport:'football',date:day,count:matches.length,matches})});
  });
  await page.route('https://sportscore.com/api/widget/match/**', async route => {
    const url=new URL(route.request().url());
    assert.equal(url.searchParams.get('id'),'abc');
    await route.fulfill({status:200,contentType:'application/json',headers:{'Access-Control-Allow-Origin':'*'},
      body:JSON.stringify({sport:'football',match:{id:'abc',competition_slug:'italian-serie-a',
        home:'Squadra A',away:'Squadra B',home_slug:'squadra-a',away_slug:'squadra-b',
        time:`${tomorrow}T12:00:00Z`,status:'upcoming',odds:{bookmaker:'98765'}}})});
  });
  await page.route('https://sportscore.com/api/widget/standings/**', async route => {
    await route.fulfill({status:200,contentType:'application/json',headers:{'Access-Control-Allow-Origin':'*'},
      body:JSON.stringify({sport:'football',competition_slug:'italian-serie-a',tables:[{rows:[
        {team_slug:'squadra-a',pos:2,p:10,w:6,d:2,l:2,gf:20,ga:9,pts:20,form:'WWDWL'},
        {team_slug:'squadra-b',pos:8,p:11,w:4,d:3,l:4,gf:15,ga:15,pts:15,form:'LDWWD'}]}]})});
  });
  const base=`http://127.0.0.1:${server.address().port}`;
  await page.goto(`${base}/index.html`);
  await page.getByRole('link',{name:/Consulta le prossime gare da SportScore/}).click();
  await page.waitForFunction(() => document.querySelector('#message')?.textContent.includes('Letto alle'), null, {timeout:20000});
  assert.equal(calls,9);
  assert.equal(await page.locator('.experimental-calendar .match').count(),2);
  const delayed = page.locator('.experimental-calendar .match').filter({hasText:'Squadra R'});
  assert.match(await delayed.innerText(), /IN RITARDO/);
  assert.equal(await delayed.locator('a').count(),0);
  assert.ok(await page.getByRole('link',{name:'Prossime',exact:true}).count());
  assert.ok(await page.getByRole('link',{name:'Risultati',exact:true}).count());
  assert.equal(await page.locator('a[rel="dofollow"][href="https://sportscore.com/"]').count(),1);
  await page.getByRole('button',{name:'Risultati recenti'}).click();
  await page.waitForFunction(() => document.querySelector('#message')?.textContent.includes('Letto alle'), null, {timeout:20000});
  assert.equal(calls,18);
  assert.equal(await page.locator('.experimental-calendar .match').count(),1);
  assert.match(await page.locator('.experimental-calendar .match').innerText(), /Squadra C/);
  assert.match(await page.locator('.experimental-calendar .match').innerText(), /2 – 1/);
  assert.doesNotMatch(await page.locator('.experimental-calendar .match').innerText(), /Squadra A|quote/i);
  assert.equal(await page.getByRole('button',{name:'Risultati recenti'}).getAttribute('aria-pressed'),'true');
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.getByRole('link',{name:'Risultati',exact:true}).first().click();
  await page.getByRole('link',{name:/Consulta i risultati recenti da SportScore/}).click();
  await page.waitForFunction(() => document.querySelector('#message')?.textContent.includes('Letto alle'), null, {timeout:20000});
  assert.equal(await page.getByRole('button',{name:'Risultati recenti'}).getAttribute('aria-pressed'),'true');
  assert.match(await page.locator('.experimental-calendar .match').innerText(), /Squadra C/);
  await page.getByRole('button',{name:'Prossime gare'}).click();
  await page.waitForFunction(() => document.querySelector('#message')?.textContent.includes('Letto alle'), null, {timeout:20000});
  await page.getByRole('link',{name:'Analisi sperimentale Squadra A - Squadra B'}).click();
  await page.waitForFunction(() => document.querySelector('#analysis-message')?.textContent.startsWith('Letto il'), null, {timeout:10000});
  assert.match(await page.locator('#analysis-title').innerText(),/Squadra A – Squadra B/);
  assert.match(await page.locator('#analysis-content').innerText(),/2,00/);
  assert.match(await page.locator('#analysis-content').innerText(),/VVPVS/);
  assert.doesNotMatch(await page.locator('body').innerText(),/98765/);
  assert.match(await page.locator('body').innerText(),/Previsioni del modello, xG, assenti e formazioni non sono ancora verificati/);
  assert.equal(await page.locator('a[rel="dofollow"][href="https://sportscore.com/"]').count(),1);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  // Simula una scheda in background i cui timer non sono stati eseguiti.
  await page.evaluate(() => {
    const original = Date.now;
    Date.now = () => original() + 601000;
    document.dispatchEvent(new Event('visibilitychange'));
  });
  assert.match(await page.locator('#analysis-message').innerText(), /Scheda scaduta/);
  assert.equal(await page.locator('#analysis-content table').count(),0);
  const callsBeforeReturn = calls;
  await page.getByRole('link',{name:/Torna al calendario/}).click();
  await page.waitForFunction(() => document.querySelector('#message')?.textContent.includes('lettura in memoria'), null, {timeout:20000});
  assert.equal(calls,callsBeforeReturn, 'il ritorno alla lista non deve richiedere di nuovo i nove giorni');
  await page.getByRole('button',{name:'Premier League',exact:true}).click();
  await page.waitForFunction(() => document.querySelector('#message')?.textContent.includes('Letto alle'), null, {timeout:20000});
  await page.goto(`${base}/index.html`);
  await page.getByRole('link',{name:/Consulta le prossime gare da SportScore/}).click();
  await page.waitForFunction(() => document.querySelector('#message')?.textContent.includes('Letto alle'), null, {timeout:20000});
  assert.equal(await page.getByRole('button',{name:'Premier League',exact:true}).getAttribute('aria-pressed'),'true');
  const beforeExpiry = calls;
  await page.evaluate(() => {
    const original = Date.now;
    Date.now = () => original() + 601000;
    document.dispatchEvent(new Event('visibilitychange'));
  });
  assert.match(await page.locator('#message').innerText(), /Calendario scaduto/);
  assert.equal(await page.locator('.experimental-calendar .match').count(),0);
  assert.equal(calls,beforeExpiry, 'la scadenza non deve interrogare automaticamente la fonte');
  console.log('Calendario, risultati, ritorno alla lega, scadenza e scheda essenziale: browser mobile con dati sintetici.');
  await page.close();
  const invalid = await browser.newPage();
  let invalidCalls = 0;
  await invalid.route('https://sportscore.com/api/widget/**', async route => {
    invalidCalls++;
    await route.fulfill({status:200,contentType:'application/json',headers:{'Access-Control-Allow-Origin':'*'},
      body:JSON.stringify({sport:'football',match:{id:'wrong'}})});
  });
  const query=new URLSearchParams({id:'abc',league:'italian-serie-a',home:'Squadra A',away:'Squadra B',time:`${tomorrow}T12:00:00Z`});
  await invalid.goto(`${base}/analisi-sperimentale.html?${query}`);
  await invalid.waitForFunction(() => document.querySelector('#analysis-message')?.textContent.includes('non verificabile'), null, {timeout:10000});
  assert.equal(invalidCalls,1);
  assert.equal(await invalid.locator('#analysis-content table').count(),0);
  await invalid.close();
  const blocked = await browser.newPage();
  let blockedCalls=0;
  await blocked.route('https://sportscore.com/api/widget/**', async route => {
    blockedCalls++;
    await route.fulfill({status:429,headers:{'Access-Control-Allow-Origin':'*'},body:''});
  });
  await blocked.goto(`${base}/analisi-sperimentale.html?${query}`);
  await blocked.waitForFunction(() => document.querySelector('#analysis-message')?.textContent.includes('fonte non è disponibile'), null, {timeout:10000});
  await blocked.reload();
  await blocked.waitForFunction(() => document.querySelector('#analysis-message')?.textContent.includes('fonte non è disponibile'), null, {timeout:10000});
  assert.equal(blockedCalls,1);
  await blocked.close();
  const unavailable = await browser.newPage();
  let unavailableCalls=0;
  await unavailable.route('https://sportscore.com/api/v1/fixtures/**', async route => {
    unavailableCalls++;
    await route.fulfill({status:503,headers:{'Access-Control-Allow-Origin':'*'},body:''});
  });
  await unavailable.goto(`${base}/calendario-sperimentale.html`);
  await unavailable.waitForFunction(() => document.querySelector('#message')?.textContent.includes('incompleto'), null, {timeout:10000});
  assert.equal(unavailableCalls,1);
  await unavailable.getByRole('button',{name:'Riprova'}).click();
  await unavailable.waitForFunction(() => document.querySelector('#message')?.textContent.includes('non è disponibile'), null, {timeout:10000});
  assert.equal(unavailableCalls,1);
  await unavailable.close();
  const malformed = await browser.newPage();
  let malformedCalls=0;
  await malformed.route('https://sportscore.com/api/v1/fixtures/**', async route => {
    malformedCalls++;
    await route.fulfill({status:200,contentType:'application/json',headers:{'Access-Control-Allow-Origin':'*'},body:'{}'});
  });
  await malformed.goto(`${base}/calendario-sperimentale.html`);
  await malformed.waitForFunction(() => document.querySelector('#message')?.textContent.includes('incompleto'), null, {timeout:10000});
  assert.equal(malformedCalls,1);
  await malformed.close();
  // Se una risposta arriva dopo la finestra massima non si leggono altri giorni,
  // non si presentano i dati vecchi come appena letti e non si salva la cache.
  const slow = await browser.newPage();
  let slowCalls=0;
  await slow.route('https://sportscore.com/api/v1/fixtures/**', async route => {
    slowCalls++;
    const url = new URL(route.request().url());
    await slow.evaluate(() => { const original=Date.now; Date.now=() => original()+601000; });
    await route.fulfill({status:200,contentType:'application/json',headers:{'Access-Control-Allow-Origin':'*'},
      body:JSON.stringify({sport:'football',date:url.searchParams.get('date'),count:0,matches:[]})});
  });
  await slow.goto(`${base}/calendario-sperimentale.html`);
  await slow.waitForFunction(() => document.querySelector('#message')?.textContent.includes('Calendario scaduto'), null, {timeout:10000});
  assert.equal(slowCalls,1);
  assert.equal(await slow.locator('.experimental-calendar .match').count(),0);
  assert.equal(await slow.evaluate(() => Object.keys(sessionStorage).some(k => k.startsWith('fda-calendar-v1:'))),false);
  await slow.close();
} finally {
  await browser.close();
  await new Promise(resolve => server.close(resolve));
}
