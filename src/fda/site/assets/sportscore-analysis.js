import {LEAGUES, blockSource, noteRequest, requestWait, sourceBlocked} from './sportscore-helpers.js';
import {selection, matchDetail, standings} from './sportscore-analysis-helpers.js';

const byId = id => document.getElementById(id);
const message = byId('analysis-message'), content = byId('analysis-content');
const chosen = selection(new URLSearchParams(location.search));
function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}
function delay(ms) { return new Promise(resolve => setTimeout(resolve,ms)); }
async function fetchSource(path, params) {
  await delay(requestWait());
  if (sourceBlocked()) throw Error('Fonte non disponibile o accesso rifiutato');
  noteRequest();
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(),15000);
  try {
    const response = await fetch(`https://sportscore.com${path}?${new URLSearchParams(params)}`,
      {signal:controller.signal, headers:{Accept:'application/json'}, credentials:'omit', referrerPolicy:'no-referrer', redirect:'error'});
    if (!response.ok) { blockSource(); throw Error(`HTTP ${response.status}`); }
    return await response.json();
  } finally { clearTimeout(timer); }
}
function textRow(table, title, home, away) {
  const row = el('tr');
  const header = el('th','',title); header.scope = 'row';
  row.append(header,el('td','',home),el('td','',away));
  table.append(row);
}
function display(match, context) {
  content.replaceChildren();
  const box = el('div','card detail-card');
  box.append(el('h2','','Confronto delle squadre'));
  if (!context || (!context.home && !context.away)) {
    box.append(el('p','mut','Confronto non disponibile: classifica assente, ambigua o non verificabile.'));
    content.append(box); return;
  }
  box.append(el('p','small mut','Dati di classifica dichiarati dalla fonte; stagione e data di aggiornamento non confermate. Il campione può essere diverso fra le due squadre.'));
  const wrapper = el('div','tablewrap'), table = el('table');
  const header = el('tr');
  for (const value of ['Dato',match.home,match.away]) { const th=el('th','',value); th.scope='col'; header.append(th); }
  table.append(header);
  const val = (side, f) => context[side] ? String(f(context[side])) : 'Non disponibile';
  const row = (label, f) => textRow(table,label,val('home',f),val('away',f));
  row('Posizione',x => x.pos);
  row('Partite',x => x.p);
  row('Vittorie · pareggi · sconfitte',x => `${x.w} · ${x.d} · ${x.l}`);
  row('Punti',x => x.pts);
  row('Punti per partita',x => (x.pts / x.p).toLocaleString('it-IT',{minimumFractionDigits:2,maximumFractionDigits:2}));
  row('Gol fatti · subiti',x => `${x.gf} · ${x.ga}`);
  row('Gol fatti per partita',x => (x.gf / x.p).toLocaleString('it-IT',{minimumFractionDigits:2,maximumFractionDigits:2}));
  row('Gol subiti per partita',x => (x.ga / x.p).toLocaleString('it-IT',{minimumFractionDigits:2,maximumFractionDigits:2}));
  row('Forma riportata',x => x.form ? x.form.replaceAll('W','V').replaceAll('D','P').replaceAll('L','S') : 'Non disponibile');
  wrapper.append(table); box.append(wrapper);
  box.append(el('p','small mut','Forma: V vittoria, P pareggio, S sconfitta. Ordine della sequenza non verificato.'));
  content.append(box);
}
async function load() {
  if (!chosen) { message.textContent = 'Seleziona una partita dal calendario sperimentale: il collegamento è incompleto o non valido.'; return; }
  if (sourceBlocked()) { message.textContent = 'La fonte non è disponibile o ha rifiutato la richiesta. Nessun altro tentativo in questa sessione.'; return; }
  // L'età massima parte dall'inizio della prima lettura, non dall'ultima risposta.
  const readAt = Date.now();
  message.textContent = 'Verifica della partita nella fonte…';
  let match;
  try {
    const payload = await fetchSource('/api/widget/match/',{sport:'football',id:chosen.id});
    match = matchDetail(payload,chosen);
  } catch {
    message.textContent = sourceBlocked() ? 'La fonte non è disponibile o ha rifiutato la richiesta. Nessun altro tentativo in questa sessione.' :
      'Partita non verificabile, cambiata o non più futura: scheda non mostrata. Torna al calendario e riprova più tardi.';
    return;
  }
  if (Date.now() < readAt || Date.now() - readAt >= 600000 || Date.parse(match.time) <= Date.now()) {
    message.textContent = 'Scheda scaduta: torna al calendario per una nuova lettura.';
    return;
  }
  byId('analysis-title').textContent = `${match.home} – ${match.away}`;
  const league = LEAGUES.find(([,slug]) => slug === match.league)?.[0] || match.league;
  const when = new Intl.DateTimeFormat('it-IT',{dateStyle:'full',timeStyle:'short',timeZone:'Europe/Rome'}).format(new Date(match.time));
  byId('analysis-subtitle').textContent = `${league} · ${when} · orario indicativo`;
  message.textContent = 'Lettura del confronto di classifica…';
  let context = null;
  try {
    const payload = await fetchSource('/api/widget/standings/',{sport:'football',slug:match.league});
    context = standings(payload,match);
  } catch { /* il dettaglio resta, il confronto è dichiarato non disponibile */ }
  let expiryTimer;
  const checkExpiry = () => {
    const now = Date.now();
    if (now < readAt || now - readAt >= 600000 || Date.parse(match.time) <= now) {
      clearTimeout(expiryTimer);
      content.replaceChildren();
      message.textContent = 'Scheda scaduta: torna al calendario per una nuova lettura.';
      return false;
    }
    clearTimeout(expiryTimer);
    expiryTimer = setTimeout(checkExpiry, Math.max(1, Math.min(readAt + 600000, Date.parse(match.time)) - now));
    return true;
  };
  if (!checkExpiry()) return;
  display(match,context);
  const readTime = new Intl.DateTimeFormat('it-IT',{dateStyle:'short',timeStyle:'short',timeZone:'Europe/Rome'}).format(new Date(readAt));
  message.textContent = sourceBlocked() ? 'Fonte non disponibile: confronto non disponibile. Nessun altro tentativo in questa sessione.' :
    `Letto il ${readTime} (ora italiana). Dati della fonte non verificati indipendentemente.`;
  // Le schede in background possono sospendere i timer: ricontrolla al ritorno.
  document.addEventListener('visibilitychange', () => { if (!document.hidden) checkExpiry(); });
}
load();
