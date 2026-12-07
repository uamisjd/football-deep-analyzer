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
