// Una prova di integrazione limitata: non stampa né salva risposte o nomi gara.
import assert from 'node:assert/strict';
import http from 'node:http';
import {readFile} from 'node:fs/promises';
import {chromium} from 'playwright';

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
  const page = await browser.newPage();
  let requests = 0;
  const statuses = {}, failures = {};
  page.on('request', request => { if (request.url().startsWith('https://sportscore.com/api/v1/fixtures/')) requests++; });
  page.on('response', response => {
    if (response.url().startsWith('https://sportscore.com/api/v1/fixtures/')) {
      statuses[response.status()] = (statuses[response.status()] || 0) + 1;
    }
  });
  page.on('requestfailed', request => {
    if (!request.url().startsWith('https://sportscore.com/api/v1/fixtures/')) return;
    const reason = request.failure()?.errorText || 'unknown';
    const safe = /^net::ERR_[A-Z_]+$/.test(reason) ? reason : 'other';
    failures[safe] = (failures[safe] || 0) + 1;
  });
  await page.goto(`http://127.0.0.1:${server.address().port}/`);
  await page.waitForFunction(() => {
    const message = document.querySelector('#message').textContent;
    return message.includes('Letto alle') || message.includes('Calendario incompleto') || message.includes('Gare duplicate');
  }, null, {timeout:160000});
  const message = await page.locator('#message').innerText();
  console.log(`::notice::Browser diagnostic: requests=${requests}; status=${JSON.stringify(statuses)}; errori=${JSON.stringify(failures)}; risultato=${message.startsWith('Letto alle') ? 'ok' : message.startsWith('Calendario incompleto') ? 'incompleto' : 'duplicati'}`);
  assert.ok(message.startsWith('Letto alle'), 'Calendario incompleto o non disponibile');
  assert.equal(requests,9);
  console.log(`::notice::Browser: ${requests} richieste, fonte letta e calendario renderizzato; non prova completezza o correttezza.`);
  await page.close();
} finally {
  await browser.close();
  await new Promise(resolve => server.close(resolve));
}
