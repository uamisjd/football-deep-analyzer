"""Un rifiuto immediato non deve avviare altre raccolte né scrivere dati."""

from unittest.mock import Mock

import pytest

from fda.collect import collect_league
from fda.config import league
from fda.http import HttpClient, SourceError
from fda.sources.fotmob import FotMobClient


@pytest.mark.parametrize("status", [401, 403, 429])
def test_lega_si_ferma_sul_primo_rifiuto_calendario(tmp_path, monkeypatch, status):
    fm = FotMobClient(raw_dir=tmp_path / "raw")
    fm.http = HttpClient("fotmob", rate_limit_s=0, cache_dir=tmp_path / "cache",
                         stop_on_status=frozenset({401, 403, 429}))
    response = Mock(status_code=status, headers={})
    get = Mock(return_value=response)
    monkeypatch.setattr(fm.http._session, "get", get)
    other = Mock()
    other.http.mark.return_value = 0
    store = Mock()

    report = collect_league(league("ITA1"), store, fotmob=fm, understat=other,
                            espn=other, openmeteo=other)

    assert fm.http.blocked_status == status
    assert report.requests == {"fotmob": 1}
    assert report.fixtures == 0 and any(f"HTTP {status}" in err for err in report.errors)
    assert get.call_count == 1
    store.assert_not_called()
    assert not store.method_calls
    assert other.mock_calls == [(("http.mark"), (), {})] * 3


def test_errore_normale_non_e_scambiato_per_blocco(tmp_path, monkeypatch):
    fm = FotMobClient(raw_dir=tmp_path / "raw")
    monkeypatch.setattr(fm, "fixtures_raw", Mock(side_effect=SourceError("errore di rete")))
    # Un errore diverso da 401/403/429 non deve saltare il normale fallback.
    monkeypatch.setattr(fm, "league_raw", Mock(side_effect=SourceError("nessuna classifica")))
    other = Mock()
    other.http.mark.return_value = 0
    other.standings_raw.side_effect = SourceError("non disponibile")
    other.scoreboard_raw.side_effect = SourceError("non disponibile")
    other.league_raw.side_effect = SourceError("non disponibile")
    store = Mock()
    report = collect_league(league("ITA1"), store, fotmob=fm, understat=other, espn=other)
    assert fm.http.blocked_status is None
    assert fm.league_raw.called and other.standings_raw.called
    assert report.errors
