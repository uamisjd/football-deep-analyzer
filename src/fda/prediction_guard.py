"""Gate pre-deploy per previsioni future: freschezza, identità e coerenza minima.

Non dimostra accuratezza, completezza del calendario o qualità delle fonti.
"""
from __future__ import annotations

import math
from collections import Counter
from datetime import timedelta
from typing import Any

import pandas as pd

from .config import CALENDAR_DAYS, League
from .teams import canonical

MAX_PREDICTION_AGE = timedelta(hours=24)


def _aware(value: Any) -> pd.Timestamp | None:
    try:
        value = pd.Timestamp(value)
        if pd.isna(value) or value.tzinfo is None:
            return None
        return value.tz_convert("UTC")
    except (TypeError, ValueError, OverflowError):
        return None


def prediction_problems(fixtures: pd.DataFrame, predictions: pd.DataFrame,
                        selected: list[League], now: Any) -> dict[str, int]:
    """Conteggi errori, per le gare programmate nei prossimi 30 giorni.

    Un calendario che non riporta le gare non può essere verificato qui. I campi
    mancanti, le date senza fuso e gli identificativi duplicati non sono considerati
    un successo. La selezione dell'ultima previsione segue la scheda partita.
    """
    problems: Counter[str] = Counter()
    at = _aware(now)
    if at is None or not selected:
        return {"contesto_non_valido": 1}
    fcols = {"match_id", "league_id", "status", "utc_kickoff", "home_name", "away_name"}
    pcols = {"match_id", "league_key", "made_at", "utc_kickoff", "home", "away",
             "p_home", "p_draw", "p_away"}
    if fixtures.empty or not fcols.issubset(fixtures.columns):
        return {"calendario_non_verificabile": 1}
    relevant = fixtures[fixtures.league_id.isin([lg.fotmob_id for lg in selected])]
    # Una lega completamente assente non è equivalente a una stagione conclusa.
    # Il solo numero di righe non certifica comunque freschezza o completezza.
    missing_leagues = {lg.fotmob_id for lg in selected} - set(relevant.league_id.dropna())
    if missing_leagues:
        problems["campionato_assente"] = len(missing_leagues)
    scheduled = relevant[relevant.status.eq("scheduled")]
    if scheduled.match_id.isna().any() or scheduled.match_id.duplicated().any():
        return {"id_gara_non_valido": 1}
    rows = []
    for row in scheduled.itertuples(index=False):
        kickoff = _aware(row.utc_kickoff)
        if kickoff is None:
            problems["orario_gara_non_verificabile"] += 1
        elif at <= kickoff <= at + pd.Timedelta(days=CALENDAR_DAYS):
            rows.append((row, kickoff))
    if not rows:
        return dict(problems)
    if predictions.empty or not pcols.issubset(predictions.columns):
        problems["previsione_assente"] += len(rows)
        return dict(problems)
    # La pagina sceglie l'ultima `made_at`, con eventuali NaT in fondo.
    ordered = predictions.copy()
    ordered["_guard_made"] = pd.to_datetime(ordered["made_at"], utc=True, errors="coerce")
    last = ordered.sort_values("_guard_made", kind="stable").drop_duplicates("match_id", keep="last")
    by_id = last.set_index("match_id")
    leagues = {lg.fotmob_id: lg.key for lg in selected}
    for row, kickoff in rows:
        if row.match_id not in by_id.index:
            problems["previsione_assente"] += 1
            continue
        pred = by_id.loc[row.match_id]
        made, predicted_kickoff = _aware(pred.made_at), _aware(pred.utc_kickoff)
        if made is None or made > at or made >= kickoff or at - made > MAX_PREDICTION_AGE:
            problems["previsione_non_fresca"] += 1
        if predicted_kickoff != kickoff:
            problems["calcio_inizio_modificato"] += 1
        names = (row.home_name, row.away_name, pred.home, pred.away)
        if (any(not isinstance(n, str) or not n.strip() for n in names)
                or not isinstance(pred.league_key, str)
                or pred.league_key != leagues[row.league_id]
                or canonical(names[0]) != canonical(names[2])
                or canonical(names[1]) != canonical(names[3])):
            problems["identita_diversa"] += 1
        try:
            probs = [float(pred[key]) for key in ("p_home", "p_draw", "p_away")]
            if (not all(math.isfinite(p) and 0 <= p <= 1 for p in probs)
                    or abs(sum(probs) - 1) > 1e-5):
                problems["probabilita_non_valide"] += 1
        except (TypeError, ValueError, OverflowError):
            problems["probabilita_non_valide"] += 1
    return dict(problems)
