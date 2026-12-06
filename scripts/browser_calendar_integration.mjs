// Browser test del calendario nella build originale, con dati sintetici.
import assert from 'node:assert/strict';
import http from 'node:http';
import {readFile} from 'node:fs/promises';
import {resolve, relative, sep, extname} from 'node:path';
import {chromium} from 'playwright';
import {italyDay} from '../src/fda/site/assets/sportscore-helpers.js';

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
  const today=italyDay(new Date());
  const yesterday=new Date(`${today}T12:00:00Z`); yesterday.setUTCDate(yesterday.getUTCDate()-1);
  const past=yesterday.toISOString().slice(0,10);
  await page.route('https://sportscore.com/api/v1/fixtures/**', async route => {
    calls++;
    const url=new URL(route.request().url()), day=url.searchParams.get('date');
    const matches=day===today ? [{competition_slug:url.searchParams.get('competition'),
      home:'Squadra A',away:'Squadra B',time:`${day}T12:00:00Z`,status:'upcoming',
      url:'/football/match/example/abc/'}] : day===past ? [{competition_slug:url.searchParams.get('competition'),
      home:'Squadra C',away:'Squadra D',time:`${day}T12:00:00Z`,status:'finished',
      home_score:2,away_score:1,odds:{home:5},url:'/football/match/example/def/'}] : [];
    await route.fulfill({status:200,contentType:'application/json',headers:{'Access-Control-Allow-Origin':'*'},
      body:JSON.stringify({sport:'football',date:day,count:matches.length,matches})});
  });
  const base=`http://127.0.0.1:${server.address().port}`;
  await page.goto(`${base}/index.html`);
  await page.getByRole('link',{name:/Consulta le prossime gare da SportScore/}).click();
  await page.waitForFunction(() => document.querySelector('#message')?.textContent.includes('Letto alle'), null, {timeout:20000});
  assert.equal(calls,9);
  assert.equal(await page.locator('.experimental-calendar .match').count(),1);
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
  console.log('Calendario e risultati integrati: navigazione e browser mobile verificati con dati sintetici.');
  await page.close();
} finally {
  await browser.close();
  await new Promise(resolve => server.close(resolve));
}
