import {LEAGUES, LIMIT, addDays, blockSource, calendarReadingFresh, italyDay, noteRequest, parseDay, readCalendarCache, requestDays, requestWait, saveCalendarCache, sourceBlocked} from './sportscore-helpers.js';

const byId = id => document.getElementById(id);
const leagues = byId('leagues'), matches = byId('matches'), message = byId('message');
function savedLeague() {
  try { return LEAGUES.findIndex(([,slug]) => slug === sessionStorage.getItem('fda-calendar-league')); }
  catch { return -1; }
}
function rememberLeague(index) {
  try { sessionStorage.setItem('fda-calendar-league', LEAGUES[index][1]); } catch { /* nessuno storage */ }
}
let selected = Math.max(0,savedLeague()), mode = location.hash === '#risultati' && byId('risultati') ? 'results' : 'upcoming';
let controller, expiryTimer, refreshVisible, blocked = sourceBlocked();

function element(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function formatDay(day) {
  return new Intl.DateTimeFormat('it-IT', {weekday:'long', day:'numeric', month:'long', timeZone:'UTC'}).format(new Date(`${day}T12:00:00Z`));
}
function formatTime(iso) {
  return new Intl.DateTimeFormat('it-IT', {hour:'2-digit', minute:'2-digit', timeZone:'Europe/Rome'}).format(new Date(iso));
}
function statusLabel(row) {
  if (row.status === 'finished') return 'FINITA · FONTE';
  if (row.status === 'live') return 'IN CORSO · FONTE';
  if (row.status === 'postponed') return 'RINVIATA · FONTE';
  if (row.status === 'delayed') return 'IN RITARDO · FONTE';
  if (row.status === 'cancelled') return 'ANNULLATA · FONTE';
  if (row.status === 'suspended') return 'SOSPESA · FONTE';
  if (row.status === 'upcoming' && new Date(row.kickoff).getTime() > Date.now()) return 'IN PROGRAMMA';
  return 'STATO DA VERIFICARE';
}
function paintButtons() {
  leagues.replaceChildren();
  LEAGUES.forEach(([name], index) => {
    const button = element('button','league',name);
    button.type = 'button';
    button.setAttribute('aria-pressed', String(index === selected));
    button.addEventListener('click', () => { if (selected !== index) { selected = index; rememberLeague(index); load(); } });
    leagues.append(button);
  });
}
function render(rows) {
  matches.replaceChildren();
  const groups = new Map();
  rows.sort((a,b) => (mode === 'results' ? b.kickoff.localeCompare(a.kickoff) : a.kickoff.localeCompare(b.kickoff)) || a.home.localeCompare(b.home)).forEach(row => {
    if (!groups.has(row.localDay)) groups.set(row.localDay, []);
    groups.get(row.localDay).push(row);
  });
  for (const [day, fixtures] of groups) {
    const section = element('section','day');
    section.append(element('h3','',formatDay(day)));
    for (const row of fixtures) {
      const card = element('div','match');
      const time = element('div','time',formatTime(row.kickoff));
      time.append(element('small','','ORA INDICATIVA'));
      const names = element('div','teams');
      names.append(element('span','',row.home), element('span','away',row.away));
      const score = element('div','score',row.score || '–');
      if (row.status === 'finished' && !row.score) score.setAttribute('aria-label','Risultato non disponibile');
      const state = element('span',`state${row.status === 'live' ? ' live' : ''}`,statusLabel(row));
      card.append(time,names,score,state);
      if (!blocked && matches.dataset.analysis === 'enabled' && row.status === 'upcoming' &&
          Date.parse(row.kickoff) > Date.now() && /^[a-zA-Z0-9_-]{1,64}$/.test(row.id)) {
        const params = new URLSearchParams({id:row.id, league:LEAGUES[selected][1],
          home:row.home, away:row.away, time:row.kickoff});
        const link = element('a','analysis-link','Analisi sperimentale →');
        link.href = `analisi-sperimentale.html?${params}`;
        link.setAttribute('aria-label',`Analisi sperimentale ${row.home} - ${row.away}`);
        card.append(link);
      }
      section.append(card);
    }
    matches.append(section);
  }
}
function delay(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) { reject(new DOMException('Aborted','AbortError')); return; }
    const timer = setTimeout(() => { signal.removeEventListener('abort', abort); resolve(); }, ms);
    function abort() { clearTimeout(timer); reject(new DOMException('Aborted','AbortError')); }
    signal.addEventListener('abort', abort, {once:true});
  });
}
async function load(force = false) {
  controller?.abort();
  clearTimeout(expiryTimer);
  refreshVisible = null;
  controller = new AbortController();
  const {signal} = controller;
  const [name,slug] = LEAGUES[selected], today = italyDay(new Date()), view = mode;
  const days = requestDays(today, view);
  paintButtons(); matches.replaceChildren();
  for (const button of document.querySelectorAll('[data-calendar-mode]')) {
    button.setAttribute('aria-pressed', String(button.dataset.calendarMode === view));
  }
  byId('league-title').textContent = name;
  const first = view === 'results' ? addDays(today,-6) : today;
  const last = view === 'results' ? today : addDays(today,6);
  byId('range').textContent = `${formatDay(first)} – ${formatDay(last)} · ora italiana`;
  blocked = blocked || sourceBlocked();
  if (blocked) { message.textContent = 'La fonte non è disponibile o ha rifiutato la richiesta. Nessun altro tentativo in questa sessione: riprova più tardi.'; return; }
  // Niente richieste automatiche: quando i dati scadono chiediamo una nuova
  // lettura; al calcio d'inizio rimuoviamo subito il link pre-gara.
  const showUntilStale = (rows, readAt) => {
    const refresh = () => {
      clearTimeout(expiryTimer);
      if (signal.aborted) return;
      const now = Date.now();
      if (!calendarReadingFresh(readAt, now, today)) {
        matches.replaceChildren();
        message.textContent = 'Calendario scaduto: premi Riprova per una nuova lettura. Orari e stato possono essere cambiati.';
        refreshVisible = null;
        return false;
      }
      render(rows);
      const futureStarts = rows.filter(row => row.status === 'upcoming' && Date.parse(row.kickoff) > now)
        .map(row => Date.parse(row.kickoff));
      const next = Math.min(readAt + 600000, ...futureStarts);
      expiryTimer = setTimeout(refresh, Math.max(1, next - now));
      return true;
    };
    refreshVisible = refresh;
    return refresh();
  };
  const saved = !force && readCalendarCache(slug, view, today);
  if (saved) {
    if (!showUntilStale(saved.rows, saved.at)) return;
    const time = new Intl.DateTimeFormat('it-IT',{hour:'2-digit',minute:'2-digit',timeZone:'Europe/Rome'}).format(new Date(saved.at));
    message.textContent = `Letto alle ${time} italiane · ${saved.rows.length} gare mostrate · lettura in memoria. L'assenza di gare non prova che la vista sia completa.`;
    return;
  }
  const rows = [], errors = [];
  // Il dato più vecchio risale almeno all'inizio del caricamento.
  const readAt = Date.now();
  let attempted = 0;
  for (const [i,day] of days.entries()) {
    attempted++;
    message.textContent = `Lettura di ${name}: giorno ${i+1} di ${days.length}. Gli orari restano indicativi.`;
    try {
      await delay(requestWait(),signal);
      if (!calendarReadingFresh(readAt, Date.now(), today)) throw Error('Lettura scaduta');
      if (sourceBlocked()) { blocked = true; throw Error('Fonte limitata'); }
      noteRequest();
      const params = new URLSearchParams({sport:'football',date:day,competition:slug,limit:String(LIMIT)});
      const requestController = new AbortController();
      const cancel = () => requestController.abort();
      signal.addEventListener('abort', cancel, {once:true});
      const timer = setTimeout(cancel, 15000);
      try {
        const response = await fetch(`https://sportscore.com/api/v1/fixtures/?${params}`, {signal:requestController.signal, headers:{Accept:'application/json'}});
        if (!response.ok) { blockSource(); blocked = true; throw Error(`HTTP ${response.status}`); }
        rows.push(...parseDay(await response.json(), day, slug, today, view));
      } finally {
        clearTimeout(timer);
        signal.removeEventListener('abort', cancel);
      }
    } catch (err) {
      if (signal.aborted) return;
      errors.push(day);
      // Una fonte indisponibile o una busta non valida arrestano il caricamento:
      // nessuna raffica sui giorni restanti, anche per timeout o errori di rete.
      break;
    }
  }
  if (signal.aborted) return;
  if (!calendarReadingFresh(readAt, Date.now(), today)) {
    matches.replaceChildren();
    message.textContent = 'Calendario scaduto: premi Riprova per una nuova lettura. Orari e stato possono essere cambiati.';
    return;
  }
  const unique = new Set(rows.map(row => row.id));
  if (unique.size !== rows.length) {
    matches.replaceChildren();
    message.textContent = 'Gare duplicate nella risposta: calendario non mostrato. Riprova più tardi.';
    return;
  }
  if (!showUntilStale(rows,readAt)) return;
  const time = new Intl.DateTimeFormat('it-IT',{hour:'2-digit',minute:'2-digit',timeZone:'Europe/Rome'}).format(new Date(readAt));
  const unread = errors.length + days.length - attempted;
  const text = unread
    ? `Calendario incompleto: ${unread} giornate UTC non lette; ${blocked ? 'fonte non disponibile o accesso rifiutato' : 'lettura interrotta per errore'}. Orari indicativi.`
    : `Letto alle ${time} italiane · ${rows.length} gare mostrate. L'assenza di gare non prova che la vista sia completa.`;
  message.textContent = text;
  if (!errors.length) saveCalendarCache(slug, view, today, rows, readAt);
}
for (const button of document.querySelectorAll('[data-calendar-mode]')) {
  button.addEventListener('click', () => {
    const next = button.dataset.calendarMode;
    if (['upcoming','results'].includes(next) && next !== mode) { mode = next; load(); }
  });
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshVisible?.(); });
byId('refresh').addEventListener('click', () => load(true));
load();
