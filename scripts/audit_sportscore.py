"""Sondaggio diagnostico SportScore: conteggi anonimi, non una fonte di produzione.

Nessuna risposta grezza viene salvata o stampata. Un risultato vuoto non prova che
non ci siano gare; senza riferimento indipendente non prova neanche completezza.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

LEAGUES = {
    "Serie A": "italian-serie-a",
    "Premier League": "english-premier-league",
    "LaLiga": "spanish-la-liga",
    "Bundesliga": "bundesliga",
    "Ligue 1": "french-ligue-1",
    "Eredivisie": "netherlands-eredivisie",
    "Liga Portugal": "portuguese-primeria-liga",
}
BASE = "https://sportscore.com/api/v1/fixtures/"
LIMIT = 100
MAX_BYTES = 2_000_000


def inspect_response(payload: object, day: date, slug: str) -> tuple[Counter, list[str]]:
    """Validate the envelope and count problematic rows; never assert completeness."""
    if not isinstance(payload, dict) or payload.get("sport") != "football":
        raise ValueError("envelope o sport non validi")
    if payload.get("date") != day.isoformat():
        raise ValueError("data della risposta diversa dalla richiesta")
    matches = payload.get("matches")
    count = payload.get("count")
    if not isinstance(matches, list) or type(count) is not int or count != len(matches):
        raise ValueError("conteggio o lista delle gare non validi")
    counts: Counter = Counter(rows=count, limit_reached=int(count >= LIMIT))
    ids = []
    for item in matches:
        if not isinstance(item, dict):
            counts["invalid_rows"] += 1
            continue
        if item.get("competition_slug") != slug:
            counts["wrong_competition"] += 1
        home, away = item.get("home"), item.get("away")
        if (not isinstance(home, str) or not home.strip() or not isinstance(away, str)
                or not away.strip() or home.strip().casefold() == away.strip().casefold()):
            counts["invalid_teams"] += 1
        stamp = item.get("time")
        try:
            parsed = datetime.fromisoformat(stamp)
            if parsed.utcoffset() is None:
                raise ValueError("timezone missing")
            if parsed.astimezone(UTC).date() != day:
                counts["wrong_utc_day"] += 1
        except (ValueError, TypeError, AttributeError, OverflowError):
            counts["invalid_time"] += 1
        status = item.get("status")
        if status in ("upcoming", "finished", "live"):
            counts[status] += 1
        else:
            counts["other_status"] += 1
        url = item.get("url")
        if not isinstance(url, str) or not url.startswith("/football/match/"):
            counts["missing_id"] += 1
        else:
            parts = url.strip("/").split("/")
            if len(parts) != 4 or not parts[-1]:
                counts["missing_id"] += 1
            else:
                ids.append(parts[-1])
    return counts, ids


def fetch(day: date, slug: str) -> object:
    query = urlencode({"sport": "football", "date": day.isoformat(),
                       "competition": slug, "limit": LIMIT})
    request = Request(BASE + "?" + query, headers={
        "User-Agent": "CalcioMetro-research/1.0 (public non-commercial audit)",
        "Accept": "application/json",
    })
    with urlopen(request, timeout=15) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("risposta troppo grande")
    return json.loads(raw)


def run(start: date, days: int, delay: float = 1.0) -> tuple[dict, bool]:
    if not 1 <= days <= 14 or delay < 1:
        raise ValueError("usare 1–14 giorni e almeno 1 secondo tra richieste")
    report = {"start_utc": start.isoformat(), "days": days,
              "observed_at_utc": datetime.now(UTC).isoformat(), "leagues": {},
              "note": "conteggi diagnostici; non provano completezza né correttezza"}
    failed = False
    stopped = False
    first = True
    for name, slug in LEAGUES.items():
        totals: Counter = Counter()
        ids: Counter = Counter()
        errors = []
        attempted = 0
        for offset in range(days):
            if stopped:
                break
            if not first:
                time.sleep(delay)
            first = False
            day = start + timedelta(days=offset)
            attempted += 1
            try:
                counts, match_ids = inspect_response(fetch(day, slug), day, slug)
                totals.update(counts)
                ids.update(match_ids)
            except HTTPError as exc:
                errors.append(f"HTTP {exc.code} ({day.isoformat()})")
                failed = True
                # No retries or IP rotation, stop immediately when blocked or limited.
                if exc.code in (401, 403, 429):
                    stopped = True
            except (URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError) as exc:
                # Do not echo provider response or network details into public logs.
                errors.append(f"{type(exc).__name__} ({day.isoformat()})")
                failed = True
        duplicates = sum(n - 1 for n in ids.values() if n > 1)
        totals["duplicate_ids"] = duplicates
        suspicious = ("limit_reached", "invalid_rows", "wrong_competition", "invalid_teams",
                      "wrong_utc_day", "invalid_time", "missing_id", "duplicate_ids")
        if any(totals[key] for key in suspicious) or attempted != days:
            failed = True
        report["leagues"][name] = {
            "days_attempted": attempted, "days_ok": attempted - len(errors),
            "rows": totals["rows"], "upcoming": totals["upcoming"],
            "finished": totals["finished"], "live": totals["live"],
            "other_status": totals["other_status"],
            "warnings": {key: totals[key] for key in suspicious if totals[key]},
            "errors": errors,
        }
    report["stopped_on_block"] = stopped
    return report, failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, default=datetime.now(UTC).date())
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()
    try:
        report, failed = run(args.start, args.days)
    except (ValueError, OverflowError) as exc:
        print(f"Audit non avviato: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
