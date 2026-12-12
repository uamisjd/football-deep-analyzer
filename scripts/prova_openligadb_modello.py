"""Prova isolata Bundesliga con una lettura OpenLigaDB, senza modificare l'archivio.

NON pubblica previsioni: OpenLigaDB non distingue con certezza una partita futura
programmata da una rinviata. Le coppie di ID sono candidate, non certificate.
Dati OpenLigaDB: ODbL 1.0, https://www.openligadb.de/lizenz.
"""
from __future__ import annotations

import json
import math
from collections import Counter
from datetime import UTC, datetime
from typing import Any

import pandas as pd
import requests

from fda.config import season
from fda.models.calibration import from_store
from fda.models.predict import predict_matches, xi_for_league
from fda.store import Store
from fda.teams import canonical
from scripts.audit_openligadb_offline import inspect
from scripts.prova_modello_serie_a import Unsafe, archive_score, aware, integer, prepare_archive

# Associazioni CANDIDATE osservate nella giornata 12, confrontando le due fonti.
# L'uso in produzione richiede controllo indipendente degli ID, non matching fuzzy.
TEAM_IDS = {40: 9823, 31: 8460, 1635: 178475, 81: 9905, 6: 8178, 87: 9788,
            112: 8358, 175: 8226, 95: 8406, 65: 8722, 80: 8149, 100: 9790,
            91: 9810, 134: 8697, 9: 10189, 7: 9789, 198: 8232, 16: 10269}
MAX_BYTES = 10_000_000


def fetch_season(year: int) -> object:
    """Una sola richiesta HTTPS, senza retry, redirect o salvataggio delle risposte."""
    if type(year) is not int or not 2000 <= year <= 2100:
        raise Unsafe("stagione_non_valida")
    url = f"https://api.openligadb.de/getmatchdata/bl1/{year}"
    with requests.get(url, headers={"User-Agent": "CalcioMetro/1.0 (non-commercial research)",
                                    "Accept": "application/json"},
                      timeout=(5, 30), stream=True, allow_redirects=False) as response:
        if response.status_code != 200:
            raise Unsafe(f"fonte_http_{response.status_code}")
        content = bytearray()
        for chunk in response.iter_content(chunk_size=65536):
            content.extend(chunk)
            if len(content) > MAX_BYTES:
                raise Unsafe("risposta_troppo_grande")
    try:
        return json.loads(content)
    except (ValueError, UnicodeError) as exc:
        raise Unsafe("risposta_non_valida") from exc


def reconcile(payload: object, fx: pd.DataFrame, hist: pd.DataFrame,
              asof: datetime) -> tuple[pd.DataFrame, pd.DataFrame, Counter]:
    """Crea dati temporanei; non cancella né modifica gli input.

    Allineamento tramite mappa esplicita e coppia ordinata nella stagione: blocca
    conflitti, dati mancanti, partite passate non concluse e risultati contrastanti.
    Le gare non concluse restano candidate, mai implicitamente programmate.
    """
    now = aware(asof)
    start_year = int(season().split("/")[0])
    observations = inspect(payload, "bl1", start_year, now.to_pydatetime())
    if len(TEAM_IDS) != 18 or len(set(TEAM_IDS.values())) != 18:
        raise Unsafe("mappa_non_valida")
    if len(observations) != 306 or len(fx) != 306:
        raise Unsafe("stagione_incompleta")
    pairs = {}
    for row in fx.itertuples(index=False):
        pair = (integer(row.home_id), integer(row.away_id))
        if pair in pairs:
            raise Unsafe("coppia_archivio_duplicata")
        pairs[pair] = row
    if set(TEAM_IDS.values()) != {integer(v) for v in pd.concat([fx.home_id, fx.away_id])}:
        raise Unsafe("mappa_non_coincidente")
    seen = set()
    added = []
    targets = []
    counts: Counter = Counter()
    for row in observations:
        if row.home_id not in TEAM_IDS or row.away_id not in TEAM_IDS:
            raise Unsafe("squadra_fonte_non_mappata")
        pair = (TEAM_IDS[row.home_id], TEAM_IDS[row.away_id])
        old = pairs.get(pair)
        if old is None or pair in seen:
            raise Unsafe("coppia_non_riconciliata")
        seen.add(pair)
        kickoff = aware(row.kickoff)
        old_kickoff = aware(old.utc_kickoff)
        if old.status not in ("finished", "scheduled"):
            raise Unsafe("stato_archivio_non_valido")
        if row.state == "finale_candidato":
            if kickoff != old_kickoff:
                raise Unsafe("orario_finale_in_conflitto")
            if old.status == "finished":
                if (archive_score(old.home_goals), archive_score(old.away_goals)) != row.score:
                    raise Unsafe("risultato_in_conflitto")
                counts["finali_concordanti"] += 1
            else:
                added.append({"league_key": "GER1", "season": season(), "date": kickoff,
                              "home": canonical(old.home_name), "away": canonical(old.away_name),
                              "home_goals": row.score[0], "away_goals": row.score[1]})
                counts["nuovi_finali_candidati"] += 1
        else:
            if old.status == "finished":
                raise Unsafe("stato_in_conflitto")
            if kickoff <= now:
                raise Unsafe("gara_passata_non_conclusa")
            if kickoff != old_kickoff:
                counts["orari_da_verificare"] += 1
            elif kickoff > now + pd.Timedelta(hours=6):
                targets.append({"match_id": integer(old.match_id), "league_key": "GER1",
                                "utc_kickoff": kickoff, "home": canonical(old.home_name),
                                "away": canonical(old.away_name)})
    if len(seen) != len(pairs):
        raise Unsafe("coppie_mancanti")
    if not targets:
        raise Unsafe("nessuna_gara_candidata")
    extra = pd.DataFrame(added, columns=["league_key", "season", "date", "home", "away",
                                         "home_goals", "away_goals"])
    updated = pd.concat([hist, extra], ignore_index=True)
    if updated.duplicated(["season", "home", "away"]).any():
        raise Unsafe("storico_duplicato")
    target = pd.DataFrame([min(targets, key=lambda x: x["utc_kickoff"])])
    counts["gare_candidate"] = len(targets)
    return updated, target, counts


def run(asof: datetime | None = None, fetch: Any = fetch_season) -> dict[str, Any]:
    """Singolo fit temporaneo, con diagnostica aggregata e nessun output di probabilità."""
    now = asof or datetime.now(UTC)
    report: dict[str, Any] = {"stato": "bloccato", "lega": "GER1",
                              "nota": "prova isolata, non pubblicabile"}
    store = Store()
    try:
        fx, hist, _, _ = prepare_archive(store.read("fixtures"), store.read("history"), now, "GER1")
        payload = fetch(int(season().split("/")[0]))
        updated, target, counts = reconcile(payload, fx, hist, now)
        del payload
        report.update(counts)
        report["storico_base"] = len(hist)
        report["storico_provvisorio"] = len(updated)
        cal = from_store(store)
        if not cal.is_identity and (cal.fitted_at is None or aware(cal.fitted_at) > aware(now)):
            raise Unsafe("calibrazione_non_verificabile")
        predictions, _, _ = predict_matches(updated, target, xi=xi_for_league("GER1"), calibration=cal)
        if len(predictions) != 1:
            raise Unsafe("modello_non_riuscito")
        probs = [float(predictions.iloc[0][name]) for name in ("p_home", "p_draw", "p_away")]
        if not all(math.isfinite(p) and 0 <= p <= 1 for p in probs) or abs(sum(probs) - 1) > 1e-6:
            raise Unsafe("probabilita_non_valide")
        report["stato"] = "fit_riuscito"
    except Unsafe as exc:
        report["motivo"] = str(exc)
    except (requests.RequestException, TimeoutError, OSError):
        report["motivo"] = "fonte_non_raggiungibile"
    except (ValueError, TypeError, KeyError):
        report["motivo"] = "dati_non_validi"
    except Exception:  # noqa: BLE001 — non pubblicare payload o dettagli imprevisti
        report["motivo"] = "errore_tecnico"
    finally:
        store.close()
    return report


def main() -> int:
    report = run()
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["stato"] == "fit_riuscito" else 1


if __name__ == "__main__":
    raise SystemExit(main())
