"""Regressione: daily→collect deve ricevere interi, non oggetti typer.Option.

Bug reale (run daily 2026-09-08 16:07 UTC): daily_cmd chiamava collect_cmd()
senza max_backfill → il default restava typer.Option → TypeError su
old[:max_backfill] alla prima lega senza Understat (NED1).
"""
import warnings

import pandas as pd
import pytest
import typer

import fda.collect as collect_mod
import fda.site.build as site_build_mod
import fda.store as store_mod
from fda.cli import daily_cmd
from fda.collect import CollectReport


class FakeStore:
    def read(self, table): return pd.DataFrame()
    def summary(self): return pd.DataFrame([{"table": "fixtures", "rows": 0}])
    def close(self): pass


class FakeBuilder:
    def __init__(self, *a, **k): pass
    def build(self): return {"matches": 0}


def test_daily_passes_int_limits_to_collect(tmp_path, monkeypatch):
    warnings.filterwarnings("ignore")
    captured = {}

    def fake_collect_all(keys=None, store=None, **kw):
        captured.update(kw)
        from datetime import UTC, datetime
        return [CollectReport(league="ITA1", run_at=datetime.now(UTC), fixtures=1)]

    import fda.prediction_guard as guard_mod

    monkeypatch.setattr(guard_mod, "prediction_problems", lambda *a: {})
    monkeypatch.setattr(collect_mod, "collect_all", fake_collect_all)
    monkeypatch.setattr(store_mod, "Store", FakeStore)
    monkeypatch.setattr(site_build_mod, "SiteBuilder", FakeBuilder)
    monkeypatch.setattr(site_build_mod, "SITE_DIR", tmp_path)
    daily_cmd(league_keys=["ITA1"], skip_predict=True)
    assert isinstance(captured["max_backfill"], int), \
        f"max_backfill non è un intero: {type(captured['max_backfill'])}"
    assert captured["max_backfill"] == 40
    assert isinstance(captured["max_matches"], int)


def test_daily_passes_ints_to_calibrate(tmp_path, monkeypatch):
    """Stesso bug, altro comando (docs/48 §5): daily→calibrate deve ricevere interi.

    Riprodotto il 2026-09-20: ``calibrate_cmd()`` senza argomenti riceveva ``typer.Option`` →
    ``TypeError: '<' not supported between instances of 'int' and 'OptionInfo'`` dentro
    ``fit``, catturato dal ``try`` del daily → «calibrate fallito» e calibrazione mai
    risalvata dal 13/09 (``calibration.parquet`` fermo, ``backtest.parquet`` aggiornato).
    """
    import fda.cli as cli_mod
    import fda.models.calibration as cal_mod
    import fda.models.season_sim as sim_mod
    import fda.prediction_guard as guard_mod

    monkeypatch.setattr(guard_mod, "prediction_problems", lambda *a: {})
    warnings.filterwarnings("ignore")
    captured = {}

    class StoreConBacktest(FakeStore):
        def read(self, table):
            if table == "backtest":
                return pd.DataFrame([{"p_home": 0.4, "p_draw": 0.3, "p_away": 0.3}])
            return pd.DataFrame()

        def upsert(self, table, rows):
            captured["salvato"] = table
            return 1

    def fake_fit(bt, folds, min_rows):
        captured["folds"], captured["min_rows"] = folds, min_rows
        return cal_mod.Calibration()

    def fake_collect_all(keys=None, store=None, **kw):
        from datetime import UTC, datetime
        return [CollectReport(league="ITA1", run_at=datetime.now(UTC), fixtures=1)]

    monkeypatch.setattr(collect_mod, "collect_all", fake_collect_all)
    monkeypatch.setattr(store_mod, "Store", StoreConBacktest)
    monkeypatch.setattr(site_build_mod, "SiteBuilder", FakeBuilder)
    monkeypatch.setattr(site_build_mod, "SITE_DIR", tmp_path)
    monkeypatch.setattr(cal_mod, "fit", fake_fit)
    # gli altri passi del daily non sono sotto test: no-op
    monkeypatch.setattr(cli_mod, "predict_cmd", lambda **kw: None)
    monkeypatch.setattr(cli_mod, "backtest_cmd", lambda **kw: None)
    monkeypatch.setattr(cli_mod, "mercati_monitor_cmd", lambda **kw: None)
    monkeypatch.setattr(sim_mod, "simulate_all", lambda *a, **kw: pd.DataFrame())
    daily_cmd(league_keys=["ITA1"], skip_predict=False)
    assert isinstance(captured.get("folds"), int) and isinstance(captured.get("min_rows"), int), \
        f"calibrate non ha ricevuto interi: {captured}"
    assert captured["min_rows"] == 1200 and captured["folds"] == 6
    # dry_run deve essere False (non un OptionInfo truthy): la calibrazione va salvata
    assert captured.get("salvato") == "calibration"


@pytest.mark.parametrize("reports_kind", ["empty", "no_fixtures", "error", "cups_only"])
def test_daily_blocks_publication_without_updated_fixtures(tmp_path, monkeypatch, reports_kind):
    from datetime import UTC, datetime

    reports = [] if reports_kind == "empty" else [CollectReport(
        league="ITA1", run_at=datetime.now(UTC),
        errors=["fotmob: HTTP 401"] if reports_kind == "error" else [],
    )]
    if reports_kind == "cups_only":
        reports.append(CollectReport(league="CUPS", run_at=datetime.now(UTC), fixtures=100))
    monkeypatch.setattr(collect_mod, "collect_all", lambda *a, **kw: reports)
    monkeypatch.setattr(store_mod, "Store", FakeStore)
    built = []
    monkeypatch.setattr(site_build_mod, "SiteBuilder", lambda *a, **kw: built.append(True))
    monkeypatch.setattr(site_build_mod, "SITE_DIR", tmp_path)
    with pytest.raises(typer.Exit) as exc:
        daily_cmd(league_keys=["ITA1"], skip_predict=True)
    assert exc.value.exit_code == 1
    assert not built


@pytest.mark.parametrize("kind", ["missing", "empty", "duplicate_failure"])
def test_daily_blocks_when_a_selected_league_is_missing_or_empty(tmp_path, monkeypatch, kind):
    """Una lega riuscita e le coppe non rendono fresco un altro campionato."""
    from datetime import UTC, datetime

    reports = [CollectReport(league="ITA1", run_at=datetime.now(UTC), fixtures=380),
               CollectReport(league="CUPS", run_at=datetime.now(UTC), fixtures=100)]
    if kind != "missing":
        reports.append(CollectReport(league="ENG1", run_at=datetime.now(UTC), fixtures=0))
    if kind == "duplicate_failure":
        reports.append(CollectReport(league="ENG1", run_at=datetime.now(UTC), fixtures=380))
    monkeypatch.setattr(collect_mod, "collect_all", lambda *a, **kw: reports)
    monkeypatch.setattr(store_mod, "Store", FakeStore)
    built = []
    monkeypatch.setattr(site_build_mod, "SiteBuilder", lambda *a, **kw: built.append(True))
    monkeypatch.setattr(site_build_mod, "SITE_DIR", tmp_path)
    with pytest.raises(typer.Exit) as exc:
        daily_cmd(league_keys=["ITA1", "ENG1"], skip_predict=True)
    assert exc.value.exit_code == 1
    assert not built


def test_daily_allows_all_selected_leagues_with_fixtures(tmp_path, monkeypatch):
    from datetime import UTC, datetime

    import fda.prediction_guard as guard_mod

    reports = [CollectReport(league=key, run_at=datetime.now(UTC), fixtures=1)
               for key in ("ITA1", "ENG1")]
    monkeypatch.setattr(guard_mod, "prediction_problems", lambda *a: {})
    monkeypatch.setattr(collect_mod, "collect_all", lambda *a, **kw: reports)
    monkeypatch.setattr(store_mod, "Store", FakeStore)
    monkeypatch.setattr(site_build_mod, "SiteBuilder", FakeBuilder)
    monkeypatch.setattr(site_build_mod, "SITE_DIR", tmp_path)
    daily_cmd(league_keys=["ITA1", "ENG1"], skip_predict=True)


@pytest.mark.parametrize("case,allowed", [("fresh", True), ("stale_other_league", False),
                                          ("missing", False), ("bad_kickoff", False)])
def test_skip_predict_still_guards_every_published_league(monkeypatch, case, allowed):
    """Anche un dispatch solo per ITA1 non può pubblicare previsioni ENG1 vecchie."""
    from datetime import UTC, datetime, timedelta

    import fda.cli as cli_mod
    from fda.config import league

    now = datetime.now(UTC)
    kickoff = now + timedelta(days=2)
    fixtures = pd.DataFrame([
        {"match_id": 1, "league_id": league("ITA1").fotmob_id, "status": "scheduled",
         "utc_kickoff": kickoff, "home_name": "Roma", "away_name": "Napoli"},
        {"match_id": 2, "league_id": league("ENG1").fotmob_id, "status": "scheduled",
         "utc_kickoff": kickoff, "home_name": "Arsenal", "away_name": "Chelsea"},
    ])
    preds = pd.DataFrame([
        {"match_id": 1, "league_key": "ITA1", "utc_kickoff": kickoff, "home": "Roma", "away": "Napoli",
         "made_at": now - timedelta(hours=1), "p_home": .4, "p_draw": .3, "p_away": .3},
        {"match_id": 2, "league_key": "ENG1", "utc_kickoff": kickoff, "home": "Arsenal", "away": "Chelsea",
         "made_at": now - timedelta(hours=1), "p_home": .4, "p_draw": .3, "p_away": .3},
    ])
    if case == "stale_other_league":
        preds.loc[1, "made_at"] = now - timedelta(days=2)
    elif case == "missing":
        preds = preds.iloc[:1]
    elif case == "bad_kickoff":
        preds.loc[1, "utc_kickoff"] = kickoff + timedelta(hours=1)
    closed = []

    class PredictionsStore:
        def read(self, table):
            return {"fixtures": fixtures, "predictions": preds}[table]
        def close(self):
            closed.append(True)

    built, calculated = [], []
    monkeypatch.setattr(store_mod, "Store", PredictionsStore)
    # Questo scenario sintetico rappresenta un sito con due leghe pubblicate.
    monkeypatch.setattr(cli_mod, "leagues", lambda *args: [league("ITA1"), league("ENG1")])
    monkeypatch.setattr(cli_mod, "collect_cmd", lambda **kwargs: None)
    monkeypatch.setattr(cli_mod, "predict_cmd", lambda **kwargs: calculated.append(True))
    monkeypatch.setattr(cli_mod, "build_cmd", lambda: built.append(True))
    if allowed:
        daily_cmd(league_keys=["ITA1"], skip_predict=True)
        assert built == [True]
    else:
        with pytest.raises(typer.Exit) as exc:
            daily_cmd(league_keys=["ITA1"], skip_predict=True)
        assert exc.value.exit_code == 1
        assert not built
    assert not calculated
    assert closed == [True]
