from datetime import date
from urllib.error import HTTPError, URLError

import pytest

from scripts import audit_sportscore as audit

DAY = date(2026, 12, 12)
SLUG = "italian-serie-a"


def payload():
    return {"sport": "football", "date": DAY.isoformat(), "count": 1, "matches": [{
        "competition_slug": SLUG, "home": "A", "away": "B", "status": "upcoming",
        "time": "2026-12-12T17:00:00+00:00", "url": "/football/match/a-vs-b/abc123/",
    }]}


def test_valid_response_and_empty_are_not_proof_of_completeness():
    counts, ids = audit.inspect_response(payload(), DAY, SLUG)
    assert counts["rows"] == counts["upcoming"] == 1
    assert ids == ["abc123"]
    empty = {"sport": "football", "date": DAY.isoformat(), "count": 0, "matches": []}
    assert audit.inspect_response(empty, DAY, SLUG)[0]["rows"] == 0


@pytest.mark.parametrize("field,value", [("date", "2026-12-13"), ("sport", "tennis"),
                                          ("count", True), ("matches", {})])
def test_invalid_envelope_rejected(field, value):
    data = payload()
    data[field] = value
    with pytest.raises(ValueError):
        audit.inspect_response(data, DAY, SLUG)


def test_wrong_match_fields_are_flagged():
    data = payload()
    data["matches"][0].update(competition_slug="wrong", home="B", time="2026-12-12T17:00:00",
                              url="https://example.org/test")
    counts, ids = audit.inspect_response(data, DAY, SLUG)
    assert all(counts[key] == 1 for key in ("wrong_competition", "invalid_teams", "invalid_time",
                                             "missing_id"))
    assert ids == []


def test_wrong_utc_date_and_reached_limit():
    data = payload()
    data["matches"][0]["time"] = "2026-12-13T00:00:00+00:00"
    data["matches"] *= 100
    data["count"] = 100
    counts, _ = audit.inspect_response(data, DAY, SLUG)
    assert counts["wrong_utc_day"] == 100
    assert counts["limit_reached"] == 1


@pytest.mark.parametrize("error, label", [
    (HTTPError("https://example.invalid", 429, "limited", {}, None), "HTTP 429"),
    (HTTPError("https://example.invalid", 503, "unavailable", {}, None), "HTTP 503"),
    (URLError("connection failure"), "URLError"),
    (ValueError("invalid response"), "ValueError"),
])
def test_stop_on_block_and_report_incomplete(monkeypatch, error, label):
    calls = []

    def blocked(day, slug):
        calls.append((day, slug))
        raise error

    monkeypatch.setattr(audit, "fetch", blocked)
    monkeypatch.setattr(audit.time, "sleep", lambda _: None)
    report, failed = audit.run(DAY, 7)
    assert failed and report["stopped_on_block"] and len(calls) == 1
    assert report["leagues"]["Serie A"]["errors"] == [f"{label} (2026-12-12)"]
    assert report["leagues"]["Premier League"]["days_attempted"] == 0


def test_duplicate_ids_and_partial_error_are_failures(monkeypatch):
    monkeypatch.setattr(audit, "LEAGUES", {"test": SLUG})
    monkeypatch.setattr(audit.time, "sleep", lambda _: None)

    def fake(day, slug):
        data = payload()
        data["date"] = day.isoformat()
        data["matches"][0]["time"] = f"{day.isoformat()}T17:00:00+00:00"
        return data

    monkeypatch.setattr(audit, "fetch", fake)
    report, failed = audit.run(DAY, 2)
    assert failed and report["leagues"]["test"]["warnings"]["duplicate_ids"] == 1


@pytest.mark.parametrize("days,delay", [(0, 1), (15, 1), (1, 0.1)])
def test_budget_is_bounded(days, delay):
    with pytest.raises(ValueError):
        audit.run(DAY, days, delay)
