"""Prova in sola lettura: corrispondenze candidate SportScore con l'archivio.

Non salva o stampa dati del provider; non modifica lo store né autorizza una
pubblicazione. Le corrispondenze per nome sono solo ipotesi da verificare.
"""
from __future__ import annotations

import argparse
import json
import time
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError

import pandas as pd

from fda.config import leagues, season
from fda.teams import canonical, soft_key
from scripts.audit_sportscore import LEAGUES, fetch, inspect_response

# Alias locali al prototipo: non cambiano il mapping dei modelli di produzione.
# I nomi sono stati confrontati con l'archivio per le stesse leghe.
CANDIDATE_ALIASES = {
    47: {"brighton hove albion": "Brighton & Hove Albion"},
    87: {"ca osasuna": "Osasuna", "rcd espanyol de barcelona": "Espanyol"},
    53: {"rc strasbourg alsace": "Strasbourg", "havre athletic club": "Le Havre",
         "stade brestois 29": "Brest"},
    54: {"sv 07 elversberg": "SV Elversberg", "sv werder bremen": "Werder Bremen"},
    57: {"excelsior sbv": "Excelsior", "sc cambuur leeuwarden": "Cambuur",
         "fc twente enschede": "FC Twente"},
    61: {"nacional da madeira": "Nacional", "sporting braga": "SC Braga",
         "cf estrela amadora sad": "Estrela da Amadora", "viseu": "Académico Viseu"},
}


class Reconciler:
    def __init__(self, stored: pd.DataFrame, league_id: int, current_season: str):
        required = {"league_id", "season", "match_id", "home_name", "away_name", "utc_kickoff",
                    "status", "home_goals", "away_goals"}
        if not required.issubset(stored.columns):
            raise ValueError("colonne archivio mancanti")
        relevant = stored[(stored.league_id == league_id) & (stored.season == current_season)]
        if relevant.empty or relevant.match_id.isna().any() or relevant.match_id.duplicated().any():
            raise ValueError("archivio assente o ID duplicati")
        self.league_id = league_id
        self.pairs = defaultdict(list)
        for row in relevant.itertuples(index=False):
            if not all(isinstance(x, str) and x.strip() for x in (row.home_name, row.away_name)):
                raise ValueError("nome squadra assente nell'archivio")
            self.pairs[self.key(row.home_name, row.away_name)].append(row)
        self.provider_ids = set()
        self.archive_ids = set()

    def key(self, home: str, away: str) -> tuple[str, str]:
        aliases = CANDIDATE_ALIASES.get(self.league_id, {})
        def normalize(name: str) -> str:
            return soft_key(canonical(aliases.get(name.strip().casefold(), name)))
        return normalize(home), normalize(away)

    def inspect(self, payload: object, day: date, slug: str) -> Counter:
        counts, provider_ids = inspect_response(payload, day, slug)
        invalid = ("limit_reached", "invalid_rows", "wrong_competition", "invalid_teams",
                   "wrong_utc_day", "invalid_time", "missing_id")
        if any(counts[key] for key in invalid) or len(provider_ids) != len(set(provider_ids)):
            raise ValueError("risposta non valida o potenzialmente troncata")
        if self.provider_ids.intersection(provider_ids):
            raise ValueError("ID provider duplicati nella finestra")
        self.provider_ids.update(provider_ids)
        result: Counter = Counter()
        for row in payload["matches"]:
            status = row["status"]
            result[f"fonte_{status if status in ('upcoming', 'finished', 'live') else 'altro'}"] += 1
            pair = self.key(row["home"], row["away"])
            candidates = self.pairs.get(pair, [])
            if not candidates:
                result["coppia_non_trovata"] += 1
                continue
            if len(candidates) != 1:
                result["coppia_ambigua"] += 1
                continue
            old = candidates[0]
            if old.match_id in self.archive_ids:
                raise ValueError("più gare fonte per la stessa coppia in archivio")
            self.archive_ids.add(old.match_id)
            kickoff = pd.Timestamp(row["time"]).tz_convert("UTC")
            old_time = pd.to_datetime(old.utc_kickoff, utc=True, errors="coerce")
            if pd.isna(old_time):
                result["orario_archivio_assente"] += 1
            elif kickoff != old_time:
                result["orario_diverso"] += 1
                if abs(kickoff - old_time) > pd.Timedelta(days=30):
                    result["differenza_oltre_30_giorni"] += 1
            result["coppia_candidata"] += 1
            if status == "finished":
                home = score(row.get("home_score"))
                away = score(row.get("away_score"))
                if home is None or away is None:
                    result["risultato_non_valido"] += 1
                elif old.status == "finished":
                    if pd.isna(old.home_goals) or pd.isna(old.away_goals):
                        result["risultato_archivio_assente"] += 1
                    elif old.home_goals == home and old.away_goals == away:
                        result["risultato_concorda_archivio"] += 1
                    else:
                        result["risultato_conflitto"] += 1
                else:
                    result["risultato_nuovo_candidato"] += 1
            elif status == "upcoming" and old.status == "finished":
                result["stato_conflitto"] += 1
        return result


def score(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        n = value
    elif isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 2:
        n = int(value)
    else:
        return None
    return n if 0 <= n <= 99 else None


def run(stored: pd.DataFrame, start: date, days: int, delay: float = 1.0) -> tuple[dict, bool]:
    if not 1 <= days <= 14 or delay < 1:
        raise ValueError("usare 1–14 giorni e almeno 1 secondo fra richieste")
    configured = {lg.name: lg for lg in leagues()}
    if configured.keys() != LEAGUES.keys():
        raise ValueError("mapping competizioni non corrisponde alla configurazione")
    report = {"start_utc": start.isoformat(), "days": days,
              "observed_at_utc": datetime.now(UTC).isoformat(), "leagues": {}, "stopped_on_block": False}
    failed = False
    first = True
    for name, slug in LEAGUES.items():
        totals: Counter = Counter()
        errors = []
        attempted = 0
        try:
            reconcile = Reconciler(stored, configured[name].fotmob_id, season())
        except ValueError:
            report["leagues"][name] = {"days_ok": 0, "totals": {}, "errors": ["archivio_non_valido"]}
            failed = True
            continue
        for offset in range(days):
            if report["stopped_on_block"]:
                break
            if not first:
                time.sleep(delay)
            first = False
            day = start + timedelta(days=offset)
            attempted += 1
            try:
                totals.update(reconcile.inspect(fetch(day, slug), day, slug))
            except HTTPError as exc:
                errors.append(f"HTTP {exc.code} ({day.isoformat()})")
                report["stopped_on_block"] = True
            except (URLError, OSError, ValueError, TypeError, KeyError) as exc:
                errors.append(f"{type(exc).__name__} ({day.isoformat()})")
                # Non continuare su fonte irraggiungibile o risposta non affidabile.
                report["stopped_on_block"] = True
        if errors or attempted != days:
            failed = True
        report["leagues"][name] = {"days_ok": attempted - len(errors),
                                    "totals": dict(totals), "errors": errors}
    return report, failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, default=datetime.now(UTC).date() - timedelta(days=7))
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--fixtures", type=Path, default=Path("data/processed/fixtures.parquet"))
    args = parser.parse_args()
    report, failed = run(pd.read_parquet(args.fixtures), args.start, args.days)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
