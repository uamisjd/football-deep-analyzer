from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest
import typer

from fda.config import league
from fda.prediction_guard import prediction_problems

NOW = datetime(2026, 12, 5, 12, tzinfo=UTC)
LG = league("ITA1")


def data():
    kickoff = NOW + timedelta(days=2)
    fixtures = pd.DataFrame([{"match_id": 1, "league_id": LG.fotmob_id, "status": "scheduled",
                                  "utc_kickoff": kickoff, "home_name": "Roma", "away_name": "Napoli"}])
    preds = pd.DataFrame([{"match_id": 1, "league_key": "ITA1", "utc_kickoff": kickoff,
                               "home": "Roma", "away": "Napoli", "made_at": NOW - timedelta(hours=1),
                               "p_home": .4, "p_draw": .3, "p_away": .3}])
    return fixtures, preds


def test_fresh_predictions_pass():
    fixtures, preds = data()
    assert prediction_problems(fixtures, preds, [LG], NOW) == {}


@pytest.mark.parametrize("field,value,error", [
    ("made_at", NOW - timedelta(days=2), "previsione_non_fresca"),
    ("made_at", NOW + timedelta(minutes=1), "previsione_non_fresca"),
    ("made_at", None, "previsione_non_fresca"),
    ("utc_kickoff", NOW + timedelta(days=3), "calcio_inizio_modificato"),
    ("home", "Inter", "identita_diversa"),
    ("league_key", "ENG1", "identita_diversa"),
    ("p_home", float("nan"), "probabilita_non_valide"),
    ("p_home", .9, "probabilita_non_valide"),
])
def test_inconsistent_prediction_blocks(field, value, error):
    fixtures, preds = data()
    preds[field] = [value]
    assert prediction_problems(fixtures, preds, [LG], NOW)[error] == 1


def test_missing_and_duplicate_and_unknown_kickoff():
    fixtures, preds = data()
    assert prediction_problems(fixtures, pd.DataFrame(), [LG], NOW)["previsione_assente"] == 1
    assert prediction_problems(pd.concat([fixtures, fixtures]), preds, [LG], NOW)["id_gara_non_valido"] == 1
    fixtures["utc_kickoff"] = None
    assert prediction_problems(fixtures, preds, [LG], NOW)["orario_gara_non_verificabile"] == 1


def test_absent_league_is_not_confused_with_end_of_season():
    fixtures, preds = data()
    other = league("ENG1")
    assert prediction_problems(fixtures, preds, [LG, other], NOW)["campionato_assente"] == 1
    fixtures["status"] = "finished"
    assert prediction_problems(fixtures, pd.DataFrame(), [LG, other], NOW)["campionato_assente"] == 1


def test_no_future_match_is_valid_at_end_of_season():
    fixtures, _preds = data()
    fixtures["status"] = "finished"
    assert prediction_problems(fixtures, pd.DataFrame(), [LG], NOW) == {}


def test_last_prediction_selected_as_in_site():
    fixtures, preds = data()
    old = preds.copy()
    old["made_at"] = NOW - timedelta(days=3)
    assert prediction_problems(fixtures, pd.concat([preds, old]), [LG], NOW) == {}
    newer = preds.copy()
    newer["home"] = "Inter"
    newer["made_at"] = NOW
    assert prediction_problems(fixtures, pd.concat([preds, newer]), [LG], NOW)["identita_diversa"] == 1


def test_daily_stops_before_build_on_stale_predictions(monkeypatch):
    from fda import cli, store

    fixtures, preds = data()
    preds["made_at"] = NOW - timedelta(days=1000)
    fixtures["utc_kickoff"] = datetime.now(UTC) + timedelta(days=2)
    class Store:
        def read(self, table):
            return {"fixtures": fixtures, "predictions": preds}[table]
        def close(self): pass
    built = []
    monkeypatch.setattr(store, "Store", Store)
    monkeypatch.setattr(cli, "collect_cmd", lambda **kw: None)
    monkeypatch.setattr(cli, "calibrate_cmd", lambda **kw: None)
    monkeypatch.setattr(cli, "predict_cmd", lambda **kw: None)
    monkeypatch.setattr(cli, "build_cmd", lambda: built.append(True))
    with pytest.raises(typer.Exit):
        cli.daily_cmd(league_keys=["ITA1"], skip_predict=False)
    assert not built
