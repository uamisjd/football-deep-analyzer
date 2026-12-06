from datetime import UTC, datetime
from types import SimpleNamespace

import pandas as pd
import pytest
import typer

from fda import cli, collect, store
from fda.collect import CollectReport


def test_collect_all_stops_after_block_in_last_league(monkeypatch):
    fm = SimpleNamespace(http=SimpleNamespace(blocked_status=None))
    monkeypatch.setattr(collect, "FotMobClient", lambda: fm)
    for name in ("UnderstatClient", "EspnClient", "OpenMeteoClient"):
        monkeypatch.setattr(collect, name, lambda: object())
    monkeypatch.setattr(collect, "leagues", lambda keys: [SimpleNamespace(name="A", key="ITA1")])
    def league_step(*args, **kwargs):
        fm.http.blocked_status = 401
        return CollectReport(league="ITA1", run_at=datetime.now(UTC), fixtures=380)
    monkeypatch.setattr(collect, "collect_league", league_step)
    monkeypatch.setattr(collect, "collect_cups", lambda *a, **kw: pytest.fail("coppe non devono partire"))
    reports = collect.collect_all(store=object())
    assert [r.league for r in reports] == ["ITA1", "FOTMOB_BLOCKED"]


def test_collect_cmd_blocks_even_if_fixtures_were_cached(monkeypatch):
    now = datetime.now(UTC)
    reports = [CollectReport(league="ITA1", run_at=now, fixtures=380),
               CollectReport(league="FOTMOB_BLOCKED", run_at=now, errors=["fotmob: HTTP 401"])]
    class Store:
        def summary(self): return pd.DataFrame()
        def close(self): pass
    monkeypatch.setattr(collect, "collect_all", lambda *a, **kw: reports)
    monkeypatch.setattr(store, "Store", Store)
    with pytest.raises(typer.Exit):
        cli.collect_cmd(league_keys=["ITA1"], past_days=3, future_days=7, max_matches=40, max_backfill=40)
