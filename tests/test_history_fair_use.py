"""Il daily non aggira il limite settimanale con un fallback automatico."""

import pandas as pd
import pytest

from fda.config import league
from fda.http import SourceError
from fda.models.season_sim import build_hist
from fda.sources.history import HistoryClient


class MirrorFailure:
    def __init__(self):
        self.urls = []

    def get_text(self, url, ttl_h=None):
        self.urls.append(url)
        raise SourceError("mirror non disponibile")


def test_no_direct_download_even_after_repeated_missing_mirror():
    http = MirrorFailure()
    client = HistoryClient(client=http)
    for _ in range(3):
        with pytest.raises(SourceError, match="download diretto disabilitato"):
            client.season(league("ITA1"), 2025)
    assert len(http.urls) == 3
    assert all("football-data.co.uk" not in url for url in http.urls)


@pytest.mark.parametrize("missing", [None, pd.DataFrame()])
def test_missing_one_season_rejects_partial_history_and_does_not_save(monkeypatch, missing):
    client = HistoryClient(client=MirrorFailure())
    sample = pd.DataFrame({"date": ["2025-01-01"], "home": ["A"], "away": ["B"],
                           "home_goals": [1], "away_goals": [0]})
    monkeypatch.setattr(client, "datahub_csv", lambda lg, year: sample if year == 2023 else missing)

    class StoreSpy:
        def upsert(self, *args, **kwargs):
            pytest.fail("storico parziale non deve sovrascrivere quello precedente")

    with pytest.raises(SourceError, match="2024"):
        build_hist(league("ITA1"), pd.DataFrame(), client, seasons_back=2, yr=2025,
                   store=StoreSpy())


def test_all_requested_seasons_are_used(monkeypatch):
    client = HistoryClient(client=MirrorFailure())
    monkeypatch.setattr(client, "datahub_csv", lambda lg, year: pd.DataFrame({"year": [year]}))
    assert client.seasons(league("ITA1"), [2023, 2024])["year"].tolist() == [2023, 2024]
