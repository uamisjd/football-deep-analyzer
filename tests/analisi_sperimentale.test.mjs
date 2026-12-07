import test from 'node:test';
import assert from 'node:assert/strict';
import {selection, matchDetail, standings} from '../src/fda/site/assets/sportscore-analysis-helpers.js';

const now=Date.parse('2030-01-01T12:00:00Z');
const expected={id:'abc123',league:'italian-serie-a',home:'Squadra A',away:'Squadra B',time:'2030-01-02T20:00:00Z'};
const selected=() => new URLSearchParams(expected);
function detail() { return {sport:'football',match:{id:expected.id,competition_slug:expected.league,
  home:expected.home,away:expected.away,home_slug:'squadra-a',away_slug:'squadra-b',status:'upcoming',
  time:expected.time, odds:{bookmaker:20},lineups:{confirmed:true}}}; }
function table() { return {sport:'football',competition_slug:expected.league,tables:[{rows:[
  {team_slug:'squadra-a',pos:2,p:10,w:6,d:2,l:2,gf:20,ga:9,pts:20,form:'WWDWL',odds:500},
  {team_slug:'squadra-b',pos:8,p:11,w:4,d:3,l:4,gf:15,ga:15,pts:15,form:'LDWWD'},
]}]}; }

test('Selezione limitata a gare e leghe valide', () => {
  assert.deepEqual(selection(selected()),expected);
  for (const [key,value] of [['id','../bad'],['league','unlisted'],['home',''],['time','2030-01-02T20:00:00']]) {
    const p=selected(); p.set(key,value); assert.equal(selection(p),null);
  }
});
test('Dettaglio: identità, competizione, orario e stato devono coincidere', () => {
  const m=matchDetail(detail(),expected,now);
  assert.equal(m.home,expected.home); assert.ok(!('odds' in m)); assert.ok(!('lineups' in m));
  for (const change of [
    p=>p.sport='tennis', p=>p.match.id='other', p=>p.match.competition_slug='other',
    p=>p.match.home='Altro', p=>p.match.away='Altro', p=>p.match.time='2030-01-02T21:00:00Z',
    p=>p.match.time='2030-01-02T20:00:00', p=>p.match.status='live',
    p=>p.match.away_slug=p.match.home_slug, p=>p.match.home_slug='../../bad',
  ]) { const p=detail(); change(p); assert.throws(() => matchDetail(p,expected,now)); }
  assert.throws(() => matchDetail(detail(),expected,Date.parse(expected.time)));
});
test('Classifica: confronto solo nello stesso gruppo e senza ambiguità', () => {
  const m=matchDetail(detail(),expected,now), t=table(), result=standings(t,m);
  assert.equal(result.home.gf,20); assert.equal(result.away.p,11); assert.equal(result.home.form,'WWDWL');
  assert.ok(!('odds' in result.home));
  t.tables[0].rows[0].form=null; assert.equal(standings(t,m).home.form,null);
  t.tables[0].rows[0].p=9; assert.equal(standings(t,m).home,null);
  t.tables[0].rows.push(t.tables[0].rows[1]); assert.equal(standings(t,m),null);
  const wrong=table(); wrong.competition_slug='other'; assert.equal(standings(wrong,m),null);
  const split=table(); split.tables=[{rows:[split.tables[0].rows[0]]},{rows:[split.tables[0].rows[1]]}];
  assert.equal(standings(split,m),null);
});

test('Non apre schede per gare rinviate o sospese anche se risultano upcoming', () => {
  for (const status_text of ['Delayed','Postponed','Cancelled','Suspended','Abandoned']) {
    const p=detail(); p.match.status_text=status_text;
    assert.throws(() => matchDetail(p,expected,now));
  }
  const p=detail(); p.match.status_text={};
  assert.throws(() => matchDetail(p,expected,now));
});
