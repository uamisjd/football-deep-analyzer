// Parser di sola lettura: non restituisce quote, loghi, distinte o dati grezzi.
import {LEAGUES, matchStatus} from './sportscore-helpers.js';

const slugPattern = /^[a-z0-9][a-z0-9-]{0,79}$/;
const idPattern = /^[a-zA-Z0-9_-]{1,64}$/;
const teamName = value => typeof value === 'string' && value.trim().length > 0 && value.length <= 120;
const zonedTime = value => typeof value === 'string' && /(Z|[+-]\d\d:\d\d)$/.test(value) && Number.isFinite(Date.parse(value));

export function selection(params) {
  const id = params.get('id'), league = params.get('league'), home = params.get('home'),
    away = params.get('away'), time = params.get('time');
  if (!idPattern.test(id || '') || !LEAGUES.some(([, slug]) => slug === league) ||
      !teamName(home) || !teamName(away) || home === away || !zonedTime(time)) return null;
  return {id, league, home, away, time};
}

export function matchDetail(payload, expected, now = Date.now()) {
  const m = payload?.match;
  if (!expected || payload?.sport !== 'football' || !m || m.id !== expected.id ||
      m.competition_slug !== expected.league || m.home !== expected.home || m.away !== expected.away ||
      !teamName(m.home) || !teamName(m.away) || m.home === m.away ||
      !slugPattern.test(m.home_slug || '') || !slugPattern.test(m.away_slug || '') ||
      m.home_slug === m.away_slug || matchStatus(m) !== 'upcoming' || !zonedTime(m.time) ||
      !Number.isFinite(now) || Date.parse(m.time) <= now || Date.parse(m.time) !== Date.parse(expected.time)) {
    throw Error('Gara non verificabile o cambiata');
  }
  return {id:m.id, league:m.competition_slug, home:m.home, away:m.away,
    homeSlug:m.home_slug, awaySlug:m.away_slug, time:new Date(m.time).toISOString()};
}

function teamStats(r) {
  const keys = ['pos','p','w','d','l','gf','ga','pts'];
  if (!keys.every(k => Number.isInteger(r[k]) && r[k] >= 0 && r[k] <= 500) ||
      r.pos < 1 || r.pos > 60 || r.p < 1 || r.p > 80 || r.w + r.d + r.l !== r.p) return null;
  const form = typeof r.form === 'string' && /^[WDL]{1,5}$/.test(r.form) && r.form.length <= r.p ? r.form : null;
  return Object.fromEntries(keys.map(k => [k, r[k]]).concat([['form',form]]));
}

export function standings(payload, match) {
  if (!match || payload?.sport !== 'football' || payload.competition_slug !== match.league ||
      !Array.isArray(payload.tables) || payload.tables.length > 20 ||
      payload.tables.some(t => !t || !Array.isArray(t.rows) || t.rows.length > 100)) return null;
  const tables = payload.tables.filter(t => t.rows.some(r => r?.team_slug === match.homeSlug) &&
    t.rows.some(r => r?.team_slug === match.awaySlug));
  // Ambiguità su gruppi o identità: nessun dato comparativo.
  if (tables.length !== 1) return null;
  const rows = tables[0].rows;
  const home = rows.filter(r => r?.team_slug === match.homeSlug);
  const away = rows.filter(r => r?.team_slug === match.awaySlug);
  if (home.length !== 1 || away.length !== 1) return null;
  return {home:teamStats(home[0]), away:teamStats(away[0])};
}
