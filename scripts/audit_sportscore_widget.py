"""Confronto offline mirato fra fixture SportScore e widget squadra.

Non scarica, non modifica archivi e non pubblica dati. Una concordanza dello
stesso provider non è un riscontro indipendente né una garanzia di completezza.
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,79}\Z")
MATCH_PATH = re.compile(r"/football/match/[^/]+/([a-zA-Z0-9_-]{1,64})/?\Z")
MATCH_ID = re.compile(r"[a-zA-Z0-9_-]{1,64}\Z")


def timestamp(value: Any) -> datetime:
    if not isinstance(value, str):
        raise TypeError("data_non_valida")
    try:
        out = datetime.fromisoformat(value)
        if out.utcoffset() is None:
            raise ValueError
        return out.astimezone(UTC)
    except (ValueError, OverflowError) as exc:
        raise ValueError("data_non_valida") from exc


@dataclass(frozen=True)
class ExpectedMatch:
    match_id: str
    competition_slug: str
    home_slug: str
    away_slug: str
    kickoff: str


def check_team_fixture(payload: object, requested_team: str, expected: ExpectedMatch,
                       observed_at: datetime) -> str:
    """Ritorna 'coincidente' solo per una gara presente e senza conflitti.

    Gli slug attesi vanno identificati a monte: non vengono cercati per
    approssimazione. L'orario di lettura dichiarato non prova la provenienza
    della risposta; `updated` non certifica freschezza dei dati upstream.
    """
    if (not isinstance(expected, ExpectedMatch) or not isinstance(expected.match_id, str)
            or not MATCH_ID.fullmatch(expected.match_id)
            or any(not isinstance(s, str) or not SLUG.fullmatch(s) for s in
                   (requested_team, expected.competition_slug, expected.home_slug, expected.away_slug))
            or expected.home_slug == expected.away_slug
            or requested_team not in (expected.home_slug, expected.away_slug)):
        raise ValueError("riferimento_non_valido")
    kickoff = timestamp(expected.kickoff)
    if not isinstance(observed_at, datetime) or observed_at.utcoffset() is None:
        raise ValueError("osservazione_non_valida")
    now = observed_at.astimezone(UTC)
    if not isinstance(payload, dict) or payload.get("sport") != "football":
        raise ValueError("busta_non_valida")
    team, matches, count = payload.get("team"), payload.get("matches"), payload.get("count")
    if not isinstance(team, dict) or team.get("slug") != requested_team:
        raise ValueError("squadra_diversa")
    if (not isinstance(matches, list) or len(matches) > 200 or type(count) is not int
            or count != len(matches)):
        raise ValueError("lista_non_verificabile")
    updated = payload.get("updated")
    if updated is not None and timestamp(updated) > now:
        raise ValueError("aggiornamento_successivo_all_osservazione")
    candidates = []
    for row in matches:
        if not isinstance(row, dict):
            raise TypeError("lista_non_verificabile")
        url = row.get("url")
        if not isinstance(url, str) or not (found := MATCH_PATH.fullmatch(url)):
            raise ValueError("lista_non_verificabile")
        if found.group(1) == expected.match_id:
            candidates.append(row)
    if not candidates:
        return "non_trovata"
    if len(candidates) != 1:
        raise ValueError("gara_duplicata")
    row = candidates[0]
    if (row.get("competition_slug") != expected.competition_slug
            or row.get("home_slug") != expected.home_slug
            or row.get("away_slug") != expected.away_slug
            or timestamp(row.get("time")) != kickoff):
        raise ValueError("identita_o_orario_diverso")
    status, detail = row.get("status"), row.get("status_text")
    if (status != "upcoming" or not isinstance(detail, str)
            or detail.strip().casefold() not in {"not started", "scheduled"}):
        raise ValueError("stato_non_verificabile")
    if kickoff <= now:
        raise ValueError("gara_non_futura")
    return "coincidente_stessa_fonte"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("json_file", type=Path, help="Risposta team già acquisita; mai scaricata qui")
    parser.add_argument("--squadra", required=True, help="Slug esatto verificato separatamente")
    parser.add_argument("--id", required=True, help="ID gara esplicito")
    parser.add_argument("--lega", required=True, help="Slug della competizione")
    parser.add_argument("--casa", required=True, help="Slug esatto squadra in casa")
    parser.add_argument("--ospite", required=True, help="Slug esatto squadra ospite")
    parser.add_argument("--inizio", required=True, help="Calcio d'inizio ISO 8601 con fuso")
    parser.add_argument("--osservato", required=True, help="Istante reale di acquisizione ISO 8601 con fuso")
    args = parser.parse_args()
    try:
        if args.json_file.stat().st_size > 5_000_000:
            raise ValueError("file_troppo_grande")
        payload = json.loads(args.json_file.read_text(encoding="utf-8"))
        expected = ExpectedMatch(args.id, args.lega, args.casa, args.ospite, args.inizio)
        result = check_team_fixture(payload, args.squadra, expected, timestamp(args.osservato))
    except (OSError, ValueError, TypeError, OverflowError):
        print(json.dumps({"stato": "bloccato", "nota": "risposta o confronto non verificabile"}))
        return 1
    print(json.dumps({"stato": result, "nota": "solo confronto interno alla stessa fonte, non certificazione"}))
    return 0 if result == "coincidente_stessa_fonte" else 1


if __name__ == "__main__":
    raise SystemExit(main())
