"""Confronto offline, non pubblicante, di un calendario football-data.org con l'archivio.

Non effettua richieste e non scrive nei Parquet. Gli abbinamenti sono candidati da
verificare, non autorizzano l'aggiornamento dei dati o la sostituzione delle fonti.

Uso: python -m scripts.audit_calendario_alternativo --input FILE.json --data data/processed
Il JSON deve contenere la lista `matches` in formato API v4; il file è locale e non va
committato senza averne verificato i diritti. Lo script stampa solo conteggi.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from fda.config import leagues
from fda.teams import canonical

# Codici API v4; questi NON sono i codici di football-data.co.uk in leagues.yaml.
COMPETITIONS = {
    "SA": "ITA1", "PL": "ENG1", "PD": "ESP1", "BL1": "GER1",
    "FL1": "FRA1", "DED": "NED1", "PPL": "POR1",
}
STATUSES = {
    "SCHEDULED": "scheduled", "TIMED": "scheduled", "IN_PLAY": "live",
    "PAUSED": "live", "FINISHED": "finished", "POSTPONED": "postponed",
    "SUSPENDED": "suspended", "CANCELLED": "cancelled", "AWARDED": "awarded",
}


@dataclass(frozen=True)
class AlternativeMatch:
    provider_id: int
    league: str
    kickoff: datetime
    home: str
    away: str
    status: str
    home_goals: int | None
    away_goals: int | None


@dataclass(frozen=True)
class Candidate:
    provider_id: int
    archive_id: int | None
    result: str  # candidate | no_match | ambiguous | duplicate_provider_id


def _utc(value: Any) -> datetime:
    """Accetta esclusivamente timestamp con fuso: nessuna supposizione sul fuso locale."""
    if not isinstance(value, str):
        raise TypeError("data assente")
    try:
        value_dt = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("data non valida") from exc
    if value_dt.tzinfo is None or value_dt.utcoffset() is None:
        raise ValueError("data senza fuso")
    return value_dt.astimezone(UTC)


def _positive_id(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError("id non valido")
    return value


def _team_name(value: Any) -> str:
    if not isinstance(value, dict):
        raise TypeError("squadra non valida")
    name = value.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("nome squadra assente")
    return name.strip()


def parse_matches(payload: Any) -> tuple[list[AlternativeMatch], Counter[str]]:
    """Legge solo la forma esplicita e restituisce conteggi delle righe non utilizzabili."""
    if not isinstance(payload, dict) or not isinstance(payload.get("matches"), list):
        raise TypeError("payload privo della lista matches")
    matches: list[AlternativeMatch] = []
    rejected: Counter[str] = Counter()
    for item in payload["matches"]:
        if not isinstance(item, dict):
            rejected["riga_non_valida"] += 1
            continue
        competition = item.get("competition")
        code = competition.get("code") if isinstance(competition, dict) else None
        if not isinstance(code, str) or code not in COMPETITIONS:
            rejected["competizione_non_supportata"] += 1
            continue
        try:
            provider_id = _positive_id(item.get("id"))
            kickoff = _utc(item.get("utcDate"))
            home, away = _team_name(item.get("homeTeam")), _team_name(item.get("awayTeam"))
        except (TypeError, ValueError):
            rejected["campi_non_validi"] += 1
            continue
        raw_status = item.get("status")
        status = STATUSES.get(raw_status, "unknown") if isinstance(raw_status, str) else "unknown"
        score = item.get("score")
        full_time = score.get("fullTime") if isinstance(score, dict) else None
        home_goals = full_time.get("home") if isinstance(full_time, dict) else None
        away_goals = full_time.get("away") if isinstance(full_time, dict) else None
        # Solo il risultato finale esplicito con due interi non negativi. Per tutti gli
        # altri stati o campi malformati, non pubblicare un punteggio né inventare zeri.
        if (status != "finished" or type(home_goals) is not int or type(away_goals) is not int
                or home_goals < 0 or away_goals < 0):
            home_goals = away_goals = None
        matches.append(AlternativeMatch(provider_id, COMPETITIONS[code], kickoff,
                                        home, away, status, home_goals, away_goals))
    return matches, rejected


def _key(league: str, kickoff: datetime, home: str, away: str) -> tuple[str, datetime, str, str]:
    # L'ordine casa/trasferta è significativo. Canonical usa alias già esistenti;
    # gli abbinamenti restano candidati, non sono identificazioni verificate.
    return league, kickoff, canonical(home).casefold(), canonical(away).casefold()


def compare(matches: list[AlternativeMatch], fixtures: pd.DataFrame) -> list[Candidate]:
    """Candidati con lega, data UTC e nomi esatti; scarta collisioni in entrambi i sensi."""
    required = {"match_id", "league_id", "utc_kickoff", "home_name", "away_name"}
    if not required.issubset(fixtures.columns):
        raise ValueError("archivio fixture privo delle colonne necessarie")
    league_by_id = {lg.fotmob_id: lg.key for lg in leagues()}
    index: dict[tuple[str, datetime, str, str], set[int]] = defaultdict(set)
    archive_keys: dict[int, set[tuple[str, datetime, str, str]]] = defaultdict(set)
    for row in fixtures.itertuples(index=False):
        try:
            archive_id = _positive_id(int(row.match_id))
            league = league_by_id[int(row.league_id)]
            kickoff = pd.Timestamp(row.utc_kickoff)
            if pd.isna(kickoff) or kickoff.tzinfo is None:
                continue
            home, away = row.home_name, row.away_name
            if not isinstance(home, str) or not home.strip() or not isinstance(away, str) or not away.strip():
                continue
            key = _key(league, kickoff.to_pydatetime().astimezone(UTC), home, away)
            index[key].add(archive_id)
            archive_keys[archive_id].add(key)
        except (TypeError, ValueError, KeyError, OverflowError):
            continue

    id_counts = Counter(m.provider_id for m in matches)
    key_counts = Counter(_key(m.league, m.kickoff, m.home, m.away) for m in matches)
    out = []
    for m in matches:
        key = _key(m.league, m.kickoff, m.home, m.away)
        possible = index.get(key, set())
        if id_counts[m.provider_id] > 1:
            out.append(Candidate(m.provider_id, None, "duplicate_provider_id"))
        elif (len(possible) > 1 or key_counts[key] > 1
              or any(len(archive_keys[aid]) > 1 for aid in possible)):
            out.append(Candidate(m.provider_id, None, "ambiguous"))
        elif not possible:
            out.append(Candidate(m.provider_id, None, "no_match"))
        else:
            out.append(Candidate(m.provider_id, next(iter(possible)), "candidate"))
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--data", type=Path, default=Path("data/processed"))
    args = parser.parse_args()
    try:
        payload = json.loads(args.input.read_text(encoding="utf-8"))
        matches, rejected = parse_matches(payload)
        fixtures = pd.read_parquet(args.data / "fixtures.parquet")
        candidates = compare(matches, fixtures)
    except (OSError, TypeError, ValueError) as exc:
        print(f"Confronto non eseguito: {exc}")
        return 1
    print(f"Righe valide: {len(matches)} · scartate: {sum(rejected.values())}")
    for reason, count in sorted(rejected.items()):
        print(f"  {reason}: {count}")
    for result, count in sorted(Counter(c.result for c in candidates).items()):
        print(f"  {result}: {count}")
    print("Candidati da verificare manualmente; nessun dato è stato modificato o pubblicato.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
