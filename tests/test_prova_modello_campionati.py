from itertools import pairwise
from urllib.error import HTTPError

from scripts import prova_modello_campionati as m


def test_every_league_is_checked_and_requests_are_spaced(monkeypatch):
    now = [0.0]
    times = []
    monkeypatch.setattr(m.time,"monotonic",lambda:now[0])
    monkeypatch.setattr(m.time,"sleep",lambda seconds: now.__setitem__(0,now[0]+seconds))
    monkeypatch.setattr(m,"fetch",lambda day,slug: times.append(now[0]) or {})
    def run(asof, key, reader):
        reader('day1',key)
        reader('day2',key)
        return {"stato":"esperimento_riuscito","lega":key}
    monkeypatch.setattr(m,"run",run)
    report=m.run_all()
    assert report['stato']=='sonda_completata' and report['leghe_esaminate']==7
    assert report['richieste']==14
    assert all(b-a >= 1 for a,b in pairwise(times))


def test_one_block_stops_all_leagues_without_retry(monkeypatch):
    calls=[]
    def run(asof,key,reader):
        calls.append(key)
        return {"stato":"bloccato","lega":key,"motivo":"fonte_http_429"}
    monkeypatch.setattr(m,"run",run)
    report=m.run_all()
    assert report['stato']=='interrotto' and calls==['ITA1']
    assert report['leghe_esaminate']==1


def test_one_bad_league_does_not_imply_other_success(monkeypatch):
    calls=[]
    def run(asof,key,reader):
        calls.append(key)
        return {"stato":"bloccato","lega":key,"motivo":"orario_in_conflitto"}
    monkeypatch.setattr(m,"run",run)
    report=m.run_all()
    assert report['stato']=='sonda_completata' and len(calls)==7
    assert all(x['stato']=='bloccato' for x in report['leghe'])


def test_source_error_is_reported_by_isolated_run(monkeypatch):
    # The wrapper does not itself retry or alter errors returned by run().
    err=HTTPError('https://example.invalid',503,'unavailable',{},None)
    monkeypatch.setattr(m,"fetch",lambda *_: (_ for _ in ()).throw(err))
    def run(asof,key,reader):
        try: reader('day',key)
        except HTTPError as exc: return {"stato":"bloccato","lega":key,"motivo":f"fonte_http_{exc.code}"}
        raise AssertionError('expected failure')
    monkeypatch.setattr(m,"run",run)
    report=m.run_all()
    assert report['stato']=='interrotto' and report['richieste']==1


def test_invalid_source_response_stops_all_leagues(monkeypatch):
    calls = []
    def run(asof, key, reader):
        calls.append(key)
        return {"stato": "bloccato", "lega": key, "motivo": "risposta_non_valida"}
    monkeypatch.setattr(m, "run", run)
    assert m.run_all()["stato"] == "interrotto"
    assert calls == ["ITA1"]
