"""Sette leghe in sola lettura: stesse cautele della prova Serie A.

I risultati, in memoria e non certificati, non autorizzano un deploy; una fonte
che rifiuta o fallisce interrompe l'intera sonda senza retry o cambio IP.
"""
from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from typing import Any

from scripts.audit_sportscore import fetch
from scripts.prova_modello_serie_a import SLUGS, run


def run_all() -> dict[str, Any]:
    now = datetime.now(UTC)
    reports = []
    last: float | None = None
    calls = 0

    def cautious_fetch(day: Any, slug: str) -> object:
        nonlocal last, calls
        if last is not None:
            time.sleep(max(0.0, 1.0 - (time.monotonic() - last)))
        last = time.monotonic()
        calls += 1
        return fetch(day, slug)

    stopped = False
    for league_key in SLUGS:
        result = run(now, league_key, cautious_fetch)
        reports.append(result)
        reason = str(result.get("motivo", ""))
        if reason.startswith("fonte_http_") or reason in {
            "fonte_non_raggiungibile", "fonte_risposta_non_valida", "risposta_non_valida"
        }:
            stopped = True
            break
    return {"stato": "interrotto" if stopped else "sonda_completata", "richieste": calls,
            "leghe_esaminate": len(reports), "leghe": reports,
            "nota": "sola diagnosi: osservazioni candidate, nessuna previsione pubblicata"}


def main() -> int:
    report = run_all()
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report["stato"] == "sonda_completata" else 1


if __name__ == "__main__":
    raise SystemExit(main())
