"""Esperimento pre-gara Serie A in memoria, mai un'integrazione di produzione.

Confronta fonti per candidati, costruisce due fit e riporta solo diagnostica.
Non salva né stampa risposte, risultati delle gare o probabilità. Un match per
nomi/orario NON è identità certificata e una fonte sola non verifica il risultato.
"""
from __future__ import annotations

import json
import math
import time
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.error import HTTPError, URLError

import pandas as pd

from fda.config import league, season
from fda.models.calibration import from_store
from fda.models.predict import predict_matches, xi_for_league
from fda.store import Store
from fda.teams import canonical
from scripts.audit_sportscore import fetch, inspect_response
from scripts.riconcilia_sportscore import CANDIDATE_ALIASES, score

KEY = "ITA1"
SLUGS = {"ITA1": "italian-serie-a", "ENG1": "english-premier-league", "ESP1": "spanish-la-liga",
         "GER1": "bundesliga", "FRA1": "french-ligue-1", "NED1": "netherlands-eredivisie",
         "POR1": "portuguese-primeria-liga"}
SLUG = SLUGS[KEY]
MAX_DAYS = 14


class Unsafe(ValueError):
    """Un motivo tecnico sicuro da riportare, mai dati grezzi."""


def aware(value: Any) -> pd.Timestamp:
    try:
        stamp = pd.Timestamp(value)
        if pd.isna(stamp) or stamp.tzinfo is None:
            raise ValueError
        return stamp.tz_convert("UTC")
    except (TypeError, ValueError, OverflowError) as exc:
        raise Unsafe("data_non_verificabile") from exc


def integer(value: Any) -> int:
    if isinstance(value, bool):
        raise Unsafe("id_non_valido")
    try:
        n = int(value)
        if n <= 0 or n != value:
            raise ValueError
        return n
    except (TypeError, ValueError, OverflowError) as exc:
        raise Unsafe("id_non_valido") from exc


def archive_score(value: Any) -> int | None:
    """Parquet delle fixture usa float per i gol, a differenza della fonte."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
        if not math.isfinite(number) or not number.is_integer() or not 0 <= number <= 99:
            return None
        return int(number)
    except (TypeError, ValueError, OverflowError):
        return None


def key(name: Any) -> str:
    if not isinstance(name, str) or not name.strip():
        raise Unsafe("squadra_non_valida")
    return canonical(name).casefold()


def prepare_archive(fixtures: pd.DataFrame, hist: pd.DataFrame, asof: datetime,
                    league_key: str = KEY) -> tuple[pd.DataFrame, pd.DataFrame, dict, dict]:
    """Rifiuta ambiguità prima di interrogare qualunque fonte esterna."""
    now = aware(asof)
    if league_key not in SLUGS:
        raise Unsafe("lega_non_supportata")
    lg = league(league_key)
    fcols = {"league_id", "season", "match_id", "home_id", "away_id", "home_name", "away_name",
             "utc_kickoff", "status", "home_goals", "away_goals"}
    hcols = {"league_key", "season", "date", "home", "away", "home_goals", "away_goals"}
    if not fcols.issubset(fixtures.columns) or not hcols.issubset(hist.columns):
        raise Unsafe("colonne_mancanti")
    fx = fixtures[(fixtures.league_id == lg.fotmob_id) & (fixtures.season == season())].copy()
    yr = int(season().split('/')[0])
    prior_seasons = [f"{year}/{year + 1}" for year in range(yr - 3, yr)]
    history = hist[(hist.league_key == league_key) & hist.season.isin([*prior_seasons, season()])][list(hcols)].copy()
    if fx.empty or history.empty or fx.match_id.isna().any() or fx.match_id.duplicated().any():
        raise Unsafe("archivio_mancante_o_duplicato")
    teams: dict[str, set[int]] = defaultdict(set)
    pairs: dict[tuple[str, str], list] = defaultdict(list)
    for r in fx.itertuples(index=False):
        integer(r.match_id)
        a, b = key(r.home_name), key(r.away_name)
        h, v = integer(r.home_id), integer(r.away_id)
        aware(r.utc_kickoff)
        if a == b or h == v:
            raise Unsafe("squadre_coincidenti")
        teams[a].add(h)
        teams[b].add(v)
        pairs[(a, b)].append(r)
    ids = [next(iter(v)) for v in teams.values() if len(v) == 1]
    if (any(len(v) != 1 for v in teams.values()) or len(set(ids)) != len(ids)
            or any(len(v) != 1 for v in pairs.values())):
        raise Unsafe("squadra_o_coppia_ambigua")
    # Campionato regolare a girone doppio. Non certifica che i dati siano corretti.
    if len(teams) != lg.teams or len(pairs) != lg.teams * (lg.teams - 1):
        raise Unsafe("calendario_stagione_incompleto")
    history["date"] = [aware(v) for v in history.date]
    if (history.date >= now).any():
        raise Unsafe("storico_futuro")
    for name in ("home", "away"):
        history[name] = history[name].map(lambda n: canonical(n) if key(n) else "")
    if history.duplicated(["season", "home", "away"]).any() or (history.home == history.away).any():
        raise Unsafe("storico_duplicato")
    for r in history.itertuples(index=False):
        try:
            year = int(str(r.season).split('/')[0])
            start = pd.Timestamp(year=year, month=7, day=1, tz="UTC")
            end = pd.Timestamp(year=year + 1, month=7, day=15, tz="UTC")
        except (ValueError, TypeError) as exc:
            raise Unsafe("stagione_non_valida") from exc
        if not start <= r.date < end:
            raise Unsafe("data_storica_fuori_stagione")
    for col in ("home_goals", "away_goals"):
        if not history[col].map(lambda v: archive_score(v) is not None).all():
            raise Unsafe("risultato_storico_non_valido")
    for prior in prior_seasons:
        rows = history[history.season == prior]
        members = set(rows.home) | set(rows.away)
        if len(members) != lg.teams or len(rows) != lg.teams * (lg.teams - 1):
            raise Unsafe("stagione_storica_incompleta")
    # Per la stagione corrente lo storico deve riflettere ESATTAMENTE i finali dell'archivio.
    recent = history[history.season == season()]
    current = {(key(r.home), key(r.away)): r for r in recent.itertuples(index=False)}
    finished = fx[fx.status.eq("finished")]
    if len(current) != len(finished):
        raise Unsafe("storico_stagione_incoerente")
    for r in finished.itertuples(index=False):
        h = current.get((key(r.home_name), key(r.away_name)))
        if (h is None or aware(h.date) != aware(r.utc_kickoff) or
            archive_score(r.home_goals) is None or archive_score(r.away_goals) is None or
            int(h.home_goals) != int(r.home_goals) or int(h.away_goals) != int(r.away_goals)):
            raise Unsafe("storico_stagione_incoerente")
    return fx, history, teams, pairs


def plan(fx: pd.DataFrame, hist: pd.DataFrame, asof: datetime) -> tuple[list[date], Any]:
    """Finestra con sovrapposizione e prima gara almeno sei ore nel futuro."""
    now = aware(asof)
    eligible = fx[(fx.status == "scheduled") & (pd.to_datetime(fx.utc_kickoff, utc=True) > now + pd.Timedelta(hours=6))]
    if eligible.empty:
        raise Unsafe("nessuna_gara_futura")
    target = eligible.sort_values("utc_kickoff").iloc[0]
    last = hist[hist.season == season()].date.max()
    if pd.isna(last):
        raise Unsafe("stagione_corrente_assente")
    start = aware(last).date() - timedelta(days=1)
    old_scheduled = fx[(fx.status == "scheduled") & (pd.to_datetime(fx.utc_kickoff, utc=True) < now)]
    if not old_scheduled.empty:
        start = min(start, min(aware(d).date() for d in old_scheduled.utc_kickoff) - timedelta(days=1))
    # Leggi ogni giorno trascorso più il giorno del target, senza interrogare
    # giorni futuri intermedi che non servono all'addestramento.
    past_days = (now.date() - start).days + 1
    if not 1 <= past_days <= MAX_DAYS:
        raise Unsafe("finestra_troppo_lunga")
    days = {start + timedelta(days=n) for n in range(past_days)}
    days.add(aware(target.utc_kickoff).date())
    if len(days) > MAX_DAYS:
        raise Unsafe("finestra_troppo_lunga")
    return sorted(days), target


def reconcile(fx: pd.DataFrame, hist: pd.DataFrame, pairs: dict, payloads: dict[date, Any],
              target: Any, asof: datetime, league_key: str = KEY) -> tuple[pd.DataFrame, Counter]:
    """Osservazioni candidate per il solo esperimento, non risultati certificati."""
    now = aware(asof)
    if league_key not in SLUGS:
        raise Unsafe("lega_non_supportata")
    slug = SLUGS[league_key]
    aliases = CANDIDATE_ALIASES.get(league(league_key).fotmob_id, {})
    days = sorted(payloads)
    if not days or len(days) > MAX_DAYS:
        raise Unsafe("giorni_mancanti")
    expected_days, expected_target = plan(fx, hist, asof)
    if days != expected_days:
        raise Unsafe("giorni_mancanti")
    if integer(target.match_id) != integer(expected_target.match_id):
        raise Unsafe("finestra_o_target_diversi")
    wanted = {
        integer(r.match_id) for r in fx.itertuples(index=False)
        if aware(r.utc_kickoff).date() in payloads and
        (aware(r.utc_kickoff) < now or integer(r.match_id) == integer(target.match_id))
    }
    seen_provider: set[str] = set()
    seen_archive: set[int] = set()
    new_rows = []
    counts: Counter = Counter()
    target_id = integer(target.match_id)
    for day in days:
        payload = payloads[day]
        try:
            checks, provider_ids = inspect_response(payload, day, slug)
        except (ValueError, TypeError, KeyError) as exc:
            raise Unsafe("risposta_non_valida") from exc
        invalid = ("limit_reached", "invalid_rows", "wrong_competition", "invalid_teams",
                   "wrong_utc_day", "invalid_time", "missing_id", "other_status")
        if any(checks[k] for k in invalid) or len(set(provider_ids)) != len(provider_ids):
            raise Unsafe("risposta_non_valida")
        for item, pid in zip(payload["matches"], provider_ids):
            if pid in seen_provider:
                raise Unsafe("id_fonte_duplicato")
            seen_provider.add(pid)
            def source_key(name: str) -> str:
                return key(aliases.get(name.strip().casefold(), name))
            possibilities = pairs.get((source_key(item["home"]), source_key(item["away"])), [])
            if len(possibilities) != 1:
                raise Unsafe("coppia_fonte_non_riconosciuta")
            old = possibilities[0]
            mid = integer(old.match_id)
            if mid in seen_archive:
                raise Unsafe("gara_archivio_duplicata")
            seen_archive.add(mid)
            kick = aware(item["time"])
            if kick != aware(old.utc_kickoff):
                raise Unsafe("orario_in_conflitto")
            status = item["status"]
            detail = item.get("status_text")
            # Il solo status "upcoming" non distingue una gara in programma
            # da una rinviata/sospesa. Non convertirla in una previsione valida.
            if isinstance(detail, str) and any(word in detail.casefold() for word in (
                "postpon", "delay", "cancel", "suspend", "abandon"
            )):
                raise Unsafe("gara_rinviata_o_sospesa")
            if old.status not in ("scheduled", "finished"):
                raise Unsafe("stato_archivio_non_valido")
            if status == "finished":
                h, a = score(item.get("home_score")), score(item.get("away_score"))
                if h is None or a is None or kick > now - pd.Timedelta(minutes=90):
                    raise Unsafe("finale_non_verificabile")
                if old.status == "finished":
                    if int(old.home_goals) != h or int(old.away_goals) != a:
                        raise Unsafe("risultato_in_conflitto")
                    counts["finali_concordanti"] += 1
                else:
                    new_rows.append({"league_key": league_key, "season": season(), "date": kick,
                                     "home": canonical(old.home_name), "away": canonical(old.away_name),
                                     "home_goals": h, "away_goals": a})
                    counts["finali_candidati"] += 1
            elif old.status == "finished":
                raise Unsafe("stato_in_conflitto")
            elif status == "live":
                if kick > now or kick < now - pd.Timedelta(hours=3):
                    raise Unsafe("live_non_verificabile")
                counts["gare_in_corso"] += 1
                if {key(old.home_name), key(old.away_name)} & {key(target.home_name), key(target.away_name)}:
                    raise Unsafe("squadra_target_in_corso")
            elif kick < now - pd.Timedelta(minutes=15):
                raise Unsafe("gara_passata_non_conclusa")
            elif kick <= now:
                counts["stato_da_verificare"] += 1
                if {key(old.home_name), key(old.away_name)} & {key(target.home_name), key(target.away_name)}:
                    raise Unsafe("squadra_target_non_verificata")
            if mid == target_id and status != "upcoming":
                raise Unsafe("target_non_futuro")
    if wanted - seen_archive or target_id not in seen_archive:
        raise Unsafe("gare_attese_mancanti")
    extra = pd.DataFrame(new_rows, columns=["league_key", "season", "date", "home", "away", "home_goals", "away_goals"])
    updated = pd.concat([hist, extra], ignore_index=True)
    if updated.duplicated(["season", "home", "away"]).any() or (updated.date >= now).any():
        raise Unsafe("storico_aggiornato_non_valido")
    return updated, counts


def run(asof: datetime | None = None, league_key: str = KEY, source_fetch: Any = None) -> dict[str, Any]:
    now = asof or datetime.now(UTC)
    store = Store()
    report: dict[str, Any] = {"stato": "bloccato", "lega": league_key,
                              "nota": "solo esperimento, non una previsione pubblicabile"}
    try:
        fx, hist, _teams, pairs = prepare_archive(store.read("fixtures"), store.read("history"), now, league_key)
        days, target = plan(fx, hist, now)
        report["giorni_richiesti"] = len(days)
        payloads = {}
        for n, day in enumerate(days):
            if n and source_fetch is None:
                time.sleep(1.0)
            try:
                payloads[day] = (source_fetch or fetch)(day, SLUGS[league_key])
            except ValueError as exc:  # JSON malformato o risposta troppo grande
                raise Unsafe("fonte_risposta_non_valida") from exc
        updated, counts = reconcile(fx, hist, pairs, payloads, target, now, league_key)
        # Scarta i payload prima del fit e non scrive né pubblica nulla.
        del payloads
        report.update(counts)
        report["storico_base"] = len(hist)
        report["storico_provvisorio"] = len(updated)
        if counts["finali_candidati"] == 0:
            raise Unsafe("nessun_nuovo_finale_candidato")
        match = pd.DataFrame([{"match_id": integer(target.match_id), "league_key": league_key,
                               "utc_kickoff": aware(target.utc_kickoff),
                               "home": canonical(target.home_name), "away": canonical(target.away_name)}])
        cal = from_store(store)
        if not cal.is_identity and (cal.fitted_at is None or aware(cal.fitted_at) > aware(now)):
            raise Unsafe("calibrazione_non_verificabile")
        results = []
        for history in (hist, updated):
            pred, _, _ = predict_matches(history, match, xi=xi_for_league(league_key), calibration=cal)
            if len(pred) != 1:
                raise Unsafe("modello_non_riuscito")
            probabilities = [float(pred.iloc[0][name]) for name in ("p_home", "p_draw", "p_away")]
            if not all(math.isfinite(p) and 0 <= p <= 1 for p in probabilities) or abs(sum(probabilities) - 1) > 1e-6:
                raise Unsafe("probabilita_non_valide")
            results.append(probabilities)
        report["fit_riusciti"] = len(results)
        report["variazione_massima_pp"] = round(max(abs(a-b) for a, b in zip(*results, strict=True)) * 100, 2)
        report["stato"] = "esperimento_riuscito"
    except Unsafe as exc:
        report["motivo"] = str(exc)
    except HTTPError as exc:
        report["motivo"] = f"fonte_http_{exc.code}"
    except (URLError, TimeoutError, OSError):
        report["motivo"] = "fonte_non_raggiungibile"
    except Exception:  # noqa: BLE001 — nessuna risposta o nome nei log pubblici
        # L'esperimento fallisce chiuso anche per errori inattesi del modello.
        report["motivo"] = "errore_tecnico"
    finally:
        store.close()
    return report


def main() -> int:
    report = run()
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["stato"] == "esperimento_riuscito" else 1


if __name__ == "__main__":
    raise SystemExit(main())
