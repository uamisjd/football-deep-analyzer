"""Esamina un JSON OpenLigaDB già disponibile, senza rete o scritture.

Solo candidati per un confronto indipendente, mai input del modello o del sito.
`matchIsFinished=false` non distingue gara futura, live o rinviata. La presenza
in API, un ID o il confronto di nomi non certificano identità, completezza o orari.
Dati OpenLigaDB: ODbL 1.0 (https://www.openligadb.de/lizenz).
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Observation:
    match_id: int
    home_id: int
    away_id: int
    home: str
    away: str
    kickoff: datetime
    # False dell'API NON significa necessariamente gara in programma.
    state: str
    score: tuple[int, int] | None


def _positive_int(value: Any) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError("id_non_valido")
    return value


def _timestamp(value: Any) -> datetime:
    if not isinstance(value, str):
        raise TypeError("data_non_valida")
    try:
        dt = datetime.fromisoformat(value)
        if dt.utcoffset() is None:
            raise ValueError
        return dt.astimezone(UTC)
    except (ValueError, OverflowError) as exc:
        raise ValueError("data_non_valida") from exc


def _team(value: Any) -> tuple[int, str]:
    if not isinstance(value, dict):
        raise TypeError("squadra_non_valida")
    ident, name = _positive_int(value.get("teamId")), value.get("teamName")
    if not isinstance(name, str) or not name.strip() or len(name) > 200:
        raise ValueError("squadra_non_valida")
    return ident, name.strip()


def _final_score(results: Any) -> tuple[int, int]:
    if not isinstance(results, list):
        raise TypeError("punteggio_non_verificabile")
    # L'API può mettere il primo tempo per primo. Accettare solo il tipo 2
    # (risultato al 90°), mai l'ultimo elemento o un punteggio parziale.
    candidates = [r for r in results if isinstance(r, dict) and type(r.get("resultTypeID")) is int and r["resultTypeID"] == 2]
    if len(candidates) != 1:
        raise ValueError("punteggio_non_verificabile")
    result = candidates[0]
    if result.get("resultTypeKind") not in (None, "After90Minutes"):
        raise ValueError("punteggio_non_verificabile")
    home, away = result.get("pointsTeam1"), result.get("pointsTeam2")
    if type(home) is not int or type(away) is not int or not (0 <= home <= 99 and 0 <= away <= 99):
        raise ValueError("punteggio_non_verificabile")
    return home, away


def inspect(payload: object, shortcut: str, season: int, asof: datetime,
            *, cutoff: datetime | None = None) -> list[Observation]:
    """asof è l'istante di lettura dichiarato, non una fotografia storica.

    Con cutoff opzionale, rifiuta dati dichiarati osservati dopo la scadenza.
    Né l'istante fornito dal chiamante né la cronologia della fonte sono certificati.
    """
    if (not isinstance(payload, list) or not payload or len(payload) > 1000 or
            not isinstance(shortcut, str) or not shortcut.strip() or type(season) is not int):
        raise ValueError("busta_non_valida")
    now = _timestamp(asof.isoformat()) if isinstance(asof, datetime) else _timestamp(asof)
    if cutoff is not None:
        limit = _timestamp(cutoff.isoformat()) if isinstance(cutoff, datetime) else _timestamp(cutoff)
        if now > limit:
            raise ValueError("osservazione_successiva_al_cutoff")
    result = []
    ids: set[int] = set()
    pairs: set[tuple[int, int]] = set()
    names: dict[int, str] = {}
    name_ids: dict[str, int] = {}
    for row in payload:
        if (not isinstance(row, dict) or not isinstance(row.get("leagueShortcut"), str) or
                row["leagueShortcut"].casefold() != shortcut.casefold()):
            raise ValueError("lega_non_valida")
        if type(row.get("leagueSeason")) is not int or row["leagueSeason"] != season:
            raise ValueError("stagione_non_valida")
        ident = _positive_int(row.get("matchID"))
        home_id, home = _team(row.get("team1"))
        away_id, away = _team(row.get("team2"))
        if home_id == away_id or home.casefold() == away.casefold():
            raise ValueError("squadre_coincidenti")
        if ident in ids or (home_id, away_id) in pairs:
            raise ValueError("gara_duplicata_o_ambigua")
        for team_id, name in ((home_id, home), (away_id, away)):
            if team_id in names and names[team_id].casefold() != name.casefold():
                raise ValueError("nome_squadra_incoerente")
            if name.casefold() in name_ids and name_ids[name.casefold()] != team_id:
                raise ValueError("id_squadra_incoerente")
            names[team_id] = name
            name_ids[name.casefold()] = team_id
        ids.add(ident)
        pairs.add((home_id, away_id))
        kickoff = _timestamp(row.get("matchDateTimeUTC"))
        # Il timestamp dell'ultimo aggiornamento può essere privo di fuso. Non
        # lo usiamo come prova di freschezza: solo un'incompatibilità certa,
        # anche considerando fino a 14 ore di offset, blocca il campione.
        last_update = row.get("lastUpdateDateTime")
        if last_update is not None:
            if not isinstance(last_update, str):
                raise ValueError("aggiornamento_non_valido")
            try:
                updated = datetime.fromisoformat(last_update)
                if updated.utcoffset() is None:
                    earliest = updated.replace(tzinfo=UTC) - timedelta(hours=14)
                else:
                    earliest = updated.astimezone(UTC)
            except (ValueError, OverflowError) as exc:
                raise ValueError("aggiornamento_non_valido") from exc
            if earliest > now:
                raise ValueError("aggiornamento_successivo_all_osservazione")
        finished = row.get("matchIsFinished")
        if type(finished) is not bool:
            raise ValueError("stato_non_valido")
        if finished:
            if kickoff > now - timedelta(minutes=90):
                raise ValueError("finale_non_verificabile")
            state, score = "finale_candidato", _final_score(row.get("matchResults"))
        else:
            state, score = "non_conclusa_non_verificata", None
        result.append(Observation(ident, home_id, away_id, home, away, kickoff, state, score))
    return result


@dataclass(frozen=True)
class Reference:
    # Identificativi nella seconda fonte, non ID OpenLigaDB e non nomi fuzzy.
    home_id: str
    away_id: str
    kickoff: datetime | None
    score: tuple[int, int] | None


def compare(observations: list[Observation], reference: list[Reference],
            team_map: dict[int, str]) -> Counter:
    """Confronta solo coppie con mappatura esplicita, senza decidere la verità.

    I nomi e gli ID delle fonti non sono intercambiabili. Il chiamante deve
    verificare la mappatura; un accordo non certifica né copertura né identità.
    """
    if not observations or not reference or not isinstance(team_map, dict):
        raise ValueError("confronto_non_valido")
    if (any(type(key) is not int or key <= 0 or not isinstance(value, str) or
            not value.strip() or value != value.strip() for key, value in team_map.items()) or
            len(set(team_map.values())) != len(team_map)):
        raise ValueError("mappatura_non_valida")
    refs: dict[tuple[str, str], Reference] = {}
    for item in reference:
        if (not isinstance(item, Reference) or not isinstance(item.home_id, str) or
                not isinstance(item.away_id, str) or not item.home_id.strip() or
                not item.away_id.strip() or item.home_id != item.home_id.strip() or
                item.away_id != item.away_id.strip() or item.home_id == item.away_id):
            raise ValueError("riferimento_non_valido")
        if item.kickoff is not None and (not isinstance(item.kickoff, datetime) or item.kickoff.utcoffset() is None):
            raise ValueError("riferimento_non_valido")
        if item.score is not None and (not isinstance(item.score, tuple) or len(item.score) != 2 or
                any(type(v) is not int or not 0 <= v <= 99 for v in item.score)):
            raise ValueError("riferimento_non_valido")
        key = (item.home_id, item.away_id)
        if key in refs:
            raise ValueError("riferimento_ambiguo")
        refs[key] = item
    seen = set()
    seen_ids: set[int] = set()
    counts: Counter = Counter()
    for row in observations:
        if not isinstance(row, Observation):
            raise TypeError("osservazione_non_valida")
        _positive_int(row.match_id)
        _positive_int(row.home_id)
        _positive_int(row.away_id)
        if (row.match_id in seen_ids or row.home_id == row.away_id or
                not isinstance(row.kickoff, datetime) or row.kickoff.utcoffset() is None or
                row.state not in {"finale_candidato", "non_conclusa_non_verificata"} or
                (row.state == "finale_candidato") != (row.score is not None) or
                (row.score is not None and (not isinstance(row.score, tuple) or len(row.score) != 2 or
                    any(type(v) is not int or not 0 <= v <= 99 for v in row.score)))):
            raise ValueError("osservazione_non_valida")
        seen_ids.add(row.match_id)
        if row.home_id not in team_map or row.away_id not in team_map:
            counts["mappatura_mancante"] += 1
            continue
        key = (team_map[row.home_id], team_map[row.away_id])
        if key in seen:
            raise ValueError("osservazione_ambigua")
        seen.add(key)
        other = refs.get(key)
        if other is None:
            counts["solo_openligadb"] += 1
            continue
        counts["coppie_candidate"] += 1
        if other.kickoff is None:
            counts["orario_non_confrontato"] += 1
        elif row.kickoff == other.kickoff.astimezone(UTC):
            counts["orario_concordante"] += 1
        else:
            counts["orario_diverso"] += 1
        if row.score is None or other.score is None:
            counts["risultato_non_confrontato"] += 1
        elif row.score == other.score:
            counts["risultato_concordante"] += 1
        else:
            counts["risultato_diverso"] += 1
    counts["solo_riferimento"] = len(refs.keys() - seen)
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("json_file", type=Path)
    parser.add_argument("--lega", required=True, help="sigla OpenLigaDB, ad esempio bl1")
    parser.add_argument("--stagione", type=int, required=True)
    parser.add_argument("--al", required=True, help="istante reale della lettura, ISO 8601 con fuso; non retrodatare")
    parser.add_argument("--prima-di", help="cutoff opzionale, ISO 8601 con fuso")
    args = parser.parse_args()
    try:
        if args.json_file.stat().st_size > 10_000_000:
            raise ValueError("file_troppo_grande")
        payload = json.loads(args.json_file.read_text(encoding="utf-8"))
        cutoff = _timestamp(args.prima_di) if args.prima_di is not None else None
        rows = inspect(payload, args.lega, args.stagione, _timestamp(args.al), cutoff=cutoff)
    except (OSError, ValueError, TypeError, AttributeError):
        print(json.dumps({"stato": "bloccato", "nota": "input non verificabile; nessun dato importato"}))
        return 1
    counts = Counter(row.state for row in rows)
    print(json.dumps({"stato": "solo_diagnostica", "righe": len(rows), "conteggi": dict(counts),
                      "nota": "nessuna identità o completezza certificata; nessun dato importato"},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
