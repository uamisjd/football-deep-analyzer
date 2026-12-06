from datetime import UTC, datetime

import pandas as pd
import pytest

from scripts.prova_modello_serie_a import Unsafe
from scripts.valuta_modello_serie_a import summarize

NOW = datetime(2026, 12, 6, tzinfo=UTC)


def frames():
    history = pd.DataFrame([
        {"season":"2025/2026","date":"2025-09-01T12:00:00Z","home":"A","away":"B","home_goals":1,"away_goals":0},
        {"season":"2025/2026","date":"2025-09-02T12:00:00Z","home":"B","away":"A","home_goals":0,"away_goals":0},
        {"season":"2026/2027","date":"2026-09-01T12:00:00Z","home":"A","away":"B","home_goals":2,"away_goals":1},
        {"season":"2026/2027","date":"2026-09-02T12:00:00Z","home":"B","away":"A","home_goals":0,"away_goals":0},
    ])
    history["date"] = pd.to_datetime(history.date,utc=True)
    preds = history[history.season == "2026/2027"].copy()
    preds["outcome"] = [0,1]
    preds["n_train"] = [2,3]
    preds["p_home"] = [.4,.4]
    preds["p_draw"] = [.3,.3]
    preds["p_away"] = [.3,.3]
    # Il contratto del backtest restituisce timestamp UTC privi di timezone.
    preds["date"] = preds.date.dt.tz_localize(None)
    return history,preds


def test_summary_does_not_persist_and_only_returns_aggregate():
    history,preds=frames()
    before_h,before_p=history.copy(deep=True),preds.copy(deep=True)
    report=summarize(history,preds,NOW)
    assert report["gare_valutate"] == report["gare_storiche_correnti"] == 2
    assert report["stato"] == "completato" and 0 <= report["rps"] <= 1
    assert not {"p_home","home","away","fair_home"} & report.keys()
    pd.testing.assert_frame_equal(history,before_h)
    pd.testing.assert_frame_equal(preds,before_p)


@pytest.mark.parametrize("change,reason", [
    (lambda p: p.assign(p_home=.9),"backtest_non_verificabile"),
    (lambda p: p.assign(n_train=999),"backtest_non_verificabile"),
    (lambda p: p.assign(home_goals=9),"backtest_non_verificabile"),
    (lambda p: p.assign(outcome=2),"backtest_non_verificabile"),
    (lambda p: p.assign(home='Altro'),"partita_backtest_non_trovata"),
    (lambda p: pd.concat([p,p.iloc[[0]]]),"backtest_duplicato_o_futuro"),
    (lambda p: p.assign(date=pd.Timestamp('2026-12-07')),"backtest_duplicato_o_futuro"),
])
def test_invalid_backtest_is_rejected(change,reason):
    history,preds=frames()
    with pytest.raises(Unsafe,match=reason):
        summarize(history,change(preds),NOW)
