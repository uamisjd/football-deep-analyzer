"""Audit offline delle gare per data OpenFootball rispetto alle fixture archiviate.

I candidati NON dimostrano identità, orario, stato o correttezza. Non fa rete,
non modifica archivi e non pubblica nulla. Le date OpenFootball non dichiarano
necessariamente il fuso; il confronto con la data UTC dell'archivio è indicativo.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import UTC, date, time, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from fda.config import leagues
from fda.teams import canonical
from scripts.audit_openfootball import FILES


def _date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _name(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    name = canonical(value).strip().casefold()
    return name or None


def _clock(value: Any) -> bool:
    # L'orario valido è solo un'indicazione: non si presume che sia UTC o corretto.
    if not isinstance(value, str):
        return False
    try:
        parsed = time.fromisoformat(value)
    except ValueError:
        return False
    return parsed.tzinfo is None and len(value) in (5, 8)


def summarize(payload: Any, fixtures: pd.DataFrame, league_id: int,
              start: date, days: int) -> dict[str, int]:
    """Conta candidati univoci per data e nomi, senza risolvere differenze di fuso."""
    if days < 1:
        raise ValueError("giorni deve essere positivo")
    if not isinstance(payload, dict) or not isinstance(payload.get("matches"), list):
        raise TypeError("payload privo della lista matches")
    columns = {"league_id", "utc_kickoff", "home_name", "away_name"}
    if not columns.issubset(fixtures.columns):
        raise ValueError("archivio fixture privo delle colonne necessarie")
    end = start + timedelta(days=days)
    source: Counter[tuple[date, str, str]] = Counter()
    archive: Counter[tuple[date, str, str]] = Counter()
    counts: Counter[str] = Counter()
    for item in payload["matches"]:
        if not isinstance(item, dict):
            counts["invalid_rows"] += 1
            continue
        day = _date(item.get("date"))
        if day is None:
            counts["invalid_dates"] += 1
            continue
        if not start <= day < end:
            continue
        counts["source_rows_in_window"] += 1
        if not _clock(item.get("time")):
            counts["source_missing_or_invalid_time"] += 1
        if item.get("score") is not None:
            counts["source_with_score_field"] += 1
        home, away = _name(item.get("team1")), _name(item.get("team2"))
        if home is None or away is None or home == away:
            counts["source_invalid_teams"] += 1
            continue
        source[(day, home, away)] += 1
    for row in fixtures[fixtures.league_id == league_id].itertuples(index=False):
        try:
            stamp = pd.Timestamp(row.utc_kickoff)
            if pd.isna(stamp) or stamp.tzinfo is None or stamp.utcoffset() is None:
                counts["archive_invalid_or_naive_time"] += 1
                continue
            day = stamp.tz_convert(UTC).date()
        except (ValueError, TypeError, OverflowError):
            counts["archive_invalid_or_naive_time"] += 1
            continue
        if not start <= day < end:
            continue
        counts["archive_rows_in_window"] += 1
        home, away = _name(row.home_name), _name(row.away_name)
        if home is None or away is None or home == away:
            counts["archive_invalid_teams"] += 1
            continue
        archive[(day, home, away)] += 1
    for key, n in source.items():
        if n != 1 or archive[key] > 1:
            counts["ambiguous_source_rows"] += n
        elif archive[key] == 1:
            counts["unique_date_team_candidates"] += 1
        else:
            counts["source_without_candidate"] += 1
    # All fields present even for zero; no claim that unmatched rows are errors.
    fields = ("source_rows_in_window", "source_missing_or_invalid_time", "source_with_score_field",
              "source_invalid_teams", "archive_rows_in_window", "archive_invalid_teams",
              "unique_date_team_candidates", "source_without_candidate", "ambiguous_source_rows",
              "invalid_rows", "invalid_dates", "archive_invalid_or_naive_time")
    return {field: counts[field] for field in fields}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, required=True)
    parser.add_argument("--data", type=Path, default=Path("data/processed"))
    parser.add_argument("--start", type=date.fromisoformat, required=True)
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()
    try:
        fixtures = pd.read_parquet(args.data / "fixtures.parquet")
        ids = {lg.key: lg.fotmob_id for lg in leagues()}
        results = {}
        for filename, league in FILES.items():
            payload = json.loads((args.input_dir / f"{filename}.json").read_text(encoding="utf-8"))
            results[league] = summarize(payload, fixtures, ids[league], args.start, args.days)
    except (OSError, TypeError, ValueError, KeyError, OverflowError) as exc:
        print(f"Audit non completato: {exc}")
        return 1
    print(json.dumps({"start": args.start.isoformat(), "days": args.days,
                      "data_limitation": "date sorgente confrontate con date UTC archivio; non identità verificate",
                      "leagues": results}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
