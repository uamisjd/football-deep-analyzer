"""Valutazione cronologica isolata del modello grezzo su Serie A (no reti o scritture).

Le finestre si addestrano sul passato. I parametri del modello potrebbero però
essere stati scelti sullo stesso archivio: non è una validazione prospettica
indipendente della versione calibrata che verrebbe pubblicata.
"""
from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from typing import Any

import pandas as pd

from fda.config import season
from fda.models.backtest import backtest_summary, chronological_backtest
from fda.models.predict import xi_for_league
from fda.store import Store
from scripts.prova_modello_serie_a import KEY, Unsafe, aware, prepare_archive


def summarize(history: pd.DataFrame, predictions: pd.DataFrame, asof: datetime) -> dict[str, Any]:
    required = {"date", "home", "away", "home_goals", "away_goals", "outcome", "n_train",
                "p_home", "p_draw", "p_away"}
    if predictions.empty or not required.issubset(predictions.columns):
        raise Unsafe("backtest_mancante")
    current = history[history.season == season()].copy()
    preds = predictions.copy()
    # chronological_backtest rimuove il fuso dai timestamp UTC dell'archivio.
    def backtest_date(value: Any) -> pd.Timestamp:
        try:
            stamp = pd.Timestamp(value)
            if pd.isna(stamp):
                raise ValueError
            return stamp.tz_localize("UTC") if stamp.tzinfo is None else stamp.tz_convert("UTC")
        except (TypeError, ValueError, OverflowError) as exc:
            raise Unsafe("data_backtest_non_valida") from exc
    preds["date"] = [backtest_date(x) for x in preds.date]
    current["date"] = [aware(x) for x in current.date]
    keys = ["date", "home", "away"]
    if (preds.duplicated(keys).any() or current.duplicated(keys).any()
            or (preds.date >= aware(asof)).any()):
        raise Unsafe("backtest_duplicato_o_futuro")
    # Solo le partite della stagione corrente: nessun esito inventato o fuori campione di riferimento.
    compared = preds.merge(current[keys + ["home_goals", "away_goals"]], on=keys,
                           how="left", suffixes=("", "_archivio"), validate="one_to_one", indicator=True)
    if (compared._merge != "both").any():
        raise Unsafe("partita_backtest_non_trovata")
    for r in compared.itertuples(index=False):
        actual = 0 if r.home_goals > r.away_goals else 1 if r.home_goals == r.away_goals else 2
        probs = [r.p_home, r.p_draw, r.p_away]
        earlier = int((history.date < r.date).sum())
        if (r.home_goals != r.home_goals_archivio or r.away_goals != r.away_goals_archivio
                or r.outcome != actual or not 0 < r.n_train <= earlier
                or not all(math.isfinite(float(x)) and 0 <= x <= 1 for x in probs)
                or abs(sum(probs) - 1) > 1e-6):
            raise Unsafe("backtest_non_verificabile")
    summary = backtest_summary(preds)
    return {"stato":"completato", "lega":KEY, "gare_valutate":len(preds),
            "gare_storiche_correnti":len(current), "rps":round(summary["rps"],4),
            "rps_riferimento_fisso":round(summary["naive"],4), "log_loss":round(summary["logloss"],4),
            "nota":"modello grezzo, campione storico, non prova prospettica indipendente"}


def run(asof: datetime | None = None) -> dict[str, Any]:
    now = asof or datetime.now(UTC)
    store = Store()
    try:
        _, hist, _, _ = prepare_archive(store.read("fixtures"), store.read("history"), now)
        # Si avvia dalla prima gara della stagione corrente: il fit vede solo stagioni precedenti.
        n_prior = int((hist.season != season()).sum())
        out = chronological_backtest(hist, step_days=14, min_train=n_prior, xi=xi_for_league(KEY))
        return summarize(hist, out, now)
    except Unsafe as exc:
        return {"stato":"bloccato", "motivo":str(exc)}
    finally:
        store.close()


def main() -> int:
    report = run()
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["stato"] == "completato" else 1


if __name__ == "__main__":
    raise SystemExit(main())
