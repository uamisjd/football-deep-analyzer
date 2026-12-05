"""Confronto offline della freschezza di OpenFootball con i Parquet di progetto.

Non scarica o pubblica dati. I file JSON sono letti da una directory locale: non
vanno considerati affidabili solo perché esistono o perché GitHub li rigenera.
Esempio: python -m scripts.audit_openfootball --input-dir data/cache/openfootball-audit \\
    --data data/processed --as-of 2026-12-05
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from fda.config import leagues

FILES = {
    "it.1": "ITA1", "en.1": "ENG1", "es.1": "ESP1", "de.1": "GER1",
    "fr.1": "FRA1", "nl.1": "NED1", "pt.1": "POR1",
}


def summarize_openfootball(payload: Any, as_of: date) -> dict[str, Any]:
    """Conta solo finali espliciti con data valida; i risultati futuri sono anomalie."""
    if not isinstance(payload, dict) or not isinstance(payload.get("matches"), list):
        raise TypeError("manca la lista matches")
    matches = payload["matches"]
    final_dates = []
    invalid = future = unsupported_score = 0
    for match in matches:
        if not isinstance(match, dict):
            invalid += 1
            continue
        score = match.get("score")
        if score is None:
            continue
        if not isinstance(score, dict):
            # Alcuni payload contengono una lista invece di score.ft: finché il
            # significato non è verificato, non attribuirle un risultato finale.
            unsupported_score += 1
            continue
        final = score.get("ft")
        if final is None:
            continue
        if (not isinstance(final, list) or len(final) != 2
                or any(type(n) is not int or n < 0 for n in final)):
            invalid += 1
            continue
        try:
            raw_date = match.get("date")
            if not isinstance(raw_date, str):
                raise TypeError("data non valida")
            day = date.fromisoformat(raw_date)
        except (TypeError, ValueError):
            invalid += 1
            continue
        if day > as_of:
            future += 1
            continue
        final_dates.append(day)
    return {"matches": len(matches), "finals": len(final_dates),
            "latest_final": max(final_dates).isoformat() if final_dates else None,
            "invalid": invalid, "unsupported_score": unsupported_score, "future_final": future}


def summarize_archive(fixtures: pd.DataFrame, league_id: int, as_of: date) -> dict[str, Any]:
    """Misura indipendentemente l'archivio; non garantisce che i finali siano corretti."""
    required = {"league_id", "status", "utc_kickoff"}
    if not required.issubset(fixtures.columns):
        raise ValueError("archivio fixture privo delle colonne necessarie")
    rows = fixtures[(fixtures.league_id == league_id) & (fixtures.status == "finished")]
    dates = pd.to_datetime(rows.utc_kickoff, utc=True, errors="coerce").dt.date
    dates = dates[dates.notna() & (dates <= as_of)]
    return {"finals": len(dates), "latest_final_utc": max(dates).isoformat() if len(dates) else None}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--data", type=Path, default=Path("data/processed"))
    parser.add_argument("--as-of", type=date.fromisoformat, required=True,
                        help="Data di riferimento, YYYY-MM-DD")
    args = parser.parse_args()
    try:
        fixtures = pd.read_parquet(args.data / "fixtures.parquet")
        ids = {lg.key: lg.fotmob_id for lg in leagues()}
        result = {}
        for filename, league in FILES.items():
            payload = json.loads((args.input_dir / f"{filename}.json").read_text(encoding="utf-8"))
            result[league] = {
                "openfootball": summarize_openfootball(payload, args.as_of),
                "archivio": summarize_archive(fixtures, ids[league], args.as_of),
            }
    except (OSError, TypeError, ValueError, KeyError) as exc:
        print(f"Audit non completato: {exc}")
        return 1
    print(json.dumps({"as_of": args.as_of.isoformat(), "leagues": result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
