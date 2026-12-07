"""Il timestamp della build non è la data di raccolta dei calendari."""

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from fda.config import leagues
from fda.site.build import SiteBuilder, last_calendar_checks
from fda.store import Store

NOW = datetime(2026, 12, 5, 20, tzinfo=UTC)


def report(key, at=NOW, ok=True, rows=380):
    return {"source": f"fotmob:{key}", "run_at": at, "ok": ok, "rows": rows}


def test_oldest_latest_per_league_not_latest_overall():
    rows = [report("ITA1", NOW - timedelta(days=2)), report("ITA1", NOW - timedelta(hours=2)),
            report("ENG1", NOW - timedelta(hours=10))]
    assert last_calendar_checks(pd.DataFrame(rows), ["ITA1", "ENG1"], NOW) == NOW - timedelta(hours=10)


@pytest.mark.parametrize("broken", [
    {"ok": False}, {"ok": None}, {"rows": 0}, {"rows": None}, {"rows": float("nan")},
    {"run_at": NOW + timedelta(minutes=1)}, {"run_at": datetime(2026, 12, 5, 19)},
    {"run_at": "errore"},
])
def test_incomplete_or_bad_reports_never_claim_a_check(broken):
    frame = pd.DataFrame([report("ITA1"), {**report("ENG1"), **broken}])
    assert last_calendar_checks(frame, ["ITA1", "ENG1"], NOW) is None


def test_latest_failure_and_duplicate_conflict_override_older_success():
    rows = [report("ITA1", NOW - timedelta(hours=2)), report("ITA1", NOW, ok=False)]
    assert last_calendar_checks(pd.DataFrame(rows), ["ITA1"], NOW) is None
    rows = [report("ITA1"), report("ITA1", ok=False)]
    assert last_calendar_checks(pd.DataFrame(rows), ["ITA1"], NOW) is None
    assert last_calendar_checks(pd.DataFrame([report("ITA1")]), ["ITA1", "ENG1"], NOW) is None
    assert last_calendar_checks(pd.DataFrame(), ["ITA1"], NOW) is None
    assert last_calendar_checks(pd.DataFrame([report("ITA1")]), [], NOW) is None


def test_render_shows_stale_data_warning_on_a_new_build(tmp_path):
    store = Store(tmp_path / "data")
    store.write("source_status", pd.DataFrame([
        report(lg.key, NOW - timedelta(days=3)) for lg in leagues()
    ]))
    builder = SiteBuilder(store, tmp_path / "site")
    builder.now = NOW
    builder._render("404.html", "404.html")
    html = (tmp_path / "site" / "404.html").read_text(encoding="utf-8")
    tag = html.split('id="calendarNotice"', 1)[1].split('>', 1)[0]
    assert " hidden" not in tag
    assert 'data-checked-at="2026-12-02T20:00:00+00:00"' in tag
    assert "Calendari da verificare" in html
    store.close()


def test_render_hides_notice_for_recent_checks_but_keeps_timestamp(tmp_path):
    store = Store(tmp_path / "data")
    recent = datetime.now(UTC) - timedelta(minutes=1)
    store.write("source_status", pd.DataFrame([report(lg.key, recent) for lg in leagues()]))
    builder = SiteBuilder(store, tmp_path / "site")
    builder._render("404.html", "404.html")
    html = (tmp_path / "site" / "404.html").read_text(encoding="utf-8")
    tag = html.split('id="calendarNotice"', 1)[1].split('>', 1)[0]
    assert " hidden" in tag
    assert 'data-checked-at="' + recent.isoformat() + '"' in tag
    assert "refreshCalendarNotice" in html
    store.close()



@pytest.mark.parametrize("age, expected_open", [(None, False), (timedelta(days=3), False),
                                                (timedelta(hours=1), True)])
def test_home_and_upcoming_put_unchecked_archive_behind_disclosure(tmp_path, age, expected_open):
    from bs4 import BeautifulSoup

    store = Store(tmp_path / "data")
    if age is not None:
        stamp = datetime.now(UTC) - age
        store.write("source_status", pd.DataFrame([report(lg.key, stamp) for lg in leagues()]))
    builder = SiteBuilder(store, tmp_path / "site")
    for kind, page in [("today", "index.html"), ("upcoming", "prossime.html")]:
        builder._render("index.html", page, title="Partite", subtitle="", days=[],
                        view_kind=kind, summary=None, filters=[], next_info=None,
                        calendar_days=30, calendar=[], calendar_missing=0)
        soup = BeautifulSoup((tmp_path / "site" / page).read_text(encoding="utf-8"), "html.parser")
        section = soup.select_one("#original-calendar")
        assert section is not None and section.has_attr("open") == expected_open
        if not expected_open:
            assert "consultazione storica" in section.get_text()
        assert soup.select_one('a[href="calendario-sperimentale.html"]') not in section.descendants
    store.close()
