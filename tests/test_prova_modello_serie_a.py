from datetime import UTC, date, datetime
from types import SimpleNamespace
from urllib.error import HTTPError

import pandas as pd
import pytest

from scripts import prova_modello_serie_a as m

NOW = datetime(2026, 12, 6, 12, tzinfo=UTC)
SLUG = m.SLUG


@pytest.fixture(autouse=True)
def small_league(monkeypatch):
    monkeypatch.setattr(m, "league", lambda _: SimpleNamespace(fotmob_id=55, teams=3))


def data():
    fixtures = []
    for i, (home, away, time, status, hg, ag) in enumerate([
        ("Alpha", "Beta", "2026-11-30T15:00:00Z", "finished", 2, 1),
        ("Beta", "Gamma", "2026-11-29T15:00:00Z", "finished", 0, 1),
        ("Gamma", "Alpha", "2026-12-05T16:00:00Z", "scheduled", None, None),
        ("Alpha", "Gamma", "2026-12-07T17:00:00Z", "scheduled", None, None),
        ("Beta", "Alpha", "2026-12-20T15:00:00Z", "scheduled", None, None),
        ("Gamma", "Beta", "2026-12-21T15:00:00Z", "scheduled", None, None),
    ], 1):
        ids = {"Alpha": 1, "Beta": 2, "Gamma": 3}
        fixtures.append({"league_id":55,"season":"2026/2027","match_id":i,
                         "home_id":ids[home],"away_id":ids[away],"home_name":home,"away_name":away,
                         "utc_kickoff":time,"status":status,"home_goals":hg,"away_goals":ag})
    history = []
    for year in (2023, 2024, 2025):
        for i, (h, a) in enumerate((a, b) for a in ("Alpha", "Beta", "Gamma")
                                    for b in ("Alpha", "Beta", "Gamma") if a != b):
            history.append({"league_key":"ITA1","season":f"{year}/{year + 1}",
                            "date":f"{year}-08-{i + 1:02}T15:00:00Z",
                            "home":h,"away":a,"home_goals":1,"away_goals":0})
    for row in fixtures:
        if row["status"] == "finished":
            history.append({"league_key":"ITA1","season":row["season"],"date":row["utc_kickoff"],
                            "home":row["home_name"],"away":row["away_name"],
                            "home_goals":row["home_goals"],"away_goals":row["away_goals"]})
    return pd.DataFrame(fixtures), pd.DataFrame(history)


def payloads(fx, days):
    result = {day:{"sport":"football","date":day.isoformat(),"count":0,"matches":[]} for day in days}
    for row in fx.itertuples(index=False):
        when = pd.Timestamp(row.utc_kickoff)
        if when.date() not in result:
            continue
        status = "finished" if row.status == "finished" or row.match_id == 3 else "upcoming"
        item = {"competition_slug":SLUG,"home":row.home_name,"away":row.away_name,
                "time":row.utc_kickoff,"status":status,"url":f"/football/match/test/id{row.match_id}/"}
        if status == "finished":
            item["home_score"] = "1" if row.match_id == 3 else str(int(row.home_goals))
            item["away_score"] = "2" if row.match_id == 3 else str(int(row.away_goals))
        result[when.date()]["matches"].append(item)
        result[when.date()]["count"] += 1
    return result


def ready():
    fx, hist = data()
    f, h, teams, pairs = m.prepare_archive(fx, hist, NOW)
    days, target = m.plan(f,h,NOW)
    return fx, hist, f, h, teams, pairs, days, target, payloads(f,days)


def test_complete_shadow_adds_candidate_without_mutating_input():
    fx, hist, f, h, _, pairs, _, target, source = ready()
    original_fx, original_hist = fx.copy(deep=True), hist.copy(deep=True)
    updated, counts = m.reconcile(f,h,pairs,source,target,NOW)
    assert counts["finali_concordanti"] == 2 and counts["finali_candidati"] == 1
    assert len(updated) == len(hist)+1 and updated.iloc[-1].home_goals == 1
    pd.testing.assert_frame_equal(fx,original_fx)
    pd.testing.assert_frame_equal(hist,original_hist)


@pytest.mark.parametrize("mutation,reason", [
    (lambda f,h: f.drop(index=5), "calendario_stagione_incompleto"),
    (lambda f,h: pd.concat([f,f.iloc[[0]]]), "archivio_mancante_o_duplicato"),
    (lambda f,h: f.assign(home_id=f.home_id + 100), "squadra_o_coppia_ambigua"),
])
def test_invalid_archives_fail_closed(mutation,reason):
    f,h=data()
    with pytest.raises(m.Unsafe, match=reason):
        m.prepare_archive(mutation(f,h),h,NOW)


def test_missing_or_corrupt_history_fails_closed():
    f,h=data()
    with pytest.raises(m.Unsafe, match="stagione_storica_incompleta"):
        m.prepare_archive(f,h.iloc[1:],NOW)
    h.loc[h.index[-1],"home_goals"] = 12
    with pytest.raises(m.Unsafe, match="storico_stagione_incoerente"):
        m.prepare_archive(f,h,NOW)


@pytest.mark.parametrize("mutate,reason", [
    (lambda p: p[date(2026,12,5)]["matches"][0].update(time="2026-12-05T17:00:00Z"),"orario_in_conflitto"),
    (lambda p: p[date(2026,12,5)]["matches"][0].update(home="Altra"),"coppia_fonte_non_riconosciuta"),
    (lambda p: p[date(2026,12,5)]["matches"][0].update(home_score=None),"finale_non_verificabile"),
    (lambda p: p[date(2026,12,5)]["matches"][0].update(status="upcoming"),"gara_passata_non_conclusa"),
    (lambda p: p[date(2026,11,30)]["matches"][0].update(home_score="9"),"risultato_in_conflitto"),
    (lambda p: p[date(2026,12,7)].update(matches=[],count=0),"gare_attese_mancanti"),
    (lambda p: p[date(2026,12,5)].update(count=100),"risposta_non_valida"),
    (lambda p: p.pop(date(2026,12,2)),"giorni_mancanti"),
])
def test_conflicts_and_omissions_block(mutate,reason):
    _,_,f,h,_,pairs,_,target,p = ready()
    mutate(p)
    with pytest.raises(m.Unsafe, match=reason):
        m.reconcile(f,h,pairs,p,target,NOW)


def test_duplicate_provider_id_across_days_blocks():
    _,_,f,h,_,pairs,_,target,p = ready()
    p[date(2026,12,5)]["matches"][0]["url"] = p[date(2026,11,30)]["matches"][0]["url"]
    with pytest.raises(m.Unsafe, match="id_fonte_duplicato"):
        m.reconcile(f,h,pairs,p,target,NOW)


def test_run_produces_only_diagnostics_and_never_writes(monkeypatch):
    fx,h,_,_,_,_,days,_,p = ready()
    class ReadOnly:
        def read(self, name): return {"fixtures":fx,"history":h}[name].copy()
        def close(self): pass
        def write(self, *args): raise AssertionError("write forbidden")
        def upsert(self, *args): raise AssertionError("upsert forbidden")
    monkeypatch.setattr(m,"Store",ReadOnly)
    monkeypatch.setattr(m,"fetch",lambda day,slug: p[day])
    monkeypatch.setattr(m.time,"sleep",lambda _: None)
    monkeypatch.setattr(m,"from_store",lambda _: SimpleNamespace(is_identity=True))
    calls=[]
    def fit(history, upcoming, **kwargs):
        calls.append(len(history))
        return pd.DataFrame([{"p_home":.4,"p_draw":.3,"p_away":.3,"fair_home":2.5}]),None,None
    monkeypatch.setattr(m,"predict_matches",fit)
    report=m.run(NOW)
    assert report["stato"] == "esperimento_riuscito" and calls == [len(h),len(h)+1]
    assert report["giorni_richiesti"] == len(days)
    assert "p_home" not in report and "fair_home" not in report
    assert all("Alpha" not in str(v) and "Beta" not in str(v) for v in report.values())


def test_429_aborts_without_retry_or_fit(monkeypatch):
    fx,h,_,_,_,_,_,_,_ = ready()
    class ReadOnly:
        def read(self,name): return {"fixtures":fx,"history":h}[name].copy()
        def close(self): pass
    monkeypatch.setattr(m,"Store",ReadOnly)
    calls=[]
    def blocked(day,slug):
        calls.append(day)
        raise HTTPError('https://example.invalid',429,'limited',{},None)
    monkeypatch.setattr(m,"fetch",blocked)
    monkeypatch.setattr(m,"predict_matches",lambda *a,**k: pytest.fail("fit forbidden"))
    report=m.run(NOW)
    assert report["stato"] == "bloccato" and report["motivo"] == "fonte_http_429"
    assert len(calls) == 1


def test_date_gap_too_long_fails_before_fetch():
    _,_,f,h,_,_,_,_,_ = ready()
    f.loc[f.match_id == 3,"utc_kickoff"] = "2026-09-01T12:00:00Z"
    with pytest.raises(m.Unsafe, match="finestra_troppo_lunga"):
        m.plan(f,h,NOW)


def test_premature_finished_rejected():
    _,_,f,h,_,pairs,_,target,p = ready()
    p[date(2026,12,7)]["matches"][0].update(status="finished",home_score="2",away_score="1")
    with pytest.raises(m.Unsafe, match="finale_non_verificabile"):
        m.reconcile(f,h,pairs,p,target,NOW)


def test_plan_skips_intermediate_future_days_but_requires_all_past_days():
    _, _, f, h, _, pairs, _, _, _ = ready()
    f.loc[f.match_id == 4, "utc_kickoff"] = "2026-12-15T17:00:00Z"
    f, h, _, pairs = m.prepare_archive(f, h, NOW)
    days, target = m.plan(f, h, NOW)
    assert days == [date(2026, 11, 29), date(2026, 11, 30), date(2026, 12, 1),
                    date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4),
                    date(2026, 12, 5), date(2026, 12, 6), date(2026, 12, 15)]
    source = payloads(f, days)
    updated, counts = m.reconcile(f, h, pairs, source, target, NOW)
    assert counts["finali_candidati"] == 1 and len(updated) == len(h) + 1
    source.pop(date(2026, 12, 3))
    with pytest.raises(m.Unsafe, match="giorni_mancanti"):
        m.reconcile(f, h, pairs, source, target, NOW)


def test_plan_maximum_includes_target_day():
    _, _, f, h, _, _, _, _, _ = ready()
    later = datetime(2026, 12, 11, 12, tzinfo=UTC)
    days, _ = m.plan(f, h, later)
    assert len(days) == m.MAX_DAYS
    with pytest.raises(m.Unsafe, match="finestra_troppo_lunga"):
        m.plan(f, h, datetime(2026, 12, 12, 12, tzinfo=UTC))


def test_other_league_uses_own_slug_aliases_and_history(monkeypatch):
    fixtures, history = data()
    history["league_key"] = "FRA1"
    monkeypatch.setattr(m, "CANDIDATE_ALIASES", {55: {"alpha fc": "Alpha"}})
    f, h, _, pairs = m.prepare_archive(fixtures, history, NOW, "FRA1")
    days, target = m.plan(f, h, NOW)
    p = payloads(f, days)
    for envelope in p.values():
        for item in envelope["matches"]:
            item["competition_slug"] = m.SLUGS["FRA1"]
            if item["home"] == "Alpha":
                item["home"] = "Alpha FC"
            if item["away"] == "Alpha":
                item["away"] = "Alpha FC"
    updated, counts = m.reconcile(f, h, pairs, p, target, NOW, "FRA1")
    assert counts["finali_candidati"] == 1
    assert set(updated.league_key) == {"FRA1"}
    with pytest.raises(m.Unsafe, match="risposta_non_valida"):
        m.reconcile(f, h, pairs, p, target, NOW, "ITA1")


def test_unsupported_league_fails_before_fetch(monkeypatch):
    fixtures, history = data()
    class ReadOnly:
        def read(self, name): return {"fixtures": fixtures, "history": history}[name]
        def close(self): pass
    monkeypatch.setattr(m, "Store", ReadOnly)
    report = m.run(NOW, "UNKNOWN", lambda *_: pytest.fail("network forbidden"))
    assert report["stato"] == "bloccato" and report["motivo"] == "lega_non_supportata"


@pytest.mark.parametrize("league_key,league_id,source_name,archive_name", [
    ("ENG1", 47, "Brighton Hove Albion", "Brighton"),
    ("ESP1", 87, "CA Osasuna", "Osasuna"),
    ("GER1", 54, "SV Werder Bremen", "Werder Bremen"),
    ("NED1", 57, "SC Cambuur Leeuwarden", "Cambuur"),
    ("NED1", 57, "FC Twente Enschede", "FC Twente"),
    ("POR1", 61, "Nacional da Madeira", "Nacional"),
    ("POR1", 61, "Sporting Braga", "Braga"),
    ("POR1", 61, "CF Estrela Amadora SAD", "Estrela da Amadora"),
    ("POR1", 61, "Viseu", "Académico Viseu"),
])
def test_verified_name_variants_are_scoped_to_league_and_still_check_fixture(
    monkeypatch, league_key, league_id, source_name, archive_name
):
    fixtures, history = data()
    fixtures["league_id"] = league_id
    for column in ("home_name", "away_name"):
        fixtures[column] = fixtures[column].replace({"Alpha": archive_name})
    for column in ("home", "away"):
        history[column] = history[column].replace({"Alpha": archive_name})
    history["league_key"] = league_key
    monkeypatch.setattr(m, "league", lambda _: SimpleNamespace(fotmob_id=league_id, teams=3))
    f, h, _, pairs = m.prepare_archive(fixtures, history, NOW, league_key)
    days, target = m.plan(f, h, NOW)
    p = payloads(f, days)
    for envelope in p.values():
        for item in envelope["matches"]:
            item["competition_slug"] = m.SLUGS[league_key]
            for field in ("home", "away"):
                if item[field] == archive_name:
                    item[field] = source_name
    updated, counts = m.reconcile(f, h, pairs, p, target, NOW, league_key)
    assert counts["finali_candidati"] == 1 and len(updated) == len(h) + 1
    # A locally mapped name never suppresses the exact UTC kickoff check.
    p[date(2026, 12, 5)]["matches"][0]["time"] = "2026-12-05T17:00:00Z"
    with pytest.raises(m.Unsafe, match="orario_in_conflitto"):
        m.reconcile(f, h, pairs, p, target, NOW, league_key)


def test_two_source_names_for_the_same_fixture_still_block(monkeypatch):
    _, _, f, h, _, pairs, _, target, p = ready()
    monkeypatch.setattr(m, "CANDIDATE_ALIASES", {55: {"alpha fc": "Alpha"}})
    item = p[date(2026, 12, 5)]["matches"][0]
    duplicate = dict(item, away="Alpha FC", url="/football/match/test/different-id/")
    p[date(2026, 12, 5)]["matches"].append(duplicate)
    p[date(2026, 12, 5)]["count"] += 1
    with pytest.raises(m.Unsafe, match="gara_archivio_duplicata"):
        m.reconcile(f, h, pairs, p, target, NOW)


def test_aliases_do_not_cross_leagues(monkeypatch):
    _, _, f, h, _, pairs, _, target, p = ready()
    monkeypatch.setattr(m, "league", lambda _: SimpleNamespace(fotmob_id=87, teams=3))
    # An alias configured only for England is not recognized in Spain.
    monkeypatch.setattr(m, "CANDIDATE_ALIASES", {47: {"alpha fc": "Alpha"}})
    for envelope in p.values():
        for item in envelope["matches"]:
            item["competition_slug"] = m.SLUGS["ESP1"]
            if item["away"] == "Alpha":
                item["away"] = "Alpha FC"
    with pytest.raises(m.Unsafe, match="coppia_fonte_non_riconosciuta"):
        m.reconcile(f, h, pairs, p, target, NOW, "ESP1")


@pytest.mark.parametrize("detail", ["Delayed", "Postponed", "Cancelled", "Suspended", "Abandoned"])
def test_future_target_with_non_playable_detail_fails_closed(detail):
    _, _, f, h, _, pairs, _, target, p = ready()
    p[date(2026, 12, 7)]["matches"][0]["status_text"] = detail
    with pytest.raises(m.Unsafe, match="gara_rinviata_o_sospesa"):
        m.reconcile(f, h, pairs, p, target, NOW)
