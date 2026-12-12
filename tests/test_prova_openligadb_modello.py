from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from scripts.prova_modello_serie_a import Unsafe
from scripts.prova_openligadb_modello import TEAM_IDS, fetch_season, reconcile

NOW = datetime(2026, 12, 5, 20, tzinfo=UTC)


def sample():
    rows = []
    fixtures = []
    ids = list(TEAM_IDS)
    for home in ids:
        for away in ids:
            if home == away:
                continue
            n = len(rows)
            kick = NOW - timedelta(days=3) if n < 2 else NOW + timedelta(days=3, minutes=n)
            done = n < 2
            rows.append({"matchID": n + 1, "leagueShortcut": "bl1", "leagueSeason": 2026,
                         "matchDateTimeUTC": kick.isoformat(), "matchIsFinished": done,
                         "team1": {"teamId": home, "teamName": f"Team {home}"},
                         "team2": {"teamId": away, "teamName": f"Team {away}"},
                         "matchResults": ([{"resultTypeID": 2, "resultTypeKind": "After90Minutes",
                                            "pointsTeam1": 2, "pointsTeam2": 1}] if done else [])})
            fixtures.append({"match_id": n + 500, "home_id": TEAM_IDS[home], "away_id": TEAM_IDS[away],
                             "home_name": f"Team {home}", "away_name": f"Team {away}",
                             "utc_kickoff": kick, "status": "finished" if n == 0 else "scheduled",
                             "home_goals": 2 if n == 0 else None,
                             "away_goals": 1 if n == 0 else None})
    hist = pd.DataFrame([{"league_key": "GER1", "season": "2026/2027",
                          "date": NOW - timedelta(days=3), "home": fixtures[0]["home_name"],
                          "away": fixtures[0]["away_name"], "home_goals": 2, "away_goals": 1}])
    return rows, pd.DataFrame(fixtures), hist


def test_reconcile_stays_in_memory_and_targets_only_candidate():
    payload, fixtures, history = sample()
    original_payload = deepcopy(payload)
    old_fx, old_hist = fixtures.copy(deep=True), history.copy(deep=True)
    updated, target, counts = reconcile(payload, fixtures, history, NOW)
    assert len(updated) == 2 and len(target) == 1
    assert counts["finali_concordanti"] == counts["nuovi_finali_candidati"] == 1
    assert counts["gare_candidate"] == 304
    assert payload == original_payload
    pd.testing.assert_frame_equal(fixtures, old_fx)
    pd.testing.assert_frame_equal(history, old_hist)


@pytest.mark.parametrize("alter", [
    lambda rows: rows.pop(),
    lambda rows: rows.append(deepcopy(rows[0])),
    lambda rows: rows[0]["matchResults"][0].update(pointsTeam1=4),
    lambda rows: rows[1].update(matchIsFinished=False),
    lambda rows: rows[1].update(matchDateTimeUTC=(NOW - timedelta(days=4)).isoformat()),
    lambda rows: rows[2]["team1"].update(teamId=999999),
])
def test_reconcile_refuses_incomplete_conflicting_or_unverified_inputs(alter):
    payload, fixtures, history = sample()
    alter(payload)
    with pytest.raises((Unsafe, ValueError)):
        reconcile(payload, fixtures, history, NOW)


def test_changed_future_kickoff_is_never_candidate():
    payload, fixtures, history = sample()
    payload[2]["matchDateTimeUTC"] = (NOW + timedelta(days=3)).isoformat()
    _, target, counts = reconcile(payload, fixtures, history, NOW)
    assert counts["orari_da_verificare"] == 1
    assert target.iloc[0].match_id != fixtures.iloc[2].match_id


def test_http_is_one_bounded_request_and_no_redirect(monkeypatch):
    requests = []
    class Response:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def iter_content(self, chunk_size):
            yield b'[{"ok": true}]'
    def get(url, **kwargs):
        requests.append((url, kwargs))
        return Response()
    monkeypatch.setattr("scripts.prova_openligadb_modello.requests.get", get)
    assert fetch_season(2026) == [{"ok": True}]
    assert len(requests) == 1
    assert requests[0][1]["allow_redirects"] is False
    assert requests[0][1]["stream"] is True


def test_http_rejects_large_response(monkeypatch):
    from scripts.prova_openligadb_modello import MAX_BYTES
    class Response:
        status_code = 200
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def iter_content(self, chunk_size):
            yield b'x' * (MAX_BYTES + 1)
    monkeypatch.setattr("scripts.prova_openligadb_modello.requests.get", lambda *a, **kw: Response())
    with pytest.raises(Unsafe, match="risposta_troppo_grande"):
        fetch_season(2026)


def test_http_stops_on_non_200_without_retry(monkeypatch):
    requests = []
    class Response:
        status_code = 429
        def __enter__(self): return self
        def __exit__(self, *args): pass
    def get(*args, **kwargs):
        requests.append(True)
        return Response()
    monkeypatch.setattr("scripts.prova_openligadb_modello.requests.get", get)
    with pytest.raises(Unsafe, match="fonte_http_429"):
        fetch_season(2026)
    assert len(requests) == 1
