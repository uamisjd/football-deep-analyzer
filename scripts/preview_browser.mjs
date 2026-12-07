// Browser smoke con risposte sintetiche: nessun accesso reale al provider.
import assert from 'node:assert/strict';
import http from 'node:http';
import {readFile} from 'node:fs/promises';
import {chromium} from 'playwright';
import {italyDay} from '../src/fda/site/assets/sportscore-helpers.js';

const files = new Map([
  ['/', ['preview/calendario/index.html','text/html']],
  ['/src/fda/site/assets/sportscore-calendar.js', ['src/fda/site/assets/sportscore-calendar.js','text/javascript']],
  ['/src/fda/site/assets/sportscore-helpers.js', ['src/fda/site/assets/sportscore-helpers.js','text/javascript']],
  ['/style.css', ['preview/calendario/style.css','text/css']],
]);
const server = http.createServer(async (req,res) => {
  const file = files.get(new URL(req.url,'http://localhost').pathname);
  if (!file) { res.writeHead(404).end(); return; }
  try { res.writeHead(200, {'Content-Type':file[1]}); res.end(await readFile(file[0])); }
  catch { res.writeHead(500).end(); }
});
await new Promise(resolve => server.listen(0,'127.0.0.1',resolve));
const browser = await chromium.launch({headless:true, args:['--no-sandbox']});
try {
  const page = await browser.newPage({viewport:{width:375,height:812}});
  let calls = 0;
  const today = italyDay(new Date());
  await page.route('https://sportscore.com/api/v1/fixtures/**', async route => {
    calls++;
    const url = new URL(route.request().url()), day = url.searchParams.get('date');
    const matches = day === today ? [{competition_slug:url.searchParams.get('competition'),
      home:'<img src=x onerror=alert(1)>',away:'Squadra B',time:`${day}T12:00:00Z`,
      status:'upcoming',url:'/football/match/example/abc/'}] : [];
    await route.fulfill({status:200,contentType:'application/json',headers:{'Access-Control-Allow-Origin':'*'},
      body:JSON.stringify({sport:'football',date:day,count:matches.length,matches})});
  });
  await page.goto(`http://127.0.0.1:${server.address().port}/`);
  await page.waitForFunction(() => document.querySelector('#message').textContent.includes('Letto alle'), null, {timeout:20000});
  assert.equal(calls,9);
  assert.equal(await page.locator('.match img').count(),0);
  assert.match(await page.locator('.teams').innerText(), /<img/);
  assert.equal(await page.locator('a[rel="dofollow"][href="https://sportscore.com/"]').count(),1);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
  await page.close();

  const blocked = await browser.newPage();
  let blockedCalls = 0;
  await blocked.route('https://sportscore.com/api/v1/fixtures/**', async route => {
    blockedCalls++;
    await route.fulfill({status:429,headers:{'Access-Control-Allow-Origin':'*'},body:''});
  });
  await blocked.goto(`http://127.0.0.1:${server.address().port}/`);
  await blocked.waitForFunction(() => document.querySelector('#message').textContent.includes('fonte non disponibile'), null, {timeout:10000});
  assert.match(await blocked.locator('#message').innerText(), /9 giornate UTC non lette/);
  await blocked.getByRole('button',{name:'Premier League'}).click();
  await blocked.getByRole('button',{name:'Riprova'}).click();
  assert.equal(blockedCalls,1);
  await blocked.close();
  console.log('Anteprima calendario: browser smoke superato.');
} finally {
  await browser.close();
  await new Promise(resolve => server.close(resolve));
}
