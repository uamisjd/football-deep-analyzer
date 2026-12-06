// Sonda manuale, sola lettura: una scheda su dati reali, nessuna risposta o gara stampata.
import assert from 'node:assert/strict';
import http from 'node:http';
import {readFile} from 'node:fs/promises';
import {resolve,relative,sep,extname} from 'node:path';
import {chromium} from 'playwright';

const root=resolve(process.env.FDA_SITE_DIR || 'site');
const mime={'.html':'text/html','.css':'text/css','.js':'text/javascript','.woff2':'font/woff2'};
const server=http.createServer(async (req,res) => {
  try {
    const path=decodeURIComponent(new URL(req.url,'http://local.invalid').pathname);
    const file=resolve(root,'.'+path+(path.endsWith('/') ? 'index.html' : ''));
    if (relative(root,file).split(sep).includes('..')) { res.writeHead(403).end(); return; }
    res.writeHead(200,{'Content-Type':mime[extname(file)] || 'application/octet-stream'}).end(await readFile(file));
  } catch { res.writeHead(404).end(); }
});
await new Promise(resolve => server.listen(0,'127.0.0.1',resolve));
const browser=await chromium.launch({headless:true,args:['--no-sandbox']});
try {
  const page=await browser.newPage({viewport:{width:375,height:812}});
  const statuses={}; let requests=0;
  page.on('response', response => {
    if (response.url().startsWith('https://sportscore.com/api/')) {
      requests++; statuses[response.status()]=(statuses[response.status()] || 0)+1;
    }
  });
  const base=`http://127.0.0.1:${server.address().port}`;
  await page.goto(`${base}/analisi-sperimentale.html`);
  // Cerca solo in Serie A e al massimo sette date UTC, una richiesta al secondo.
  const query=await page.evaluate(async () => {
    for (let offset=0; offset<7; offset++) {
      const wait=Math.max(0,1000-(Date.now()-(Number(sessionStorage.getItem('fda-sportscore-last'))||0)));
      await new Promise(resolve => setTimeout(resolve,wait));
      sessionStorage.setItem('fda-sportscore-last',String(Date.now()));
      const d=new Date(); d.setUTCDate(d.getUTCDate()+offset);
      const day=d.toISOString().slice(0,10), league='italian-serie-a';
      const params=new URLSearchParams({sport:'football',date:day,competition:league,limit:'100'});
      const controller=new AbortController(), timer=setTimeout(() => controller.abort(),15000);
      let r;
      try { r=await fetch(`https://sportscore.com/api/v1/fixtures/?${params}`,{signal:controller.signal,credentials:'omit'}); }
      finally { clearTimeout(timer); }
      if (!r.ok) throw Error(`Fonte HTTP ${r.status}`);
      const p=await r.json();
      if (p.sport!=='football' || p.date!==day || !Array.isArray(p.matches) || p.count!==p.matches.length || p.count>=100) throw Error('Risposta calendario non valida');
      for (const m of p.matches) {
        const id=typeof m.url==='string' ? m.url.split('/').filter(Boolean).at(-1) : '';
        if (m.competition_slug===league && m.status==='upcoming' && /^[a-zA-Z0-9_-]{1,64}$/.test(id) &&
            typeof m.home==='string' && m.home.trim() && typeof m.away==='string' && m.away.trim() &&
            typeof m.time==='string' && /(Z|[+-]\d\d:\d\d)$/.test(m.time) && Date.parse(m.time)>Date.now()) {
          return new URLSearchParams({id,league,home:m.home.trim(),away:m.away.trim(),time:new Date(m.time).toISOString()}).toString();
        }
      }
    }
    return null;
  });
  assert.ok(query,'Nessuna gara futura trovata: la prova non dimostra funzionamento');
  await page.goto(`${base}/analisi-sperimentale.html?${query}`);
  await page.waitForFunction(() => {
    const t=document.querySelector('#analysis-message')?.textContent || '';
    return t.startsWith('Letto il') || t.includes('non verificabile') || t.includes('ha limitato') || t.includes('calcio d’inizio');
  },null,{timeout:45000});
  const message=await page.locator('#analysis-message').innerText();
  console.log(`::notice::Sonda scheda: richieste=${requests}; HTTP=${JSON.stringify(statuses)}; stato=${message.startsWith('Letto il') ? 'letto' : 'non disponibile'}`);
  assert.ok(message.startsWith('Letto il'),'La scheda reale non è disponibile');
  assert.equal(await page.locator('#analysis-content table').count(),1,'Confronto non disponibile');
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  console.log('::notice::Una scheda reale letta nel browser; non prova correttezza, completezza o continuità.');
  await page.close();
} finally {
  await browser.close();
  await new Promise(resolve => server.close(resolve));
}
