"""La stessa fotografia temporale deve alimentare scheda e controlli del mercato."""

import pandas as pd

from fda.site.analysis import MatchAnalysis
from fda.site.mercato_checks import audit_market
from scripts.verify_site import market_at_build
from tests.test_mercato_revisione import NOW, render, seeded


def test_match_build_passes_snapshot_time_to_market(tmp_path):
    st = seeded(tmp_path, fees=["1000000"])
    tr = st.read("transfers")
    tr["date"] = (NOW - pd.Timedelta(days=90, hours=23)).isoformat()
    st.write("transfers", tr)
    analysis = MatchAnalysis(st)
    analysis.lineup = pd.DataFrame()
    context = analysis.build(1, now=NOW)
    assert context["home_market"] is not None
    assert not context["home_market"]["stale"]
    assert analysis.transfer_window(1, 1, now=NOW + pd.Timedelta(hours=2))["stale"]


def test_verifier_uses_page_clock_for_both_teams():
    calls = []

    class Analysis:
        def transfer_window(self, team, match, *, now):
            calls.append((team, match, now))
            return team

    html = '<span class="updated"><time datetime="2026-10-12T12:00:00+00:00">x</time></span>'
    assert market_at_build(Analysis(), 1, 2, 8, html) == {1: 1, 2: 2}
    assert calls == [(1, 8, NOW.to_pydatetime()), (2, 8, NOW.to_pydatetime())]


def test_independent_audit_uses_page_clock_not_later_transfer(tmp_path):
    st = seeded(tmp_path, fees=["1000000"])
    tr = st.read("transfers")
    tr["date"] = (NOW - pd.Timedelta(hours=1)).isoformat()
    later = tr.copy()
    later["date"] = (NOW + pd.Timedelta(hours=1)).isoformat()
    later["player_name"] = "Altro giocatore"
    st.write("transfers", pd.concat([tr, later], ignore_index=True))
    path, _ = render(tmp_path, st)
    html = path.read_text()
    path.write_text('<span class="updated"><time datetime="2026-10-12T12:00:00+00:00">x</time></span>' + html)
    report = audit_market(path.parents[1], st.base_dir)
    assert report["checks"] > 0 and report["defects"] == 0
    # An explicit later snapshot must see the later row and reject the old page.
    assert audit_market(path.parents[1], st.base_dir, now=NOW + pd.Timedelta(hours=2))["defects"] > 0
