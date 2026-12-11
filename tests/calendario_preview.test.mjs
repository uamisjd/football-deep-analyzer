import test from 'node:test';
import assert from 'node:assert/strict';
import {italyDay, addDays, requestDays, parseDay, calendarReadingFresh} from '../src/fda/site/assets/sportscore-helpers.js';

const day = '2026-12-05', slug = 'italian-serie-a';
function payload() {
  return {sport:'football', date:day, count:1, matches:[{competition_slug:slug,
    home:'Monza', away:'Inter', time:'2026-12-05T14:00:00Z', status:'finished',
    home_score:'2', away_score:'0', url:'/football/match/monza-vs-inter/abc/'}]};
}
test('Giorni locali e capodanno', () => {
  assert.equal(italyDay(new Date('2026-12-31T23:30:00Z')), '2027-01-01');
  assert.equal(addDays('2026-12-31',1), '2027-01-01');
  assert.deepEqual(requestDays('2026-12-05'), ['2026-12-04','2026-12-05','2026-12-06','2026-12-07','2026-12-08','2026-12-09','2026-12-10','2026-12-11','2026-12-12']);
});
test('Estrae solo i campi necessari, niente quote o loghi', () => {
  const p=payload(); p.matches[0].odds={home:2}; p.matches[0].home_logo='https://bad.invalid';
  const [row]=parseDay(p,day,slug,day);
  assert.equal(row.score,'2 – 0');
  assert.equal(row.id,'abc');
  assert.ok(!('odds' in row)); assert.ok(!('home_logo' in row));
});
test('Non mostra punteggi prepartita o parziali invalidi', () => {
  const p=payload(); p.matches[0].status='upcoming';
  assert.equal(parseDay(p,day,slug,day)[0].score,null);
  p.matches[0].status='finished'; p.matches[0].away_score=-1;
  assert.equal(parseDay(p,day,slug,day)[0].score,null);
});
test('Include solo la finestra italiana', () => {
  const p=payload(); p.matches[0].time='2026-12-05T23:30:00Z';
  assert.equal(parseDay(p,day,slug,'2026-12-06').length,1);
  assert.equal(parseDay(p,day,slug,'2026-12-07').length,0);
});
test('Vista risultati: sette giorni italiani, solo finali e punteggi non inventati', () => {
  assert.deepEqual(requestDays('2027-01-01','results'), ['2026-12-25','2026-12-26','2026-12-27','2026-12-28','2026-12-29','2026-12-30','2026-12-31','2027-01-01','2027-01-02']);
  const p=payload();
  const now=Date.parse('2026-12-12T00:00:00Z');
  assert.equal(parseDay(p,day,slug,'2026-12-11','results',now)[0].score, '2 – 0');
  assert.equal(parseDay(p,day,slug,'2026-12-12','results',now).length,0);
  assert.equal(parseDay(p,day,slug,day,'results',Date.parse('2026-12-05T13:00:00Z')).length,0);
  p.matches[0].time='2026-12-05T23:30:00Z';
  assert.equal(parseDay(p,day,slug,'2026-12-06','results',now).length,1);
  p.matches[0].status='live';
  assert.equal(parseDay(p,day,slug,'2026-12-06','results',now).length,0);
  p.matches[0].status='finished'; p.matches[0].away_score=null;
  assert.equal(parseDay(p,day,slug,'2026-12-06','results',now)[0].score,null);
  assert.throws(() => requestDays(day,'invalid'));
  assert.throws(() => parseDay(p,day,slug,day,'invalid'));
});
test('Rifiuta buste troncate o dati ambigui', () => {
  for (const mutate of [
    p => p.count=100, p => p.sport='tennis', p => p.date='2026-12-06',
    p => p.matches[0].time='2026-12-05T14:00:00',
    p => p.matches[0].time='2026-12-06T14:00:00Z',
    p => p.matches[0].competition_slug='other', p => p.matches[0].home='',
    p => p.matches[0].url='https://evil.invalid/',
  ]) {
    const p=payload(); mutate(p);
    assert.throws(() => parseDay(p,day,slug,day));
  }
});

test('Non presenta rinvii, ritardi e stati sconosciuti come gare future valide', () => {
  for (const [detail,expected] of [['Delayed','delayed'],['Postponed','postponed'],
    ['Cancelled','cancelled'],['Suspended','suspended'],['Abandoned','suspended']]) {
    const p=payload(); p.matches[0].status='upcoming'; p.matches[0].status_text=detail;
    p.matches[0].home_score='3'; p.matches[0].away_score='2';
    const row=parseDay(p,day,slug,day)[0];
    assert.equal(row.status,expected); assert.equal(row.score,null);
    assert.equal(parseDay(p,day,slug,day,'results',Date.parse('2026-12-06T00:00:00Z')).length,0);
  }
  const p=payload(); p.matches[0].status='mystery';
  assert.equal(parseDay(p,day,slug,day)[0].status,'unverified');
  p.matches[0].status='upcoming'; p.matches[0].status_text={unexpected:true};
  assert.equal(parseDay(p,day,slug,day)[0].status,'unverified');
});

test('Cache di sessione: riusa solo righe ridotte, complete e recenti', async () => {
  const {readCalendarCache, saveCalendarCache} = await import('../src/fda/site/assets/sportscore-helpers.js');
  const values = new Map();
  globalThis.sessionStorage = {getItem:k => values.get(k) ?? null, setItem:(k,v) => values.set(k,v)};
  try {
    const now=Date.parse('2026-12-05T13:00:00Z');
    const rows=parseDay(payload(),day,slug,day);
    rows[0].odds='non memorizzare';
    saveCalendarCache(slug,'upcoming',day,rows,now);
    const cached=readCalendarCache(slug,'upcoming',day,now+599999);
    assert.equal(cached.rows.length,1);
    assert.ok(!('odds' in cached.rows[0]));
    assert.equal(readCalendarCache(slug,'upcoming',day,now+600000),null);
    assert.equal(readCalendarCache(slug,'upcoming',day,now-1),null);
    assert.equal(readCalendarCache(slug,'upcoming','2026-12-06',now+1),null);
    assert.equal(readCalendarCache(slug,'results',day,now+1),null);
    const key=`fda-calendar-v1:upcoming:${slug}`;
    const tampered=JSON.parse(values.get(key));
    tampered.rows[0].kickoff='non una data';
    values.set(key,JSON.stringify(tampered));
    assert.equal(readCalendarCache(slug,'upcoming',day,now+1),null);
    values.set(key,'{');
    assert.equal(readCalendarCache(slug,'upcoming',day,now+1),null);
    globalThis.sessionStorage = {getItem() { throw Error('storage bloccato'); }, setItem() { throw Error('storage bloccato'); }};
    assert.doesNotThrow(() => saveCalendarCache(slug,'upcoming',day,rows,now));
    assert.equal(readCalendarCache(slug,'upcoming',day,now+1),null);
  } finally { delete globalThis.sessionStorage; }
});

test('Freschezza dal primo caricamento, non dall’ultima risposta', () => {
  const start=Date.parse('2026-12-05T13:00:00Z');
  assert.equal(calendarReadingFresh(start,start+599999,day),true);
  assert.equal(calendarReadingFresh(start,start+600000,day),false);
  assert.equal(calendarReadingFresh(start,start-1,day),false);
  assert.equal(calendarReadingFresh(NaN,start,day),false);
  const midnight=Date.parse('2026-12-05T23:00:00Z');
  assert.equal(calendarReadingFresh(midnight-1000,midnight,day),false);
});
