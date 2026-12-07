from datetime import date
from urllib.error import HTTPError, URLError

import pandas as pd
import pytest

from fda.config import leagues
from scripts import riconcilia_sportscore as rec

DAY = date(2026, 12, 5)
SLUG = "italian-serie-a"


def stored():
    return pd.DataFrame([{"league_id": 55, "season": "2026/2027", "match_id": 123,
                          "home_name": "Monza", "away_name": "Inter", "status": "scheduled",
                          "utc_kickoff": "2026-12-05T14:00:00Z", "home_goals": None, "away_goals": None}])


def payload():
    return {"sport": "football", "date": DAY.isoformat(), "count": 1, "matches": [{
        "competition_slug": SLUG, "home": "Monza", "away": "Inter Milan", "status": "finished",
        "home_score": "2", "away_score": "0", "time": "2026-12-05T14:00:00+00:00",
        "url": "/football/match/monza-vs-inter/abc123/",
    }]}


def test_candidate_result_does_not_modify_input():
    df = stored()
    original = df.copy(deep=True)
    results = rec.Reconciler(df, 55, "2026/2027").inspect(payload(), DAY, SLUG)
    assert results["coppia_candidata"] == results["risultato_nuovo_candidato"] == 1
    pd.testing.assert_frame_equal(original, df)


@pytest.mark.parametrize("league_id,stored_name,provider_name", [
    (53, "Strasbourg", "RC Strasbourg Alsace"),
    (53, "Le Havre", "Havre Athletic Club"),
    (53, "Brest", "Stade Brestois 29"),
    (54, "Elversberg", "SV 07 Elversberg"),
    (57, "Excelsior", "Excelsior SBV"),
    (87, "Espanyol", "RCD Espanyol de Barcelona"),
])
def test_prototype_specific_aliases(league_id, stored_name, provider_name):
    df = stored().assign(league_id=league_id, home_name=stored_name)
    p = payload()
    p["matches"][0]["home"] = provider_name
    counts = rec.Reconciler(df, league_id, "2026/2027").inspect(p, DAY, SLUG)
    assert counts["coppia_candidata"] == 1


def test_date_shift_and_existing_result_conflict():
    df = stored()
    df.loc[0, ["status", "home_goals", "away_goals", "utc_kickoff"]] = [
        "finished", 1, 2, "2026-12-04T14:00:00Z"]
    counts = rec.Reconciler(df, 55, "2026/2027").inspect(payload(), DAY, SLUG)
    assert counts["orario_diverso"] == counts["risultato_conflitto"] == 1


def test_unknown_and_ambiguous_are_not_matched():
    p = payload()
    p["matches"][0]["home"] = "Squadra sconosciuta"
    assert rec.Reconciler(stored(), 55, "2026/2027").inspect(p, DAY, SLUG)["coppia_non_trovata"] == 1
    two = pd.concat([stored(), stored().assign(match_id=456)])
    assert rec.Reconciler(two, 55, "2026/2027").inspect(payload(), DAY, SLUG)["coppia_ambigua"] == 1


def test_duplicate_ids_or_two_source_games_for_pair_are_rejected():
    p = payload()
    item = p["matches"][0].copy()
    p["matches"].append(item)
    p["count"] = 2
    with pytest.raises(ValueError):
        rec.Reconciler(stored(), 55, "2026/2027").inspect(p, DAY, SLUG)
    item["url"] = "/football/match/monza-vs-inter/def456/"
    with pytest.raises(ValueError):
        rec.Reconciler(stored(), 55, "2026/2027").inspect(p, DAY, SLUG)


@pytest.mark.parametrize("value", [None, True, -1, "-1", 100, "100", "1.0", 1.2, "١"])
def test_invalid_scores(value):
    assert rec.score(value) is None


def test_truncated_wrong_league_or_date_are_rejected():
    for field, value in [("competition_slug", "wrong"), ("time", "2026-12-06T14:00:00Z")]:
        p = payload()
        p["matches"][0][field] = value
        with pytest.raises(ValueError):
            rec.Reconciler(stored(), 55, "2026/2027").inspect(p, DAY, SLUG)
    p = payload()
    p["matches"] *= 100
    p["count"] = 100
    with pytest.raises(ValueError):
        rec.Reconciler(stored(), 55, "2026/2027").inspect(p, DAY, SLUG)


@pytest.mark.parametrize("error", [
    HTTPError("https://example.invalid", 429, "limit", {}, None),
    HTTPError("https://example.invalid", 503, "unavailable", {}, None),
    URLError("connection failure"),
    ValueError("malformed response"),
])
def test_source_error_stops_all_requests(monkeypatch, error):
    first, second = leagues()[:2]
    monkeypatch.setattr(rec, "LEAGUES", {first.name: SLUG, second.name: "english-premier-league"})
    monkeypatch.setattr(rec, "leagues", lambda: [first, second])
    calls = []
    def get(*args):
        calls.append(args)
        raise error
    monkeypatch.setattr(rec, "fetch", get)
    monkeypatch.setattr(rec.time, "sleep", lambda _: None)
    archives = pd.concat([stored(), stored().assign(league_id=second.fotmob_id)])
    report, failed = rec.run(archives, DAY, 14)
    assert failed and report["stopped_on_block"] and len(calls) == 1
    assert report["leagues"][second.name]["days_ok"] == 0


def test_missing_archive_is_not_treated_as_success(monkeypatch):
    lg = leagues()[0]
    monkeypatch.setattr(rec, "LEAGUES", {lg.name: SLUG})
    monkeypatch.setattr(rec, "leagues", lambda: [lg])
    report, failed = rec.run(stored().iloc[:0], DAY, 1)
    assert failed and report["leagues"][lg.name]["errors"] == ["archivio_non_valido"]
