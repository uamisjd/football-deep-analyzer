// Solo campi minimi per una vista sperimentale; niente risposte grezze persistite.
export const LEAGUES = [
  ['Serie A', 'italian-serie-a'], ['Premier League', 'english-premier-league'],
  ['LaLiga', 'spanish-la-liga'], ['Bundesliga', 'bundesliga'],
  ['Ligue 1', 'french-ligue-1'], ['Eredivisie', 'netherlands-eredivisie'],
  ['Liga Portugal', 'portuguese-primeria-liga'],
];
export const LIMIT = 100;

// Budget e blocco condivisi tra calendario e scheda nella stessa scheda browser.
let lastRequest = 0, blocked = false;
function readSession(key) { try { return globalThis.sessionStorage?.getItem(key); } catch { return null; } }
function writeSession(key, value) { try { globalThis.sessionStorage?.setItem(key, value); } catch { /* memoria locale */ } }
export function sourceBlocked() { return blocked || readSession('fda-sportscore-blocked') === '1'; }
export function blockSource() { blocked = true; writeSession('fda-sportscore-blocked', '1'); }
export function requestWait(now = Date.now()) {
  const saved = Number(readSession('fda-sportscore-last')) || 0;
  return Math.max(0, Math.min(1000, 1000 - (now - Math.max(saved,lastRequest))));
}
export function noteRequest(now = Date.now()) { lastRequest = now; writeSession('fda-sportscore-last', String(now)); }

export function italyDay(when) {
  const parts = new Intl.DateTimeFormat('en-US', {timeZone:'Europe/Rome', year:'numeric', month:'2-digit', day:'2-digit'}).formatToParts(when);
  const get = type => parts.find(part => part.type === type).value;
  return `${get('year')}-${get('month')}-${get('day')}`;
}

export function addDays(day, count) {
  const value = new Date(`${day}T12:00:00Z`);
  value.setUTCDate(value.getUTCDate() + count);
  return value.toISOString().slice(0, 10);
}

export function requestDays(today, mode = 'upcoming') {
  // Un giorno UTC di margine su ciascun lato per coprire i giorni italiani.
  if (!['upcoming','results'].includes(mode)) throw Error('Vista non valida');
  const start = mode === 'results' ? -7 : -1;
  return Array.from({length: 9}, (_, i) => addDays(today, i + start));
}

// Breve cache privata della scheda del browser: soltanto righe già ridotte,
// mai risposte grezze. Sopravvive alla visita della scheda partita, non alla
// chiusura della scheda browser. Lo storage può non essere disponibile.
const CACHE_MS = 10 * 60 * 1000;
// L'età si misura dall'inizio della prima richiesta, non dall'ultima risposta.
export function calendarReadingFresh(readAt, now, today) {
  return Number.isFinite(readAt) && Number.isFinite(now) && now >= readAt &&
    now - readAt < CACHE_MS && italyDay(new Date(now)) === today;
}
function calendarCacheKey(slug, mode) { return `fda-calendar-v1:${mode}:${slug}`; }
function validCachedCalendar(data, slug, mode, today, now) {
  if (!LEAGUES.some(([,s]) => s === slug) || !['upcoming','results'].includes(mode) ||
      !data || data.today !== today || !calendarReadingFresh(data.at, now, today) ||
      !Array.isArray(data.rows) || data.rows.length > 900) return false;
  const ids = new Set();
  const first = mode === 'results' ? addDays(today,-6) : today;
  const last = mode === 'results' ? today : addDays(today,6);
  for (const row of data.rows) {
    if (!row || typeof row.id !== 'string' || !/^[a-zA-Z0-9_-]{1,64}$/.test(row.id) || ids.has(row.id) ||
        typeof row.home !== 'string' || !row.home.trim() || row.home.length > 200 ||
        typeof row.away !== 'string' || !row.away.trim() || row.away.length > 200 ||
        row.home.trim().toLowerCase() === row.away.trim().toLowerCase() ||
        typeof row.kickoff !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/.test(row.kickoff) ||
        !Number.isFinite(Date.parse(row.kickoff)) || italyDay(new Date(row.kickoff)) !== row.localDay ||
        row.localDay < first || row.localDay > last ||
        !['upcoming','live','finished','postponed','delayed','cancelled','suspended','unverified'].includes(row.status) ||
        (row.score !== null && (typeof row.score !== 'string' || !/^\d{1,2} – \d{1,2}$/.test(row.score) ||
          !['finished','live'].includes(row.status))) ||
        (mode === 'results' && (row.status !== 'finished' || Date.parse(row.kickoff) > now))) return false;
    ids.add(row.id);
  }
  return true;
}
export function readCalendarCache(slug, mode, today, now = Date.now()) {
  try {
    const data = JSON.parse(readSession(calendarCacheKey(slug, mode)) || 'null');
    return validCachedCalendar(data, slug, mode, today, now) ? data : null;
  } catch { return null; }
}
export function saveCalendarCache(slug, mode, today, rows, now = Date.now()) {
  // Copia solo i campi strettamente necessari, anche se il chiamante ne passa altri.
  const data = {today, at:now, rows:rows.map(({id,home,away,kickoff,localDay,status,score}) =>
    ({id,home,away,kickoff,localDay,status,score}))};
  if (validCachedCalendar(data, slug, mode, today, now)) writeSession(calendarCacheKey(slug, mode), JSON.stringify(data));
}

// La fonte può usare "upcoming" anche per gare rinviate o sospese.
// Le etichette sconosciute non provano che una gara sia effettivamente giocabile.
export function matchStatus(row) {
  if (!row || typeof row.status !== 'string' ||
      (row.status_text != null && typeof row.status_text !== 'string')) return 'unverified';
  const detail = `${row.status} ${row.status_text || ''}`.toLowerCase();
  if (detail.includes('postpon')) return 'postponed';
  if (detail.includes('delay')) return 'delayed';
  if (detail.includes('cancel')) return 'cancelled';
  if (detail.includes('suspend') || detail.includes('abandon')) return 'suspended';
  return ['upcoming','live','finished'].includes(row.status) ? row.status : 'unverified';
}

function goals(value) {
  if (typeof value === 'number' && Number.isInteger(value) && value >= 0 && value <= 99) return value;
  if (typeof value === 'string' && /^\d{1,2}$/.test(value)) return Number(value);
  return null;
}

export function parseDay(data, day, slug, today, mode = 'upcoming', now = Date.now()) {
  if (!['upcoming','results'].includes(mode)) throw Error('Vista non valida');
  if (!data || data.sport !== 'football' || data.date !== day || !Array.isArray(data.matches) ||
      !Number.isInteger(data.count) || data.count !== data.matches.length || data.count >= LIMIT) throw Error('Risposta incompleta o non valida');
  const result = [];
  for (const row of data.matches) {
    if (!row || row.competition_slug !== slug || typeof row.home !== 'string' || !row.home.trim() ||
        typeof row.away !== 'string' || !row.away.trim() || row.home.trim().toLowerCase() === row.away.trim().toLowerCase() ||
        typeof row.time !== 'string' || !/(Z|[+-]\d\d:\d\d)$/.test(row.time) ||
        typeof row.url !== 'string' || !/^\/football\/match\/[^/]+\/[^/]+\/?$/.test(row.url)) throw Error('Gara non verificabile');
    const kickoff = new Date(row.time);
    if (Number.isNaN(kickoff.getTime()) || kickoff.toISOString().slice(0,10) !== day) throw Error('Data non valida');
    const localDay = italyDay(kickoff);
    const first = mode === 'results' ? addDays(today, -6) : today;
    const last = mode === 'results' ? today : addDays(today, 6);
    const status = matchStatus(row);
    if (localDay < first || localDay > last || (mode === 'results' &&
        (status !== 'finished' || !Number.isFinite(now) || kickoff.getTime() > now))) continue;
    const homeScore = goals(row.home_score), awayScore = goals(row.away_score);
    result.push({id: row.url.split('/').filter(Boolean).at(-1), home:row.home.trim(), away:row.away.trim(),
      kickoff:kickoff.toISOString(), localDay, status,
      score: homeScore !== null && awayScore !== null && (status === 'finished' || status === 'live') ? `${homeScore} – ${awayScore}` : null});
  }
  return result;
}
